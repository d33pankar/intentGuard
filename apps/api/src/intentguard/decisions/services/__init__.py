"""Turn one queued communication into an assessment and a new decision version.

The model runs outside the write transaction; the writes (assessment, decision
and its inputs, communication status) are one transaction, so an error never
leaves a decision behind and a retried job cannot score twice. Under the row
lock the status and the text are read again: a retention purge that committed
while the model ran leaves the communication skipped, with nothing built from
the purged text.

Every writer of a decision version locks the effective customer's row (ADR-0017):
versions are numbered per decided customer, but the lock that orders them is the
survivor's when the customer was merged, so writers across a merge group take
turns, and a merge (an UPDATE of the row, which takes the same lock) waits for them.

A per-communication campaign writes a version per scored communication in window
`default`. A windowed campaign (ADR-0035) decides the communication's window over every
channel the merge group was heard on there (`evaluate_window`), in the same write
transaction. Either way every engine version names the version it supersedes: the
window's current one, read under the lock. The scoring transaction's locks, in order:
the communication (`FOR UPDATE`), the scoring version's fair queue (shared) and row
(`FOR SHARE`) when the model judged the text, then the effective customer
(`FOR NO KEY UPDATE`). A window's other assessments and decisions are append-only rows
it reads and references (`FOR KEY SHARE` at commit, which nothing that updates them
can conflict with: nothing does), so fusion adds no lock and no cycle.

A window with no version waits until it is ready (slice 4.8: an assessment of the
policy's `min_channels` channels, or an opt-out, which never waits), and is decided at
its cutoff by the `close_windows` sweep (`decisions.services.closing`). Its pending state
is a `decisions_pendingwindow` row keyed by the effective customer and written only under
that customer's lock (`decisions.services.pending`): no writer ever updates another
communication's row, so the order above holds for every writer. A communication whose
scoring fails for good still meets the opt-out guard, which needs no model, so an opt-out
is recorded and decided all the same; one that is not, or is skipped, makes its window
wait too (`fail_scoring`, the skip paths), with the scoring job's order: the
communication, then the customer.

The package's modules: this one (scoring and the per-communication engine, the locks and
the numbering), `windowed` (a windowed campaign's windows, readiness and a merge's
re-fusion), `unscored` (failed and skipped communications), `fusing` (what a policy and an
assessment say to fusion, and the words of a version's reason), `pending`, `closing` (the
sweep), `recompute` and `verdicts` (a person's version); the public names are re-exported
here, and the modules call the names a test may patch through the package.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

import structlog
from django.db import transaction
from django.db.models import Max

from intentguard.catalog import selectors as catalog_selectors
from intentguard.catalog.models import Policy
from intentguard.communications import services as communication_services
from intentguard.communications.models import Assessment, Communication, CommunicationStatus
from intentguard.core.errors import ConflictError
from intentguard.core.guards import guards_named
from intentguard.customers import selectors as customer_selectors
from intentguard.customers.models import Customer
from intentguard.customers.selectors import effective_customer_id
from intentguard.decisions import selectors as decision_selectors
from intentguard.decisions.models import Decision, DecisionInput
from intentguard.decisions.services.fusing import (
    CONTESTED_REASON,
    fusion_input_of,
    fusion_policy_of,
    params_of,
    per_communication_reason,
)
from intentguard.domain import fusion
from intentguard.domain.decisions import engine_decision
from intentguard.domain.labels import DecisionSource
from intentguard.domain.windows import DEFAULT_WINDOW, is_windowed
from intentguard.modelregistry import selectors as model_selectors
from intentguard.modelregistry import services as model_services
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import resolve_model
from intentguard.scoring import pipeline
from intentguard.scoring.calibration import Calibration, from_params

TEXT_PURGED = "text purged by retention"
# A decision input's `review_reason` when a calibrated policy met a version with no
# calibration for its style: the version that scored is not the policy's model (one
# queued across a rollout, or one a request named), or it is, but not for that style.
CALIBRATION_MISSING = fusion.CALIBRATION_MISSING
CALIBRATION_MISSING_FOR_STYLE = fusion.CALIBRATION_MISSING_FOR_STYLE
REVIEW_REASONS = (CALIBRATION_MISSING, CALIBRATION_MISSING_FOR_STYLE)

log = structlog.get_logger(__name__)
# A merge that lands between the writer's read and its lock is seen under the lock and
# followed once; a merge state still changing after that is refused, not chased.
LOCK_ATTEMPTS = 2


class MergeInProgressError(ConflictError):
    """The customer's merge state changed twice while a decision was being written;
    the worker retries the job."""

    code = "merge_in_progress"
    title = "Merge in progress"


class DecisionSupersededError(ConflictError):
    """The reviewed version is no longer the pair's current one."""

    code = "decision_superseded"
    title = "Decision superseded"


class NotInReviewError(ConflictError):
    """A decide on a version the engine already decided; an override is the way."""

    code = "not_in_review"
    title = "Not in review"


class NoChangeError(ConflictError):
    """The verdict says what the current version already says."""

    code = "no_change"
    title = "No change"


class OptOutLockedError(ConflictError):
    """An explicit opt-out stays stopped (ADR-0012): no verdict turns it into "continue"."""

    code = "opt_out_locked"
    title = "Opt-out locked"


@dataclass(frozen=True, slots=True)
class ProcessOutcome:
    status: str  # scored | already_scored | skipped
    assessment: Assessment | None = None
    # The version the scoring wrote; None when it wrote none: a windowed campaign whose
    # window the communication left as it was (ADR-0035).
    decision: Decision | None = None
    review_reason: str = ""  # why the band could not read the score: a code, or ""
    # The shadow jobs the scoring transaction queued (ADR-0032), or that it could not.
    shadow: communication_services.ShadowDeferral = field(
        default_factory=communication_services.ShadowDeferral
    )


def process_communication(communication_id: uuid.UUID) -> ProcessOutcome:
    """Score one communication with the model version settled at ingest and decide.

    The guards decide an opt-out and a bare reply without the model (ADR-0012); text
    the model must judge is scored with exactly the version ingest settled (ADR-0030),
    which must still be active, or the job fails (`ModelVersionInactiveError`), as it
    does when the model cannot be loaded (`ModelUnavailableError`). A communication from
    before slice 4.2 names no version and resolves its model's name, as it always did.
    The version a model-judged result came from is held active (`FOR SHARE`) until the
    decision commits, so a demotion in between waits for it or fails it.

    A per-communication campaign decides from the one assessment (`record_decision`); a
    windowed campaign (ADR-0035) decides the communication's window over every channel
    of the merge group there (`evaluate_window`), and writes no version when the window
    already says what the fusion would (`ProcessOutcome.decision` None).

    The write transaction also queues the communication's shadow jobs (ADR-0032): other
    versions that score it beside this one, whose rows no decision reads.

    The model's score is calibrated when the version has a calibration for the prompt
    style it scored with (ADR-0031), and the band reads the score the policy names. A
    policy on calibrated scores meets a version with none when a call was settled on
    another model before the policy changed, or a request named another model or
    style: the assessment keeps the model's own label and raw score, the decision goes
    to review, and the input's `review_reason` says why (`calibration_missing`,
    `calibration_missing_for_style`); the job never fails for it. Calibrations
    are append-only and never replaced, so the one read here, before the write
    transaction and without a lock, is the one that exists at commit: the lock order
    and the version's fair queue are as they were."""
    communication = Communication.objects.select_related(
        "org", "campaign", "customer", "requested_model_version"
    ).get(pk=communication_id)
    if communication.status == CommunicationStatus.SCORED:
        return ProcessOutcome("already_scored")
    campaign = communication.campaign
    window_policy = campaign.window_policy  # set at creation, never changed
    if communication.text is None:
        return skip_scoring(communication_id, campaign)
    policy = catalog_selectors.current_policy(campaign)
    style = communication.requested_prompt_style or None
    pinned = communication.requested_model_version
    model_version = pinned or resolve_model(
        communication.org, communication.requested_model or None, style
    )
    scorer = model_services.job_scorer(
        model_version,
        style,
        pinned=pinned is not None,
        org_id=communication.org_id,
        communication_id=communication.pk,
    )
    # The model runs here, before the write transaction and holding no lock: a remote
    # version's provider call (ADR-0036) may take a minute and retry, and nothing waits
    # for it; `hold_active` below checks the version again under its turn.
    result = pipeline.assess(
        pipeline.prepare(communication.text),
        scorer,
        params_of(policy),
        calibration=calibration_of(model_version, scorer.prompt_style),
        score_kind=policy.score_kind,
        guards=guards_named(communication.guard_set),
    )
    with transaction.atomic():
        # `of=("self",)`: FOR UPDATE without OF would lock the joined customer row too,
        # and a decision writer holds one customer row only, the effective customer's.
        locked = (
            Communication.objects.select_for_update(of=("self",))
            .select_related("customer")
            .get(pk=communication_id)
        )
        if locked.status == CommunicationStatus.SCORED:
            return ProcessOutcome("already_scored")
        if locked.text is None:
            # Purged after the text was read above: the result quotes text that is gone.
            communication_services.mark_skipped(locked, TEXT_PURGED)
            wait_unscored(locked, campaign)
            return ProcessOutcome("skipped")
        if result.guard is None:
            # The model judged it: the version must still be active as this commits.
            model_services.hold_active(model_version)
            if scorer.remote:
                # An LLM's answer is used only while its credential and its host's
                # consent still stand (ADR-0036): one revoked during the call is
                # discarded, and the job fails with the revocation's code.
                communication_services.check_still_permitted(model_version)
        assessment = communication_services.record_assessment(locked, model_version, policy, result)
        reason = review_reason_of(result, model_version, policy)
        if is_windowed(window_policy):
            decision = evaluate_window(locked, assessment, policy, window_policy=window_policy)
        else:
            decision = record_decision(locked, assessment, policy, result, review_reason=reason)
        communication_services.mark_scored(locked)
        # Queued with the decision, in a savepoint of their own: they commit with it, and
        # a failure to queue them never fails it. No shadow row ever decides (ADR-0032).
        shadow = communication_services.defer_shadow_jobs(locked, assessment)
    if reason:
        # Counted by the worker (`scoring_review_reasons`) and logged by ids and the code
        # alone: a rollout's backlog or a request's other model must not go unseen.
        log.info(
            "scoring_sent_to_review",
            communication_id=str(communication_id),
            decision_id=str(decision.pk) if decision is not None else None,
            model_version_id=str(model_version.pk),
            policy_id=str(policy.pk),
            review_reason=reason,
        )
    return ProcessOutcome(
        "scored", assessment=assessment, decision=decision, review_reason=reason, shadow=shadow
    )


def review_reason_of(
    result: pipeline.AssessmentResult, model_version: ModelVersion, policy: Policy
) -> str:
    """The code a decision input carries when a calibrated policy met a version with no
    calibration for its style; "" otherwise. A calibrated policy names its model, which
    has a calibration for its own style, so the policy's model missing one means the
    request named another style."""
    if not result.calibration_missing:
        return ""
    if policy.model_version_id == model_version.pk:
        return CALIBRATION_MISSING_FOR_STYLE
    return CALIBRATION_MISSING


def calibration_of(model: ModelVersion, prompt_style: str | None) -> Calibration | None:
    """The version's calibration for the prompt style it scores with, as numbers the
    pipeline applies; None when it has none."""
    row = model_selectors.calibration_for(model, prompt_style)
    return None if row is None else from_params(row.method, row.params)


def record_decision(
    communication: Communication,
    assessment: Assessment,
    policy: Policy,
    result: pipeline.AssessmentResult,
    *,
    review_reason: str = "",
) -> Decision:
    """A new engine version for (customer, window `default`) from one assessment: a
    per-communication campaign's. It supersedes the pair's current version in the
    window, read under the effective customer's lock (ADR-0035).

    The decided customer is the communication's, merged or not, so the chain decision
    -> input -> assessment -> communication stays consistent; `decisions_current` keys
    the version by the effective customer.
    """
    params = params_of(policy)
    used = result.score_used  # the score the band read: raw, or calibrated (ADR-0031)
    # A review reason (a calibrated policy, no calibration) sends the decision to review
    # whatever the model's label says: the raw score never decides in its place.
    verdict = engine_decision(
        result.label,
        used,
        params,
        opt_out=result.opt_out_detected,
        calibration_missing=bool(review_reason),
    )
    effective = lock_effective_customer(communication.org_id, communication.customer_id)
    current = decision_selectors.current_in_window(
        communication.org_id,
        customer_selectors.merge_group_ids(effective),
        communication.campaign_id,
        DEFAULT_WINDOW,
    )
    decision = Decision.objects.create(
        org=communication.org,
        customer_id=communication.customer_id,
        campaign_id=communication.campaign_id,
        window_id=DEFAULT_WINDOW,
        version=_next_version(communication.customer_id, communication.campaign_id, DEFAULT_WINDOW),
        status=verdict.status,
        engine_resolution=verdict.engine_resolution,
        to_stop=verdict.to_stop,
        # Always the model's raw scale, whatever the policy reads: the input says which
        # score decided (`score_used`, `score_kind`), so every reader of this column
        # (the dashboard's average, the exports) sees one scale (ADR-0031).
        aggregate_score=result.score,
        policy=policy,
        reason=per_communication_reason(result, params, verdict.status),
        source=DecisionSource.ENGINE,
        supersedes=current,
        scored_communication_id=communication.pk,
    )
    DecisionInput.objects.create(
        decision=decision,
        assessment=assessment,
        channel=communication.channel,
        score_used=used,
        score_kind=result.score_kind,
        review_reason=review_reason,
        weight_used=1.0,
        availability="present",
    )
    return decision


class _EffectiveCustomerMovedError(Exception):
    """A merge committed between the writer's read and its lock; carries the new survivor."""

    def __init__(self, effective_id: uuid.UUID) -> None:
        super().__init__(str(effective_id))
        self.effective_id = effective_id


def hold_policy_model(policy: Policy) -> None:
    """The model a policy version names held active until the transaction ends (its fair
    queue shared, then its row `FOR SHARE`: `modelregistry.services.hold_active`), taken
    before the effective customer, the scoring job's order: a writer that decides with a
    policy and scores nothing (the sweep, a recompute) joins the queue as a job does. A
    policy on the default model names none, and holds nothing."""
    if policy.model_version is not None:
        model_services.hold_active(policy.model_version)


def lock_effective_customer(org_id: uuid.UUID, customer_id: uuid.UUID) -> Customer:
    """Lock the row every writer of this customer's decisions locks: the survivor's when
    the customer was merged, its own otherwise. Held until the transaction ends.

    The effective customer is read before the lock, then again under it: a merge that
    committed in between redirected the customer, and the writer locks the new survivor
    instead. Each attempt runs in a savepoint, so the lock on the stale row goes with
    the rollback and a writer never holds two customer rows (a merge holds two, so the
    locks cannot form a cycle). A second change in a row is refused rather than chased.

    FOR NO KEY UPDATE (06): it excludes other writers and a merge's UPDATE of the row,
    without blocking the FOR KEY SHARE that rows referencing the customer (a call
    being ingested) take when their transactions commit.
    """
    effective_id = effective_customer_id(org_id, customer_id)
    for _attempt in range(LOCK_ATTEMPTS):
        try:
            with transaction.atomic():
                locked = Customer.objects.select_for_update(no_key=True).get(pk=effective_id)
                current_id = effective_customer_id(org_id, customer_id)
                if current_id == effective_id and locked.merged_into_id is None:
                    return locked
                raise _EffectiveCustomerMovedError(current_id)
        except _EffectiveCustomerMovedError as moved:
            effective_id = moved.effective_id
    raise MergeInProgressError("The customer is being merged; the decision is retried")


def _next_version(
    customer_id: uuid.UUID, campaign_id: uuid.UUID, window_id: str = DEFAULT_WINDOW
) -> int:
    """The next version number of the decided customer's series, under the lock above."""
    last = (
        Decision.objects.filter(
            customer_id=customer_id, campaign_id=campaign_id, window_id=window_id
        ).aggregate(m=Max("version"))["m"]
        or 0
    )
    return last + 1


# The windowed engine, the unscored paths, the sweep, the recompute and a person's verdict
# write through the engine above (the locks, the numbering), so they are imported once it
# is defined; callers, and tests that patch a name, use the names here.
from intentguard.decisions.services.unscored import (  # noqa: E402
    fail_scoring,
    guard_outcome,
    retry_guard,
    settled_by_guard,
    skip_scoring,
    wait_unscored,
)
from intentguard.decisions.services.windowed import (  # noqa: E402
    decide_window,
    evaluate_window,
    fuse_again_after_merge,
    fused_window,
    is_ready_now,
    series_window,
    unchanged,
    window_of,
    write_version,
)

# The private names the windowed engine had here, for callers that still use them.
_series_window = series_window
_unchanged = unchanged
_window_of = window_of

from intentguard.decisions.services.closing import (  # noqa: E402
    BACKSTOP_SPAN,
    CLOSE_BATCH,
    CLOSE_OUTCOMES,
    CloseReport,
    adopt_unscored,
    close_windows,
    retry_unguarded,
)
from intentguard.decisions.services.recompute import (  # noqa: E402
    HumanVerdictCurrentError,
    LegacyDecisionError,
    PolicyModelInactiveError,
    WindowWaitingError,
    recompute,
)
from intentguard.decisions.services.verdicts import record_human_decision  # noqa: E402

__all__ = [
    "BACKSTOP_SPAN",
    "CALIBRATION_MISSING",
    "CALIBRATION_MISSING_FOR_STYLE",
    "CLOSE_BATCH",
    "CLOSE_OUTCOMES",
    "CONTESTED_REASON",
    "REVIEW_REASONS",
    "TEXT_PURGED",
    "CloseReport",
    "DecisionSupersededError",
    "HumanVerdictCurrentError",
    "LegacyDecisionError",
    "MergeInProgressError",
    "NoChangeError",
    "NotInReviewError",
    "OptOutLockedError",
    "PolicyModelInactiveError",
    "ProcessOutcome",
    "WindowWaitingError",
    "adopt_unscored",
    "calibration_of",
    "close_windows",
    "decide_window",
    "evaluate_window",
    "fail_scoring",
    "fuse_again_after_merge",
    "fused_window",
    "fusion_input_of",
    "fusion_policy_of",
    "guard_outcome",
    "hold_policy_model",
    "is_ready_now",
    "is_windowed",
    "lock_effective_customer",
    "params_of",
    "process_communication",
    "recompute",
    "record_decision",
    "record_human_decision",
    "retry_guard",
    "retry_unguarded",
    "review_reason_of",
    "series_window",
    "settled_by_guard",
    "skip_scoring",
    "unchanged",
    "wait_unscored",
    "window_of",
    "write_version",
]

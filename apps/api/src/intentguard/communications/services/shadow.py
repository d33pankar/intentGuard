"""Shadow scoring (ADR-0032): another model version scores a sample of a campaign's live
communications beside the one that decides, and nothing it writes ever decides.

- **Deferral.** `decisions.services.process_communication` calls `defer_shadow_jobs` in
  the write transaction that commits a scored communication: one `shadow_score` job per
  model version an enabled rule of the campaign samples the communication into
  (`domain.shadow.samples_in`, stable across retries), through `core.queue` (Django's
  connection: the job commits or rolls back with the decision), on the `shadow` queue at
  priority 5, below every other job, keyed `shadow:<communication id>:<model version id>`.
  A database error while deferring (wrapped by Procrastinate's connector or not) is
  logged by its type, SQLSTATE and constraint and costs the call its shadows, never its
  decision: the deferral runs in a savepoint of its own. Only a savepoint that cannot be
  rolled back (a dead connection) fails the scoring job, which is retried.
- **The job** (`score_shadow`) reads the communication and skips it when its text was
  purged; skips a version disabled, or neither the organization's nor the project's;
  reads the assessment the decision read (`primary`) and that assessment's policy, the
  band the decision read; scores, for each rule that samples it in and was enabled when
  it was scored, its prompt style with the version by its id (`shadow_scorer`: a
  candidate or an active one, its bundle verified as every first use is, never through
  `resolve_model`), guards first as in `pipeline.assess`; and inserts the row. The model
  runs outside any transaction. A row already there (the unique constraint) is a no-op.
- **Locks.** None of the decision path's: no turn in the version's queue, no `FOR SHARE`
  on it, no customer, no campaign. The write is one short transaction: the row's insert
  (Django's foreign keys are deferred: their checks run at commit and take `FOR KEY
  SHARE`, which only a `FOR UPDATE` of those rows conflicts with), then one UPDATE of
  the communication that files the evidence text under `shadow:<id>`
  (`file_evidence`), only while its text is there (`text IS NOT NULL`, read again after
  any lock): a purge that committed first leaves nothing written, and a purge that
  comes after the filing passes the row by (`SKIP LOCKED`) and empties it next run. The
  decision path never waits for it: a scored communication's scoring job returns before
  it locks the row.
- **Backfills** (slice 4.11, ADR-0036). A past period is shadow scored by the same job with
  the same key at priority 1 (`shadow_job(..., backfill_id=)`): the job reads its backfill
  instead of the live rules (`running_backfill`: one that is no longer running makes no call)
  and scores in the backfill's own prompt style, and its calls say `backfill`. A provider
  batch's answers are stored by `store_batched`, which runs the same assessment and the same
  `_record`, so the version, the credential and the consent are read again before the write.
- **What it never touches.** A communication's status, its decision, its batch (the
  batch's completion reads records and communications only) and the sweep, which queues
  only `score:` and `batch-record:` keys.
"""

from __future__ import annotations

import contextlib
import uuid
from dataclasses import dataclass
from typing import Final

import structlog
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models import F, Func, JSONField, Value
from procrastinate import exceptions as queue_errors
from procrastinate.jobs import Job

from intentguard.catalog import selectors as catalog_selectors
from intentguard.catalog.models import Policy
from intentguard.communications import selectors
from intentguard.communications.models import (
    Assessment,
    Backfill,
    Communication,
    LlmCallPurpose,
    ShadowAssessment,
)
from intentguard.communications.services.ingestion import LLM_QUEUE
from intentguard.communications.services.llm import check_still_permitted
from intentguard.core import queue
from intentguard.core.db import database_error_fields, violated_constraint
from intentguard.core.guards import guards_named
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.shadow import evidence_key, job_key, samples_in
from intentguard.domain.signals import split_evidence
from intentguard.modelregistry import selectors as model_selectors
from intentguard.modelregistry import services as model_services
from intentguard.modelregistry.models import ModelStatus, ModelVersion
from intentguard.scoring import pipeline
from intentguard.scoring.calibration import Calibration, from_params
from intentguard.scoring.llm.scorer import LlmScorer, LlmVerdict

log = structlog.get_logger(__name__)

SHADOW_TASK: Final = "shadow_score"
SHADOW_QUEUE: Final = "shadow"
SHADOW_PRIORITY: Final = 5  # below batch ingest (10): shadow work never delays real work
# A backfill's jobs (slice 4.11) are the lowest of all: they run when nothing else waits, after
# every live shadow job, and share the `llm-worker`'s slots with the live calls by priority.
BACKFILL_PRIORITY: Final = 1
SHADOW_TAKEN: Final = "uniq_shadowassessment_model_style"

# What a shadow job's run did.
SCORED: Final = "scored"  # at least one row written
ALREADY_SCORED: Final = "already_scored"  # every sampled style has its row
TEXT_PURGED: Final = "text_purged"  # retention emptied the text: nothing written
MODEL_DISABLED: Final = "model_disabled"
NOT_VISIBLE: Final = "not_visible"  # neither the organization's version nor the project's
NOT_SCORED: Final = "not_scored"  # the communication has no assessment to shadow
RULE_STOPPED: Final = "rule_stopped"  # no enabled rule samples it in any more
BACKFILL_STOPPED: Final = "backfill_stopped"  # its backfill was cancelled: no call was made
SELF_SCORED: Final = "self_scored"  # the backfilled version decided the call itself
RUN_OUTCOMES: Final = (
    SCORED,
    ALREADY_SCORED,
    TEXT_PURGED,
    MODEL_DISABLED,
    NOT_VISIBLE,
    NOT_SCORED,
    RULE_STOPPED,
    BACKFILL_STOPPED,
    SELF_SCORED,
)
# What a backfill's job counts: a communication that ends up with its shadow row (or needs none),
# against one that cannot be scored (the version was disabled, or it has nothing to shadow).
BACKFILL_DONE: Final = frozenset({SCORED, ALREADY_SCORED, SELF_SCORED, TEXT_PURGED})
BACKFILL_FAILED: Final = frozenset({MODEL_DISABLED, NOT_VISIBLE, NOT_SCORED})


@dataclass(frozen=True, slots=True)
class ShadowDeferral:
    """What the scoring transaction queued: how many shadow jobs, or that it could not."""

    jobs: int = 0
    failed: bool = False


class _TextPurgedError(Exception):
    """The purge emptied the text while the model scored: the write rolls back."""


class _JSONBMerge(Func):
    """`a || b` on jsonb: the right side's keys added to the left's, in one statement."""

    arg_joiner = " || "
    template = "(%(expressions)s)"
    output_field = JSONField()


def shadow_job(
    communication_id: uuid.UUID,
    model_version_id: uuid.UUID,
    *,
    prompt_style: str = "",
    remote: bool = False,
    backfill_id: uuid.UUID | None = None,
) -> Job:
    """A shadow job for one communication, model version and prompt style (what makes a
    shadow row unique, and so its key): on the `shadow` queue, or for a remote (LLM) version on
    `llm`, whose worker alone calls providers (ADR-0036); priority 5 either way. A call a guard
    decided makes none: the guard comes first, in the job as in the scoring pipeline.

    A backfill's job (slice 4.11) carries its backfill's id, runs at priority 1, and has the
    live job's key for the same style: a backfill and a live rule queue one waiting job
    between them for a communication, a version and a style, never two, and one in another
    style is no obstacle to the other."""
    arguments = {} if backfill_id is None else {"backfill_id": str(backfill_id)}
    return queue.job(
        task=SHADOW_TASK,
        queue=LLM_QUEUE if remote else SHADOW_QUEUE,
        priority=SHADOW_PRIORITY if backfill_id is None else BACKFILL_PRIORITY,
        key=job_key(communication_id, model_version_id, prompt_style),
        communication_id=str(communication_id),
        model_version_id=str(model_version_id),
        prompt_style=prompt_style,
        **arguments,
    )


def defer_shadow_jobs(communication: Communication, assessment: Assessment) -> ShadowDeferral:
    """Queue, in the caller's transaction, one shadow job per model version and prompt style
    an enabled rule of the communication's campaign samples it into, but for a rule of the very
    version and style that just scored it (`assessment`): a model is never compared
    with itself. A plain read of the rules: no lock.

    A database error here is the shadow's alone, whatever the database said (a
    statement or lock timeout, a constraint): Procrastinate's connector raises it
    wrapped (`ConnectorException`), Django's ORM as it is, and either way the savepoint
    rolls back, the error is logged by its type, SQLSTATE and constraint, and the
    decision commits without its shadows. When the savepoint itself could not be rolled
    back (the connection is gone), the transaction is lost: the error goes up, so the
    scoring job fails and is retried, instead of its commit becoming a silent
    rollback."""
    try:
        with transaction.atomic():
            rules = catalog_selectors.enabled_shadow_rules(
                communication.campaign_id, communication.org_id
            )
            pairs = sorted(
                {
                    (rule.model_version_id, rule.prompt_style)
                    for rule in rules
                    if samples_in(communication.pk, rule.pk, rule.sample_percent)
                    and not _is_self(rule.model_version_id, rule.prompt_style, assessment)
                },
                key=lambda pair: (str(pair[0]), pair[1]),
            )
            # An LLM version's job goes to the `llm` queue, also when a guard decided the
            # call: the job decides it the same way, the guard first, and makes no call
            # (ADR-0036). It is not rerouted: it is the lowest priority, nothing waits for
            # it, and it keeps its place in its model's queue.
            remote = model_selectors.remote_version_ids([model_id for model_id, _ in pairs])
            queued = 0
            for model_id, style in pairs:
                with contextlib.suppress(queue.AlreadyQueued):
                    queue.defer(
                        shadow_job(
                            communication.pk,
                            model_id,
                            prompt_style=style,
                            remote=model_id in remote,
                        )
                    )
                    queued += 1
            return ShadowDeferral(jobs=queued)
    except (queue_errors.ConnectorException, DatabaseError) as exc:
        if transaction.get_rollback():
            raise
        cause = exc.__cause__ if isinstance(exc, queue_errors.ConnectorException) else exc
        log.error(
            "shadow_defer_failed",
            communication_id=str(communication.pk),
            **database_error_fields(cause if cause is not None else exc),
        )
        return ShadowDeferral(failed=True)


def score_shadow(
    communication_id: uuid.UUID,
    model_version_id: uuid.UUID,
    *,
    backfill_id: uuid.UUID | None = None,
    prompt_style: str | None = None,
) -> str:
    """One shadow job's run: the outcome (`RUN_OUTCOMES`). A model that fails on the text
    raises, as a scoring job's would, and the job retries; nothing else is touched. A live
    job names its prompt style and scores that one; one queued before styles had a job of
    their own (`prompt_style` None) scores every style a rule samples.

    A backfill's job (`backfill_id`, slice 4.11) scores in the backfill's own prompt style
    instead of the live rules' (it needs no rule), makes no call once its backfill is no longer
    running (`backfill_stopped`: it was cancelled), and its calls say `backfill`."""
    backfill = None
    if backfill_id is not None:
        backfill = selectors.running_backfill(backfill_id)
        if backfill is None or backfill.model_version_id != model_version_id:
            return BACKFILL_STOPPED
    communication = selectors.communication_for_shadow(communication_id)
    model = model_selectors.version_by_id(model_version_id)
    skipped = _skipped(communication, model, model_version_id)
    if skipped is not None or model is None:
        return skipped or NOT_VISIBLE
    primary = selectors.primary_assessment(communication)
    if primary is None:
        return NOT_SCORED
    if backfill is not None:
        styles = (
            [] if _is_self(model.pk, backfill.prompt_style, primary) else [backfill.prompt_style]
        )
    else:
        styles = [
            style
            for style in _sampled_styles(communication, model, primary)
            if prompt_style is None or style == prompt_style
        ]
    done = selectors.shadowed_styles(communication, model.pk)
    todo = [style for style in styles if style not in done]
    if not todo:
        if backfill is not None:
            return ALREADY_SCORED if styles else SELF_SCORED
        return ALREADY_SCORED if styles else RULE_STOPPED
    purpose = LlmCallPurpose.BACKFILL if backfill is not None else LlmCallPurpose.SHADOW
    return _score_styles(communication, model, primary, todo, purpose=purpose)


def _skipped(
    communication: Communication, model: ModelVersion | None, model_version_id: uuid.UUID
) -> str | None:
    """Why the job scores nothing before it reads a rule, or None."""
    if communication.text is None:
        return TEXT_PURGED
    if model is None or model.org_id not in (None, communication.org_id):
        log.warning(
            "shadow_model_not_visible",
            communication_id=str(communication.pk),
            model_version_id=str(model_version_id),
        )
        return NOT_VISIBLE
    if model.status == ModelStatus.DISABLED:
        return MODEL_DISABLED
    return None


def _score_styles(
    communication: Communication,
    model: ModelVersion,
    primary: Assessment,
    styles: list[str],
    *,
    purpose: str = LlmCallPurpose.SHADOW,
) -> str:
    """Each style scored outside any transaction, then written in its own."""
    assert communication.text is not None  # noqa: S101 - `_skipped` returned for a purge
    prepared = pipeline.prepare(communication.text)
    policy = primary.policy
    params = PolicyParams(
        threshold=policy.threshold, review_low=policy.review_low, review_high=policy.review_high
    )
    written = 0
    for style in styles:
        scorer = model_services.shadow_scorer(
            model,
            style or None,
            org_id=communication.org_id,
            communication_id=communication.pk,
            purpose=purpose,
        )
        result = pipeline.assess(
            prepared,
            scorer,
            params,
            calibration=_calibration(model, scorer.prompt_style),
            score_kind=policy.score_kind,
            guards=guards_named(communication.guard_set),
        )
        outcome = _record(communication, model, policy, primary, result)
        if outcome == TEXT_PURGED:
            return TEXT_PURGED
        written += outcome == SCORED
    return SCORED if written else ALREADY_SCORED


def store_batched(
    communication: Communication, model: ModelVersion, backfill: Backfill, verdict: LlmVerdict
) -> str:
    """The answer a provider's batch gave for `communication` (slice 4.11), stored as its
    shadow row through the very path `score_shadow` writes by: the pipeline's assessment of the
    text (a guard still decides what it decides, and the batch's answer is then not used), the
    row and its evidence text in one transaction, and, for an LLM, the credential and the
    consent read again before the write, so an answer that arrives after a revocation is
    discarded (`LlmCredentialRevokedError`, `LlmConsentMissingError`, raised to the caller).
    The outcome is one of `RUN_OUTCOMES`; a text purged since the submission is `text_purged`
    and nothing is written."""
    if communication.text is None:
        return TEXT_PURGED
    if model.status == ModelStatus.DISABLED:
        return MODEL_DISABLED
    primary = selectors.primary_assessment(communication)
    if primary is None:
        return NOT_SCORED
    style = backfill.prompt_style
    if _is_self(model.pk, style, primary):
        return SELF_SCORED
    if style in selectors.shadowed_styles(communication, model.pk):
        return ALREADY_SCORED
    policy = primary.policy
    params = PolicyParams(
        threshold=policy.threshold, review_low=policy.review_low, review_high=policy.review_high
    )
    scorer = LlmScorer(name=model.name, version=model.version, call=lambda _text: verdict)
    result = pipeline.assess(
        pipeline.prepare(communication.text),
        scorer,
        params,
        calibration=_calibration(model, None),
        score_kind=policy.score_kind,
        guards=guards_named(communication.guard_set),
    )
    return _record(communication, model, policy, primary, result)


def _is_self(model_version_id: uuid.UUID, prompt_style: str, primary: Assessment) -> bool:
    """Whether the rule would shadow the call with the version and style that decided it."""
    return model_version_id == primary.model_version_id and prompt_style == primary.prompt_style


def _sampled_styles(
    communication: Communication, model: ModelVersion, primary: Assessment
) -> list[str]:
    """The prompt styles of the campaign's enabled rules for `model` that sample the
    communication in and were started before it was scored: a rule covers what is scored
    while it runs, and a stopped one nothing more; never the style the call was decided
    in when `model` decided it (after a cutover a rule would otherwise compare the model
    with itself)."""
    rules = catalog_selectors.enabled_shadow_rules(communication.campaign_id, communication.org_id)
    return sorted(
        {
            rule.prompt_style
            for rule in rules
            if rule.model_version_id == model.pk
            and rule.created_at <= primary.created_at
            and samples_in(communication.pk, rule.pk, rule.sample_percent)
            and not _is_self(model.pk, rule.prompt_style, primary)
        }
    )


def file_evidence(communication_id: uuid.UUID, shadow_id: uuid.UUID, text: object) -> bool:
    """The shadow row's evidence text added to its communication's, under its own key, in
    one UPDATE (`||` on jsonb: no read-modify-write) that matches only while the text is
    there, read again after any lock it waited for. Whether it was filed. It takes the
    communication's row lock until the caller's transaction ends: the purge, selecting
    `FOR UPDATE SKIP LOCKED`, passes the row by until then, and empties it next run.

    `updated_at` is left as it was: a batch's `completed_at` is its communications'
    last change (`selectors.last_activity`), and a shadow is no change of theirs."""
    filed = Communication.objects.filter(pk=communication_id, text__isnull=False).update(
        evidence_text=_JSONBMerge(
            F("evidence_text"),
            Value({evidence_key(shadow_id): text}, output_field=JSONField()),
        )
    )
    return bool(filed)


def _calibration(model: ModelVersion, prompt_style: str | None) -> Calibration | None:
    row = model_selectors.calibration_for(model, prompt_style)
    return None if row is None else from_params(row.method, row.params)


def _record(
    communication: Communication,
    model: ModelVersion,
    policy: Policy,
    primary: Assessment,
    result: pipeline.AssessmentResult,
) -> str:
    """The row and its evidence text, in one transaction, only while the text is there."""
    structure, text = split_evidence(result.evidence)
    try:
        with transaction.atomic():
            if result.guard is None and model.family == model_services.LLM_FAMILY:
                # An LLM's answer is discarded once its credential or consent was revoked
                # during the call (ADR-0036).
                check_still_permitted(model)
            row = ShadowAssessment.objects.create(
                org_id=communication.org_id,
                communication=communication,
                model_version=model,
                policy=policy,
                primary=primary,
                prompt_style=result.prompt_style or "",
                scored_scope=result.scope,
                label=result.label,
                score=result.score,
                calibrated_score=result.calibrated_score,
                score_kind=result.score_kind,
                calibration_missing=result.calibration_missing,
                guard=result.guard or "",
                guard_set=result.guard_set,
                insufficient_signal=result.insufficient_signal,
                opt_out_detected=result.opt_out_detected,
                evidence_structure=structure,
                latency_ms=result.latency_ms,
            )
            if not file_evidence(communication.pk, row.pk, text):
                raise _TextPurgedError
    except _TextPurgedError:
        return TEXT_PURGED
    except IntegrityError as exc:
        if violated_constraint(exc) != SHADOW_TAKEN:
            raise
        return ALREADY_SCORED  # a run that overlapped this one wrote it first
    return SCORED

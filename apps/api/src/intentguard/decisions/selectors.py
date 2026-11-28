from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from django.db.models import (
    Case,
    CharField,
    DateTimeField,
    Exists,
    F,
    FloatField,
    OuterRef,
    Prefetch,
    Q,
    QuerySet,
    Subquery,
    UUIDField,
    Value,
    When,
)
from django.db.models.expressions import Combinable
from django.db.models.functions import Cast, Coalesce, Concat, ExtractMonth, ExtractYear, LPad
from django.db.models.lookups import Exact, GreaterThanOrEqual

from intentguard.catalog.models import Campaign
from intentguard.communications import selectors as communication_selectors
from intentguard.communications.models import Assessment, Communication, CommunicationStatus
from intentguard.core.errors import NotFoundError
from intentguard.customers import selectors as customer_selectors
from intentguard.customers.models import Customer
from intentguard.decisions.models import CurrentDecision, Decision, DecisionInput, PendingWindow
from intentguard.domain.fusion import VERDICT_CONTESTED
from intentguard.domain.labels import DecisionSource, DecisionStatus, Label
from intentguard.domain.shadow import CONTINUE, REVIEW, STOP
from intentguard.domain.windows import (
    DEFAULT_WINDOW,
    EARLIEST_EVENT,
    MONTHLY,
    ROLLING_30D,
    ROLLING_SPAN,
    monthly_window,
)
from intentguard.orgs.models import Organization

# What a decision payload reads through a relation: the customer and campaign it names,
# the policy version applied and the author's email (`author_display`).
_PAYLOAD_RELATIONS = ("customer__merged_into", "campaign", "policy", "created_by")


def inputs_prefetch(lookup: str = "inputs") -> Prefetch[str, QuerySet[DecisionInput], str]:
    """A decision's inputs as its payload reads them: each with its assessment's
    communication (`DecisionInput.communication_id`), the assessment's evidence left in
    the database."""
    return Prefetch(
        lookup,
        queryset=DecisionInput.objects.select_related("assessment").defer(
            "assessment__evidence_structure"
        ),
    )


def decisions_of(
    org: Organization, *, customer_mid: str | None = None, campaign_id: uuid.UUID | None = None
) -> QuerySet[Decision]:
    qs = (
        Decision.objects.for_org(org)
        .select_related(*_PAYLOAD_RELATIONS)
        .prefetch_related(inputs_prefetch())
    )
    if customer_mid:
        # The whole merge group: a merged customer's versions stay on its own rows.
        qs = qs.filter(customer_id__in=customer_selectors.merge_group_ids_of(org, customer_mid))
    if campaign_id is not None:
        qs = qs.filter(campaign_id=campaign_id)
    return qs


def producing_communication() -> Coalesce:
    """For an `annotate(communication_id=...)` on decision versions: the communication
    whose scoring job wrote the version (`scored_communication_id`, ADR-0035), else (a
    merge's re-fusion, a row from before `decisions/0008`) its newest input. A human
    version copies the one it judged, so it names the same communication."""
    newest_input = (
        DecisionInput.objects.filter(decision_id=OuterRef("pk"))
        .order_by("-assessment__created_at", "-assessment_id")
        .values("assessment__communication_id")[:1]
    )
    return Coalesce(F("scored_communication_id"), Subquery(newest_input), output_field=UUIDField())


def versions_with_communication(
    org: Organization, *, campaign_id: uuid.UUID | None = None
) -> QuerySet[Decision]:
    """Every decision version of the organization, oldest first, with its payload
    relations loaded and `communication_id` annotated (the exports read this)."""
    qs = (
        Decision.objects.for_org(org)
        .select_related("customer__merged_into", "campaign__product", "policy", "created_by")
        .annotate(communication_id=producing_communication())
    )
    if campaign_id is not None:
        qs = qs.filter(campaign_id=campaign_id)
    return qs.order_by("created_at", "id")


def decision_or_404(org: Organization, decision_id: uuid.UUID) -> Decision:
    decision = decisions_of(org).filter(pk=decision_id).first()
    if decision is None:
        raise NotFoundError("Decision not found")
    return decision


def current_decision_for(
    org: Organization, customer: Customer, campaign: Campaign
) -> CurrentDecision | None:
    """The current decision for the pair, from the `decisions_current` view (v3): the
    current version of the pair's newest window, newest across the customer's merge
    group, so a merged customer's is its survivor's."""
    return (
        CurrentDecision.objects.for_org(org)
        .filter(
            customer_id=customer_selectors.effective_customer_id(org, customer.pk),
            campaign_id=campaign.pk,
        )
        .select_related(*_PAYLOAD_RELATIONS)
        .first()
    )


def current_in_window(
    org: Organization | uuid.UUID,
    customer_ids: Sequence[uuid.UUID],
    campaign_id: uuid.UUID,
    window_id: str,
) -> Decision | None:
    """A window's own current version, from the base table: `decisions_current`'s rule
    inside one window (the highest version of each customer's series, then the newest
    across the merge group by `created_at`, version and id), with its inputs. The
    engine reads it under the effective customer's lock, so it is the one the next
    version supersedes (ADR-0035)."""
    heads = list(
        Decision.objects.for_org(org)
        .filter(customer_id__in=list(customer_ids), campaign_id=campaign_id, window_id=window_id)
        .order_by("customer_id", "-version")
        .distinct("customer_id")
        .prefetch_related("inputs")
    )
    if not heads:
        return None
    return max(heads, key=lambda d: (d.created_at, d.version, d.pk))


def assessment_behind(decision: Decision) -> Assessment | None:
    """The input assessment the decision is shown with, with its communication and
    model: that of the communication whose job wrote it when that one is an input, else
    the newest input's."""
    inputs = Assessment.objects.filter(decision_inputs__decision=decision).select_related(
        "communication", "model_version"
    )
    if decision.scored_communication_id is not None:
        scored = inputs.filter(communication_id=decision.scored_communication_id).first()
        if scored is not None:
            return scored
    return inputs.order_by("-created_at", "-id").first()


def is_contested_review(decision: Decision) -> bool:
    """An engine version in review because new evidence disagreed with a person's
    verdict (ADR-0035): one of its inputs carries `verdict_contested`. Its inputs are
    loaded."""
    return (
        decision.source == DecisionSource.ENGINE
        and decision.status == DecisionStatus.REQUIRES_REVIEW
        and any(given.review_reason == VERDICT_CONTESTED for given in decision.inputs.all())
    )


def verdict_holder(current: Decision | None) -> Decision | None:
    """The human version that holds a window (ADR-0035): the window's current version
    when a person wrote it, or the newest human version before it when every version
    after that one is a contested review; None otherwise. Walked back through
    `supersedes`, at most as many steps as the window has versions."""
    version = current
    seen: set[uuid.UUID] = set()
    while version is not None and version.pk not in seen:
        if version.source != DecisionSource.ENGINE:
            return version
        if not is_contested_review(version) or version.supersedes_id is None:
            return None
        seen.add(version.pk)
        version = (
            Decision.objects.prefetch_related("inputs").filter(pk=version.supersedes_id).first()
        )
    return None


def guards_behind(decision: Decision) -> list[str]:
    """The guard of every assessment that fed the decision (ADR-0035: an opt-out in any
    input of a fused version locks it)."""
    return list(
        Assessment.objects.filter(decision_inputs__decision=decision).values_list(
            "guard", flat=True
        )
    )


def decision_for_communication(communication: Communication) -> Decision | None:
    """The decision version that covers this communication: the newest it produced (its
    own in a per-communication campaign, or a fused one its scoring wrote), else, for a
    windowed campaign's communication that is settled (scored but changing nothing in its
    window, ADR-0035; or failed or skipped, slice 4.8, so its page shows the review its
    window got at the cutoff), the current version of that window; None while it is
    pending. `inputs[].communication_id` says whether it is one of the inputs. Two
    indexed reads, the newest winning: by the job's communication
    (`ix_decision_scored_comm`), and, for a version no job wrote (a merge's re-fusion, a
    row from before `decisions/0008`), by its inputs."""
    by_job = (
        Decision.objects.for_org(communication.org_id)
        .filter(scored_communication_id=communication.pk)
        .order_by("-created_at", "-version", "-id")
        .values_list("pk", "created_at", "version")
        .first()
    )
    read = DecisionInput.objects.filter(assessment__communication=communication)
    by_input = (
        Decision.objects.for_org(communication.org_id)
        .filter(pk__in=read.values("decision_id"), scored_communication_id__isnull=True)
        .annotate(producer=producing_communication())
        .filter(producer=communication.pk)
        .order_by("-created_at", "-version", "-id")
        .values_list("pk", "created_at", "version")
        .first()
    )
    found = [row for row in (by_job, by_input) if row is not None]
    if found:
        newest = max(found, key=lambda row: (row[1], row[2], row[0]))[0]
        return _with_payload(newest)
    if communication.status == CommunicationStatus.PENDING:
        return None
    window_id = _window_id_of(communication)
    if window_id is None:
        return None
    group = customer_selectors.merge_group_ids(communication.customer)
    current = current_in_window(communication.org_id, group, communication.campaign_id, window_id)
    return None if current is None else _with_payload(current.pk)


def _with_payload(decision_id: uuid.UUID) -> Decision:
    return (
        Decision.objects.select_related(*_PAYLOAD_RELATIONS)
        .prefetch_related(inputs_prefetch())
        .get(pk=decision_id)
    )


def _window_id_of(communication: Communication) -> str | None:
    """The window a windowed campaign's communication is decided in; None for a
    per-communication campaign (its own version covers it)."""
    policy = communication.campaign.window_policy
    if policy == MONTHLY:
        return monthly_window(communication.event_time).id
    return ROLLING_30D if policy == ROLLING_30D else None


@dataclass(frozen=True, slots=True)
class CommunicationDetail:
    communication: Communication
    assessment: Assessment | None
    decision: Decision | None
    # The window it belongs to, while that window waits for more channels (slice 4.8).
    waiting: PendingWindow | None = None


def communication_detail(org: Organization, communication_id: uuid.UUID) -> CommunicationDetail:
    communication = communication_selectors.communication_or_404(org, communication_id)
    return CommunicationDetail(
        communication=communication,
        assessment=communication_selectors.latest_assessment(communication),
        decision=decision_for_communication(communication),
        waiting=waiting_window_of(communication),
    )


# ---- windows that wait (slice 4.8) -----------------------------------------------------


def waiting_window_of(communication: Communication) -> PendingWindow | None:
    """The waiting window a windowed campaign's communication belongs to: its month's,
    or the rolling series' while its event time is inside the window's last bounds;
    None when its window is decided or the campaign decides per communication. The row
    is the effective customer's (the pending state follows a merge)."""
    window_id = _window_id_of(communication)
    if window_id is None:
        return None
    effective = customer_selectors.effective_customer_id(
        communication.org_id, communication.customer_id
    )
    waiting = (
        PendingWindow.objects.for_org(communication.org_id)
        .filter(customer_id=effective, campaign_id=communication.campaign_id, window_id=window_id)
        .first()
    )
    if waiting is None:
        return None
    inside = waiting.window_start <= communication.event_time <= waiting.window_end
    return waiting if window_id != ROLLING_30D or inside else None


def waiting_window(
    org: Organization | uuid.UUID, effective_id: uuid.UUID, campaign_id: uuid.UUID, window_id: str
) -> PendingWindow | None:
    """The pair's waiting window of that id (rows are keyed by the effective customer),
    read under the effective customer's lock by a recompute."""
    return (
        PendingWindow.objects.for_org(org)
        .filter(customer_id=effective_id, campaign_id=campaign_id, window_id=window_id)
        .first()
    )


def unattended_unscored(
    *, since: datetime, after: tuple[datetime, uuid.UUID] | None, limit: int
) -> list[tuple[datetime, uuid.UUID, uuid.UUID]]:
    """Every organization's windowed communications received since `since` that will not
    be scored (`failed`, `skipped`) and whose window has neither a pending row nor a
    version that decides it (a month's, or a rolling version reaching back to within 30
    days of the event): what the `close_windows` backstop adopts, oldest receipt first,
    after `after` (a keyset of receipt and id), at most `limit`, each with its
    organization. A system read across organizations (the caller is in system scope),
    through `ix_comm_unscored_recent`; each one is then adopted in its organization's
    scope, under its effective customer's lock, where the rule is applied exactly."""
    month = Concat(
        Cast(ExtractYear("event_time", tzinfo=UTC), CharField()),
        Value("-"),
        LPad(Cast(ExtractMonth("event_time", tzinfo=UTC), CharField()), 2, Value("0")),
        output_field=CharField(),
    )
    rolling = Q(campaign__window_policy=ROLLING_30D)
    unscored = Communication.objects.filter(
        status__in=[CommunicationStatus.FAILED, CommunicationStatus.SKIPPED],
        created_at__gte=since,
        campaign__window_policy__in=[MONTHLY, ROLLING_30D],
    ).annotate(
        effective=Coalesce(F("customer__merged_into_id"), F("customer_id")),
        series=Case(When(rolling, then=Value(ROLLING_30D)), default=month),
        reach=Case(
            When(rolling, then=F("event_time") - Value(ROLLING_SPAN)),
            default=Value(EARLIEST_EVENT),
            output_field=DateTimeField(),
        ),
    )
    waits = PendingWindow.objects.filter(
        customer_id=OuterRef("effective"),
        campaign_id=OuterRef("campaign_id"),
        window_id=OuterRef("series"),
    )
    in_series = Decision.objects.filter(
        campaign_id=OuterRef("campaign_id"),
        window_id=OuterRef("series"),
        window_end__gte=OuterRef("reach"),
    )
    # The effective customer's own series and its merged customers' apart, so each probe
    # reads the series' unique index (customer, campaign, window).
    decided = in_series.filter(customer_id=OuterRef("effective"))
    decided_merged = in_series.filter(customer__merged_into_id=OuterRef("effective"))
    if after is not None:
        at, pk = after
        unscored = unscored.filter(Q(created_at__gt=at) | Q(created_at=at, pk__gt=pk))
    return list(
        unscored.filter(~Exists(waits), ~Exists(decided), ~Exists(decided_merged))
        .order_by("created_at", "pk")
        .values_list("created_at", "pk", "org_id")[:limit]
    )


def unscored_communication(communication_id: uuid.UUID) -> Communication | None:
    """A communication the backstop adopts, with its campaign and customer."""
    return (
        Communication.objects.select_related("campaign", "customer")
        .filter(pk=communication_id)
        .first()
    )


def pending_window(pending_id: uuid.UUID) -> PendingWindow | None:
    """A waiting window by id, with its campaign: what the sweep reads, before and again
    under the effective customer's lock."""
    return PendingWindow.objects.select_related("campaign").filter(pk=pending_id).first()


def due_windows(
    *, now: datetime, after: tuple[datetime, uuid.UUID] | None, limit: int
) -> list[tuple[datetime, uuid.UUID, uuid.UUID]]:
    """Every organization's waiting windows whose cutoff is at or before `now`, oldest
    cutoff first and after `after` (a keyset of cutoff and id), at most `limit`, each with
    its organization: what the `close_windows` sweep reads (`ix_pendingwindow_cutoff`). A
    system read across organizations (the caller is in system scope), as the batch sweep's
    is; each window is then decided in its organization's scope."""
    due = PendingWindow.objects.filter(cutoff_at__lte=now)
    if after is not None:
        at, pk = after
        due = due.filter(Q(cutoff_at__gt=at) | Q(cutoff_at=at, pk__gt=pk))
    return list(due.order_by("cutoff_at", "pk").values_list("cutoff_at", "pk", "org_id")[:limit])


# ---- what a comparison of models reads (ADR-0032) ------------------------------------------


def _sole_engine_input(assessment: OuterRef | F) -> QuerySet[DecisionInput]:
    """The input of the per-communication engine decision that read `assessment` alone
    (window `default`): a fused decision (ADR-0035), which read a window under the
    policy of its time, is never replayed, even with one input."""
    other_inputs = DecisionInput.objects.filter(decision=OuterRef("decision")).exclude(
        assessment=OuterRef("assessment")
    )
    return DecisionInput.objects.filter(
        assessment=assessment,
        decision__source=DecisionSource.ENGINE,
        decision__window_id=DEFAULT_WINDOW,
    ).exclude(Exists(other_inputs))


def engine_outcome(assessment: OuterRef | F) -> Subquery:
    """What the engine decided from `assessment` alone: `review`, `stop` or `continue`;
    null when there is no such decision (a fused one)."""
    outcome = Case(
        When(decision__status=DecisionStatus.REQUIRES_REVIEW, then=Value(REVIEW)),
        When(decision__to_stop=True, then=Value(STOP)),
        default=Value(CONTINUE),
        output_field=CharField(),
    )
    return Subquery(
        _sole_engine_input(assessment).annotate(outcome=outcome).values("outcome")[:1],
        output_field=CharField(),
    )


def engine_score_used(assessment: OuterRef | F) -> Subquery:
    """The score the engine decision that read `assessment` read (its input's)."""
    return Subquery(
        DecisionInput.objects.filter(assessment=assessment, decision__source=DecisionSource.ENGINE)
        .order_by("decision__created_at")
        .values("score_used")[:1],
        output_field=FloatField(),
    )


def replayed_outcome(
    *,
    label: Combinable,
    score_used: Combinable,
    threshold: Combinable,
    opt_out: Combinable,
    calibration_missing: Combinable,
) -> Case:
    """What the engine would decide from an assessment with these values, in SQL:
    `domain.decisions.engine_decision`, the rule `services.record_decision` applies (a
    calibrated policy that met no calibration goes to review; an opt-out or a disengaged
    label stops; an interested label at or over the threshold continues; anything else
    is review). `test_replay_rule.py` holds the two together over random values: change
    one, and it fails until the other follows."""
    return Case(
        When(Exact(calibration_missing, Value(True)), then=Value(REVIEW)),
        When(
            Q(Exact(opt_out, Value(True))) | Q(Exact(label, Value(Label.DISENGAGED.value))),
            then=Value(STOP),
        ),
        When(
            Q(Exact(label, Value(Label.INTERESTED.value)))
            & Q(GreaterThanOrEqual(score_used, threshold)),
            then=Value(CONTINUE),
        ),
        default=Value(REVIEW),
        output_field=CharField(),
    )

"""Review reads (ADR-0019): the queue, derived from current state, its summary, and
the review history."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db.models import Count, Exists, OuterRef, Q, QuerySet
from django.utils import timezone

from intentguard.catalog.models import Campaign
from intentguard.communications.models import Assessment
from intentguard.core.errors import NotFoundError
from intentguard.customers import selectors as customer_selectors
from intentguard.customers.models import ConflictStatus, IdentityConflict
from intentguard.decisions import selectors as decision_selectors
from intentguard.decisions.models import CurrentDecision, Decision, DecisionInput
from intentguard.domain.fusion import VERDICT_CONTESTED
from intentguard.domain.labels import DecisionStatus
from intentguard.orgs.models import Membership, Organization
from intentguard.reviews.models import AssignmentSubject, Review, ReviewAssignment

MIN_SEARCH_CHARS = 2
Assignee = str  # "any", "me" or "unassigned"
_DECISION_RELATIONS = ("customer__merged_into", "campaign__product", "policy", "created_by")
_REVIEW_RELATIONS = (
    "reviewer",
    "decision",
    "resulting_decision__customer__merged_into",
    "resulting_decision__campaign",
    "resulting_decision__policy",
    "resulting_decision__created_by",
    "conflict",
    "survivor",
)


@dataclass(frozen=True, slots=True)
class QueueItem:
    """One pair waiting for review: its current version and what the reviewer needs
    beside it."""

    decision: CurrentDecision
    communication_id: uuid.UUID | None
    assessment: Assessment | None
    entered_at: datetime
    due_at: datetime | None
    overdue: bool
    assignment: ReviewAssignment | None
    # Why the band could not read the score, when that sent it here (ADR-0031): a code
    # of the input behind it (`calibration_missing`, `calibration_missing_for_style`,
    # `verdict_contested`), or the version's own (`no_valid_input`: a window decided at
    # its cutoff with no assessment, slice 4.8).
    review_reason: str = ""

    @property
    def campaign(self) -> Campaign:
        return self.decision.campaign


@dataclass(frozen=True, slots=True)
class QueueSummary:
    open: int
    unassigned: int
    mine: int
    overdue: int
    # Identity conflicts waiting (ADR-0022), counted the same way.
    conflicts_open: int
    conflicts_unassigned: int
    conflicts_mine: int
    conflicts_overdue: int


@dataclass(frozen=True, slots=True)
class ConflictQueueItem:
    """One identity conflict waiting for review."""

    conflict: IdentityConflict
    entered_at: datetime
    due_at: datetime | None
    overdue: bool
    assignment: ReviewAssignment | None


def _assignments(org: Organization, me: Membership | None = None) -> QuerySet[ReviewAssignment]:
    """The pair's assignments: keyed on the row's effective customer, or on a customer
    merged into it since the assignment was made (ADR-0017: it follows the merge at
    read time)."""
    qs = ReviewAssignment.objects.filter(
        Q(customer_id=OuterRef("customer_id"))
        | Q(customer__merged_into_id=OuterRef("customer_id")),
        org=org,
        subject_kind=AssignmentSubject.DECISION,
        campaign_id=OuterRef("campaign_id"),
        window_id=OuterRef("window_id"),
    )
    return qs.filter(assignee=me) if me is not None else qs


def in_review(org: Organization) -> QuerySet[CurrentDecision]:
    """The pairs whose current version needs review: the queue, unfiltered."""
    return CurrentDecision.objects.for_org(org).filter(status=DecisionStatus.REQUIRES_REVIEW)


def _overdue_before(org: Organization, now: datetime) -> datetime | None:
    """Versions that entered the queue before this moment are overdue; None without an SLA."""
    if not org.review_sla_hours:
        return None
    return now - timedelta(hours=org.review_sla_hours)


def queue_decisions(
    org: Organization,
    *,
    me: Membership,
    assignee: Assignee = "any",
    campaign_id: uuid.UUID | None = None,
    overdue: bool | None = None,
    q: str | None = None,
    now: datetime | None = None,
) -> QuerySet[CurrentDecision]:
    """The queue, filtered; the caller pages it oldest first."""
    now = now or timezone.now()
    qs = in_review(org).select_related(*_DECISION_RELATIONS)
    if assignee == "me":
        qs = qs.filter(Exists(_assignments(org, me)))
    elif assignee == "unassigned":
        qs = qs.filter(~Exists(_assignments(org)))
    if campaign_id is not None:
        qs = qs.filter(campaign_id=campaign_id)
    if overdue is not None:
        before = _overdue_before(org, now)
        if before is None:
            qs = qs.none() if overdue else qs
        else:
            qs = qs.filter(created_at__lt=before) if overdue else qs.filter(created_at__gte=before)
    if q and len(term := q.strip()) >= MIN_SEARCH_CHARS:
        qs = qs.filter(Q(customer__mid__icontains=term) | Q(customer__full_name__icontains=term))
    return qs


def queue_items(
    org: Organization, rows: Sequence[CurrentDecision], *, now: datetime | None = None
) -> list[QueueItem]:
    """The page's rows with their assessment and assignment, loaded in two queries."""
    now = now or timezone.now()
    before = _overdue_before(org, now)
    sla = timedelta(hours=org.review_sla_hours) if org.review_sla_hours else None
    behind = _inputs_behind(rows)
    # A version with no input carries its code itself (`no_valid_input`).
    own_codes = dict(
        Decision.objects.for_org(org)
        .filter(pk__in=[row.pk for row in rows])
        .exclude(review_reason="")
        .values_list("pk", "review_reason")
    )
    customers = {row.customer_id for row in rows}
    # Keyed on the effective customer; an assignment made on a customer merged since
    # follows the merge, and the newest wins when both exist.
    assignments: dict[tuple[uuid.UUID, uuid.UUID, str], ReviewAssignment] = {}
    for a in (
        ReviewAssignment.objects.for_org(org)
        .filter(
            Q(customer_id__in=customers) | Q(customer__merged_into_id__in=customers),
            subject_kind=AssignmentSubject.DECISION,
            campaign_id__in={row.campaign_id for row in rows},
        )
        .select_related("assignee__user", "customer")
        .order_by("created_at")
    ):
        customer = a.customer
        if customer is None or a.campaign_id is None:  # never for a decision assignment
            continue
        effective = customer.merged_into_id or customer.pk
        assignments[(effective, a.campaign_id, a.window_id)] = a
    return [
        QueueItem(
            decision=row,
            communication_id=(
                given.assessment.communication_id
                if (given := behind.get(row.pk)) is not None
                else None
            ),
            assessment=given.assessment if given is not None else None,
            entered_at=row.created_at,
            due_at=row.created_at + sla if sla else None,
            overdue=before is not None and row.created_at < before,
            assignment=assignments.get((row.customer_id, row.campaign_id, row.window_id)),
            review_reason=(
                given.review_reason
                if given is not None and given.review_reason
                else own_codes.get(row.pk, "")
            ),
        )
        for row in rows
    ]


@dataclass(frozen=True, slots=True)
class _Behind:
    assessment: Assessment
    review_reason: str


def _inputs_behind(rows: Sequence[CurrentDecision]) -> dict[uuid.UUID, _Behind]:
    """The assessment each decision is shown with (`decision_selectors.assessment_behind`'s
    rule: the input of the communication whose job wrote it, else the newest input), and
    the review code of any of its inputs: a fused version's may be an older input's."""
    scored = {row.pk: row.scored_communication_id for row in rows}
    shown: dict[uuid.UUID, Assessment] = {}
    reasons: dict[uuid.UUID, str] = {}
    inputs = (
        DecisionInput.objects.filter(decision_id__in=list(scored))
        .select_related("assessment")
        .order_by("-assessment__created_at", "-assessment_id")
    )
    for given in inputs:  # newest first
        if given.assessment.communication_id == scored[given.decision_id]:
            shown[given.decision_id] = given.assessment  # the job's own input wins
        elif given.decision_id not in shown:
            shown[given.decision_id] = given.assessment
        # A contested verdict says so first; else any input's code (ADR-0031's).
        if given.review_reason == VERDICT_CONTESTED:
            reasons[given.decision_id] = VERDICT_CONTESTED
        elif given.review_reason:
            reasons.setdefault(given.decision_id, given.review_reason)
    return {
        decision_id: _Behind(assessment, reasons.get(decision_id, ""))
        for decision_id, assessment in shown.items()
    }


def summary(org: Organization, *, me: Membership, now: datetime | None = None) -> QueueSummary:
    now = now or timezone.now()
    before = _overdue_before(org, now)
    overdue = Q(created_at__lt=before) if before is not None else Q(pk__in=[])
    counts = (
        in_review(org)
        .annotate(assigned=Exists(_assignments(org)), owned=Exists(_assignments(org, me)))
        .aggregate(
            open=Count("id"),
            unassigned=Count("id", filter=Q(assigned=False)),
            mine=Count("id", filter=Q(owned=True)),
            overdue=Count("id", filter=overdue),
        )
    )
    conflicts = (
        open_conflicts(org)
        .annotate(
            assigned=Exists(_conflict_assignments(org)),
            owned=Exists(_conflict_assignments(org, me)),
        )
        .aggregate(
            conflicts_open=Count("id"),
            conflicts_unassigned=Count("id", filter=Q(assigned=False)),
            conflicts_mine=Count("id", filter=Q(owned=True)),
            conflicts_overdue=Count("id", filter=overdue),
        )
    )
    return QueueSummary(**counts, **conflicts)


# ---- identity conflicts (ADR-0022) -------------------------------------------------------


def _conflict_assignments(
    org: Organization, me: Membership | None = None
) -> QuerySet[ReviewAssignment]:
    qs = ReviewAssignment.objects.filter(
        org=org, subject_kind=AssignmentSubject.CONFLICT, conflict_id=OuterRef("pk")
    )
    return qs.filter(assignee=me) if me is not None else qs


def open_conflicts(org: Organization) -> QuerySet[IdentityConflict]:
    """The conflicts waiting for a verdict: the conflict queue, unfiltered."""
    return customer_selectors.conflicts_of(org, status=ConflictStatus.OPEN)


def queue_conflicts(
    org: Organization,
    *,
    me: Membership,
    assignee: Assignee = "any",
    overdue: bool | None = None,
    q: str | None = None,
    now: datetime | None = None,
) -> QuerySet[IdentityConflict]:
    """The conflict queue, filtered; the caller pages it oldest first. `q` matches a
    candidate's MID or name."""
    now = now or timezone.now()
    qs = open_conflicts(org)
    if assignee == "me":
        qs = qs.filter(Exists(_conflict_assignments(org, me)))
    elif assignee == "unassigned":
        qs = qs.filter(~Exists(_conflict_assignments(org)))
    if overdue is not None:
        before = _overdue_before(org, now)
        if before is None:
            qs = qs.none() if overdue else qs
        else:
            qs = qs.filter(created_at__lt=before) if overdue else qs.filter(created_at__gte=before)
    if q and len(term := q.strip()) >= MIN_SEARCH_CHARS:
        qs = qs.filter(
            Q(candidate_customers__mid__icontains=term)
            | Q(candidate_customers__full_name__icontains=term)
        ).distinct()
    return qs


def queue_conflict_items(
    org: Organization, rows: Sequence[IdentityConflict], *, now: datetime | None = None
) -> list[ConflictQueueItem]:
    """The page's conflicts with their assignment, loaded in one query."""
    now = now or timezone.now()
    before = _overdue_before(org, now)
    sla = timedelta(hours=org.review_sla_hours) if org.review_sla_hours else None
    assignments = {
        a.conflict_id: a
        for a in ReviewAssignment.objects.for_org(org)
        .filter(subject_kind=AssignmentSubject.CONFLICT, conflict_id__in=[r.pk for r in rows])
        .select_related("assignee__user")
    }
    return [
        ConflictQueueItem(
            conflict=row,
            entered_at=row.created_at,
            due_at=row.created_at + sla if sla else None,
            overdue=before is not None and row.created_at < before,
            assignment=assignments.get(row.pk),
        )
        for row in rows
    ]


def reviews_of(
    org: Organization,
    *,
    decision_id: uuid.UUID | None = None,
    communication_id: uuid.UUID | None = None,
    customer_mid: str | None = None,
    reviewer_user_id: uuid.UUID | None = None,
    kind: str | None = None,
) -> QuerySet[Review]:
    qs = (
        Review.objects.for_org(org)
        .select_related(*_REVIEW_RELATIONS)
        .prefetch_related(decision_selectors.inputs_prefetch("resulting_decision__inputs"))
    )
    if decision_id is not None:
        qs = qs.filter(Q(decision_id=decision_id) | Q(resulting_decision_id=decision_id))
    if communication_id is not None:
        qs = qs.filter(decision__inputs__assessment__communication_id=communication_id).distinct()
    if customer_mid:
        qs = qs.filter(
            decision__customer_id__in=customer_selectors.merge_group_ids_of(org, customer_mid)
        )
    if reviewer_user_id is not None:
        qs = qs.filter(reviewer_id=reviewer_user_id)
    if kind:
        qs = qs.filter(kind=kind)
    return qs


def review_or_404(org: Organization, review_id: uuid.UUID) -> Review:
    review = reviews_of(org).filter(pk=review_id).first()
    if review is None:
        raise NotFoundError("Review not found")
    return review


def assignment_or_404(org: Organization, assignment_id: uuid.UUID) -> ReviewAssignment:
    assignment = (
        ReviewAssignment.objects.for_org(org)
        .select_related("assignee__user")
        .filter(pk=assignment_id)
        .first()
    )
    if assignment is None:
        raise NotFoundError("Assignment not found")
    return assignment

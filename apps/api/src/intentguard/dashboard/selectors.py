"""Dashboard reads: counts, activity and the latest decision per customer.

Everything here is a query over existing rows; nothing is written and nothing
is inferred from free text (opt-outs come from the assessment's guard column).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from django.db.models import Avg, Count, Prefetch, Q, QuerySet
from django.db.models.functions import TruncDate
from django.utils import timezone

from intentguard.communications.models import Assessment, Communication, CommunicationStatus
from intentguard.customers import selectors as customer_selectors
from intentguard.dashboard.models import CustomerCampaignStatus
from intentguard.decisions import selectors as decision_selectors
from intentguard.decisions.models import CurrentDecision, PendingWindow
from intentguard.domain.labels import DecisionStatus, EngineResolution
from intentguard.domain.status import PairStatus
from intentguard.orgs.models import Organization
from intentguard.scoring.pipeline import GUARD_OPT_OUT

DEFAULT_ACTIVITY_DAYS = 14
MAX_ACTIVITY_DAYS = 90
SCORE_BUCKETS = 5


@dataclass(frozen=True, slots=True)
class Summary:
    customers_decided: int
    interested: int
    not_interested: int
    needs_review: int
    average_score: float | None
    opt_outs: int
    communications_total: int
    communications_pending: int
    communications_scored: int
    communications_failed: int
    # Customer-campaign pairs by status (ADR-0021): tries and no contact, reached with
    # no communication yet, and communications with no decision yet.
    not_contacted: int
    contacted: int
    awaiting_decision: int


@dataclass(frozen=True, slots=True)
class StatusSummary:
    """Customer-campaign pairs per status (`customer_campaign_status`)."""

    total: int
    needs_review: int
    interested: int
    not_interested: int
    awaiting_decision: int
    contacted: int
    not_contacted: int


@dataclass(frozen=True, slots=True)
class ActivityDay:
    day: date
    communications: int
    average_score: float | None


@dataclass(frozen=True, slots=True)
class ScoreBucket:
    low: float
    high: float
    count: int


def _decisions(org: Organization, campaign_id: uuid.UUID | None) -> QuerySet[CurrentDecision]:
    qs = CurrentDecision.objects.for_org(org)
    return qs.filter(campaign_id=campaign_id) if campaign_id else qs


def _communications(org: Organization, campaign_id: uuid.UUID | None) -> QuerySet[Communication]:
    qs = Communication.objects.for_org(org)
    return qs.filter(campaign_id=campaign_id) if campaign_id else qs


def _assessments(org: Organization, campaign_id: uuid.UUID | None) -> QuerySet[Assessment]:
    qs = Assessment.objects.for_org(org)
    return qs.filter(communication__campaign_id=campaign_id) if campaign_id else qs


def summary(org: Organization, campaign_id: uuid.UUID | None = None) -> Summary:
    decisions = _decisions(org, campaign_id).aggregate(
        total=Count("id"),
        interested=Count("id", filter=Q(engine_resolution=EngineResolution.INTERESTED)),
        not_interested=Count("id", filter=Q(engine_resolution=EngineResolution.NOT_INTERESTED)),
        needs_review=Count("id", filter=Q(status=DecisionStatus.REQUIRES_REVIEW)),
        average_score=Avg("aggregate_score"),
    )
    communications = _communications(org, campaign_id).aggregate(
        total=Count("id"),
        pending=Count("id", filter=Q(status=CommunicationStatus.PENDING)),
        scored=Count("id", filter=Q(status=CommunicationStatus.SCORED)),
        failed=Count("id", filter=Q(status=CommunicationStatus.FAILED)),
    )
    opt_outs = _assessments(org, campaign_id).filter(guard=GUARD_OPT_OUT).count()
    pairs = status_summary(org, campaign_id)
    average = decisions["average_score"]
    return Summary(
        customers_decided=decisions["total"],
        interested=decisions["interested"],
        not_interested=decisions["not_interested"],
        needs_review=decisions["needs_review"],
        average_score=round(float(average), 3) if average is not None else None,
        opt_outs=opt_outs,
        communications_total=communications["total"],
        communications_pending=communications["pending"],
        communications_scored=communications["scored"],
        communications_failed=communications["failed"],
        not_contacted=pairs.not_contacted,
        contacted=pairs.contacted,
        awaiting_decision=pairs.awaiting_decision,
    )


# ---- customer-campaign status (ADR-0021) ---------------------------------------------


def _statuses(org: Organization, campaign_id: uuid.UUID | None) -> QuerySet[CustomerCampaignStatus]:
    qs = CustomerCampaignStatus.objects.for_org(org)
    return qs.filter(campaign_id=campaign_id) if campaign_id else qs


def customer_status_of(
    org: Organization,
    *,
    campaign_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
    status: str | None = None,
    customer_mid: str | None = None,
    waiting: bool = False,
) -> QuerySet[CustomerCampaignStatus]:
    """The organization's pairs, with their customer, campaign and product loaded
    after the page is read (three bounded lookups): joined into the page query, the
    planner has taken whole shared tables for small ones and hashed them before the
    sort and limit. `customer_mid` names the whole merge group, which the view keys
    on the survivor, so one MID of it finds the row. With `waiting`, the pairs' waiting
    windows too (slice 4.8: one more lookup, `CustomerCampaignStatus.waiting`)."""
    qs = _statuses(org, campaign_id).prefetch_related("customer__merged_into", "campaign__product")
    if waiting:
        qs = qs.prefetch_related(
            Prefetch(
                "customer__pending_windows",
                queryset=PendingWindow.objects.for_org(org).order_by("cutoff_at", "pk"),
            )
        )
    if product_id is not None:
        qs = qs.filter(product_id=product_id)
    if status:
        qs = qs.filter(status=status)
    if customer_mid:
        qs = qs.filter(customer_id__in=customer_selectors.merge_group_ids_of(org, customer_mid))
    return qs


def status_summary(org: Organization, campaign_id: uuid.UUID | None = None) -> StatusSummary:
    counts = _statuses(org, campaign_id).aggregate(
        total=Count("id"),
        **{status.value: Count("id", filter=Q(status=status.value)) for status in PairStatus},
    )
    return StatusSummary(
        total=counts["total"],
        needs_review=counts[PairStatus.NEEDS_REVIEW.value],
        interested=counts[PairStatus.INTERESTED.value],
        not_interested=counts[PairStatus.NOT_INTERESTED.value],
        awaiting_decision=counts[PairStatus.AWAITING_DECISION.value],
        contacted=counts[PairStatus.CONTACTED.value],
        not_contacted=counts[PairStatus.NOT_CONTACTED.value],
    )


def activity(
    org: Organization, campaign_id: uuid.UUID | None = None, *, days: int = DEFAULT_ACTIVITY_DAYS
) -> list[ActivityDay]:
    """Calls per day by when they happened (`event_time`, UTC) over the last `days`
    days, zero-filled, with the average score of their assessments. Counting by
    the date of call, not by when a record arrived, keeps imported history on
    the days it belongs to."""
    days = max(1, min(days, MAX_ACTIVITY_DAYS))
    today = timezone.now().astimezone(UTC).date()
    start = datetime(today.year, today.month, today.day, tzinfo=UTC) - timedelta(days=days - 1)
    calls = {
        row["day"]: row["n"]
        for row in _communications(org, campaign_id)
        .filter(event_time__gte=start)
        .annotate(day=TruncDate("event_time", tzinfo=UTC))
        .values("day")
        .annotate(n=Count("id"))
    }
    scores = {
        row["day"]: row["avg"]
        for row in _assessments(org, campaign_id)
        .filter(communication__event_time__gte=start)
        .annotate(day=TruncDate("communication__event_time", tzinfo=UTC))
        .values("day")
        .annotate(avg=Avg("score"))
    }
    out: list[ActivityDay] = []
    for offset in range(days):
        day = start.date() + timedelta(days=offset)
        avg = scores.get(day)
        out.append(
            ActivityDay(
                day=day,
                communications=calls.get(day, 0),
                average_score=round(float(avg), 3) if avg is not None else None,
            )
        )
    return out


def score_distribution(
    org: Organization, campaign_id: uuid.UUID | None = None
) -> list[ScoreBucket]:
    """Assessment scores in five equal buckets; the last one includes 1.0."""
    counts = [0] * SCORE_BUCKETS
    for score in _assessments(org, campaign_id).values_list("score", flat=True):
        index = min(int(score * SCORE_BUCKETS), SCORE_BUCKETS - 1)
        counts[index] += 1
    width = 1 / SCORE_BUCKETS
    return [
        ScoreBucket(low=round(i * width, 2), high=round((i + 1) * width, 2), count=counts[i])
        for i in range(SCORE_BUCKETS)
    ]


def results(org: Organization, campaign_id: uuid.UUID | None = None) -> QuerySet[CurrentDecision]:
    """The latest decision per customer (the survivor, for a merged pair), with the
    communication that produced it."""
    return (
        _decisions(org, campaign_id)
        .select_related("customer__merged_into", "campaign__product", "policy", "created_by")
        .annotate(communication_id=decision_selectors.producing_communication())
    )

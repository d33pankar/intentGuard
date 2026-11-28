from __future__ import annotations

import uuid
from datetime import date, datetime

from ninja import Schema

from intentguard.catalog.schemas import CampaignBriefOut
from intentguard.customers.schemas import CustomerBriefOut
from intentguard.decisions.schemas import WaitingWindowOut


class SummaryOut(Schema):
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
    # Customer-campaign pairs by status (ADR-0021).
    not_contacted: int
    contacted: int
    awaiting_decision: int


class CustomerStatusOut(Schema):
    """One customer-campaign pair's current state (`customer_campaign_status`)."""

    id: uuid.UUID
    customer: CustomerBriefOut  # the effective customer
    campaign: CampaignBriefOut
    status: str
    resolution: str | None
    attempts_total: int
    attempts_successful: int
    attempts_failed: int
    first_contacted_at: datetime | None
    last_contacted_at: datetime | None
    last_attempt_at: datetime | None
    last_outcome: str | None
    communications_total: int
    last_communication_at: datetime | None
    last_communication_status: str | None
    decision_id: uuid.UUID | None
    decision_version: int | None
    decision_status: str | None
    decision_source: str | None
    engine_resolution: str | None
    to_stop: bool | None
    aggregate_score: float | None
    decided_at: datetime | None
    # Slice 4.8: the pair's windows that wait for more channels, soonest cutoff first,
    # each decided anyway with what it has at its `cutoff_at`. One that ranks above the
    # current decision (a later window; the decision columns still show the older one)
    # makes the status `awaiting_decision`, unless the current decision is in review.
    waiting: list[WaitingWindowOut]
    created_at: datetime
    updated_at: datetime


class CustomerStatusPage(Schema):
    items: list[CustomerStatusOut]
    next_cursor: str | None


class CustomerStatusSummaryOut(Schema):
    total: int
    needs_review: int
    interested: int
    not_interested: int
    awaiting_decision: int
    contacted: int
    not_contacted: int


class ActivityDayOut(Schema):
    day: date
    communications: int
    average_score: float | None


class ScoreBucketOut(Schema):
    low: float
    high: float
    count: int


class ResultOut(Schema):
    id: uuid.UUID
    # The effective customer (the survivor, for a merged pair), unlike `DecisionOut.customer`,
    # which is the customer the version was decided for.
    customer: CustomerBriefOut
    campaign_id: uuid.UUID
    campaign: CampaignBriefOut
    window_id: str
    version: int
    status: str
    engine_resolution: str | None
    to_stop: bool | None
    aggregate_score: float
    policy_version: int
    reason: str
    source: str
    author_display: str
    supersedes_id: uuid.UUID | None
    # The bounds of the pair's newest window (ADR-0035); null in window `default`.
    window_start: datetime | None
    window_end: datetime | None
    communication_id: uuid.UUID | None
    created_at: datetime


class ResultPage(Schema):
    items: list[ResultOut]
    next_cursor: str | None

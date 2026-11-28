"""Request and response shapes for the review queue and the review history."""

from __future__ import annotations

import uuid
from datetime import datetime

from ninja import Schema
from pydantic import Field

from intentguard.catalog.schemas import CampaignBriefOut
from intentguard.customers.schemas import ConflictOut, CustomerBriefOut
from intentguard.decisions.schemas import DecisionOut
from intentguard.domain.reviews import NOTE_MAX_CHARS


class CurrentDecisionOut(Schema):
    """A row of `decisions_current`: the pair's current version, keyed by the effective
    customer; `decided_customer_id` is the customer the version was decided for."""

    id: uuid.UUID
    customer: CustomerBriefOut
    decided_customer_id: uuid.UUID
    campaign_id: uuid.UUID
    window_id: str
    version: int
    status: str
    engine_resolution: str | None
    to_stop: bool | None
    aggregate_score: float
    policy_id: uuid.UUID
    policy_version: int
    reason: str
    source: str
    author_display: str
    supersedes_id: uuid.UUID | None
    # The bounds of the pair's newest window (ADR-0035); null in window `default`.
    window_start: datetime | None
    window_end: datetime | None
    created_at: datetime


class AssessmentBriefOut(Schema):
    id: uuid.UUID
    label: str
    score: float
    guard: str


class AssignmentOut(Schema):
    id: uuid.UUID
    subject_kind: str
    customer_id: uuid.UUID | None
    campaign_id: uuid.UUID | None
    window_id: str
    conflict_id: uuid.UUID | None
    assignee_id: uuid.UUID
    assignee_display: str
    assigned_by_id: uuid.UUID | None
    created_at: datetime


class QueueItemOut(Schema):
    decision: CurrentDecisionOut
    campaign: CampaignBriefOut
    communication_id: uuid.UUID | None
    assessment: AssessmentBriefOut | None
    entered_at: datetime
    due_at: datetime | None
    overdue: bool
    assignment: AssignmentOut | None
    # Why the band could not read the score, when that sent the decision here
    # (ADR-0031): `calibration_missing` (the version that scored is not the policy's
    # model) or `calibration_missing_for_style` (the policy's model, but not calibrated
    # for the prompt style the request named); `verdict_contested` (ADR-0035: a person
    # decided the window and evidence since fuses to another outcome); `no_valid_input`
    # (slice 4.8: a window decided at its cutoff with no assessment at all, "no valid
    # channel assessment": no inputs, no communication, no assessment); "" for every
    # other review.
    review_reason: str


class QueuePage(Schema):
    items: list[QueueItemOut]
    next_cursor: str | None


class QueueSummaryOut(Schema):
    open: int
    unassigned: int
    mine: int
    overdue: int
    conflicts_open: int
    conflicts_unassigned: int
    conflicts_mine: int
    conflicts_overdue: int


class ConflictQueueItemOut(Schema):
    conflict: ConflictOut
    entered_at: datetime
    due_at: datetime | None
    overdue: bool
    assignment: AssignmentOut | None


class ConflictQueuePage(Schema):
    items: list[ConflictQueueItemOut]
    next_cursor: str | None


class AssignIn(Schema):
    subject_kind: str = Field(default="decision", pattern=r"^(decision|conflict)$")
    decision_id: uuid.UUID | None = None
    conflict_id: uuid.UUID | None = None
    # Null means the caller.
    assignee_membership_id: uuid.UUID | None = None


class ReviewIn(Schema):
    kind: str = Field(pattern=r"^(decide|override|conflict)$")
    decision_id: uuid.UUID | None = None
    conflict_id: uuid.UUID | None = None
    verdict: str = Field(
        pattern=r"^(interested|not_interested|same_customer|different_customers|not_actionable)$"
    )
    label: str | None = Field(default=None, max_length=16)
    # A conflict verdict of `same_customer` names the candidate that survives.
    survivor_mid: str | None = Field(default=None, max_length=32)
    note: str = Field(default="", max_length=NOTE_MAX_CHARS)


class ReviewOut(Schema):
    id: uuid.UUID
    kind: str
    decision_id: uuid.UUID | None
    resulting_decision: DecisionOut | None
    conflict_id: uuid.UUID | None
    survivor_mid: str | None
    labeled_example_id: uuid.UUID | None
    reviewer_display: str
    reviewer_role: str
    verdict: str
    label: str
    note: str
    created_at: datetime


class ReviewPage(Schema):
    items: list[ReviewOut]
    next_cursor: str | None

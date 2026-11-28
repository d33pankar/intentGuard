"""Request and response shapes for contact attempts (ADR-0020)."""

from __future__ import annotations

import uuid
from datetime import datetime

from ninja import Schema
from pydantic import Field

from intentguard.catalog.schemas import CampaignBriefOut
from intentguard.customers.schemas import CustomerBriefOut
from intentguard.domain.contacts import MAX_DURATION_SECONDS, MAX_EVENT_ID_CHARS

MAX_RECORDS = 1_000


class ContactCustomerIn(Schema):
    """Who was contacted: a MID, or a phone and/or an email (a new customer takes
    the name)."""

    mid: str | None = Field(default=None, max_length=32)
    phone: str | None = Field(default=None, max_length=64)
    email: str | None = Field(default=None, max_length=320)
    full_name: str = Field(default="", max_length=240)


class ContactAttemptIn(Schema):
    event_id: str = Field(
        min_length=1,
        max_length=MAX_EVENT_ID_CHARS,
        description="The source's own id for the event; a repeat of it changes nothing",
    )
    occurred_at: str = Field(
        max_length=40,
        description="RFC 3339 with a UTC offset, as text (a number is not an instant)",
    )
    channel: str = Field(max_length=16, description="call, email, sms, chat or visit")
    outcome: str = Field(
        max_length=16,
        description="connected (reached), no_answer, busy, declined, voicemail, unreachable "
        "or wrong_number",
    )
    customer: ContactCustomerIn = Field(default_factory=ContactCustomerIn)
    product_code: str | None = Field(default=None, max_length=64)
    campaign_id: uuid.UUID | None = None
    duration_seconds: int | None = Field(
        default=None, description=f"0 to {MAX_DURATION_SECONDS}; out of range rejects the record"
    )
    agent_ref: str = Field(default="", max_length=64)


class ContactAttemptsIn(Schema):
    attempts: list[ContactAttemptIn] = Field(min_length=1, max_length=MAX_RECORDS)


class RowProblemOut(Schema):
    field: str
    message: str


class RowResultOut(Schema):
    row: int = Field(description="The file line, or the record's 1-based position")
    event_id: str
    status: str = Field(
        description="created, duplicate, event_conflict, identity_conflict or rejected"
    )
    attempt_id: uuid.UUID | None
    customer_mid: str | None
    conflict_id: uuid.UUID | None
    problems: list[RowProblemOut]


class ContactImportOut(Schema):
    import_id: uuid.UUID
    total: int
    created: int
    duplicates: int
    event_conflicts: int
    identity_conflicts: int
    rejected: int
    results: list[RowResultOut]
    results_truncated: bool


class ContactAttemptOut(Schema):
    id: uuid.UUID
    event_id: str
    customer: CustomerBriefOut
    campaign: CampaignBriefOut
    channel: str
    outcome: str
    successful: bool
    occurred_at: datetime
    duration_seconds: int | None
    agent_ref: str
    source: str
    import_id: uuid.UUID
    created_at: datetime


class ContactAttemptPage(Schema):
    items: list[ContactAttemptOut]
    next_cursor: str | None


class CampaignContactMetricsOut(Schema):
    campaign: CampaignBriefOut
    attempts_total: int
    attempts_successful: int
    attempts_failed: int
    first_contacted_at: datetime | None
    last_contacted_at: datetime | None
    last_attempt_at: datetime | None
    last_outcome: str | None


class ContactSummaryOut(Schema):
    customer_mid: str
    campaigns: list[CampaignContactMetricsOut]

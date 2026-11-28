from __future__ import annotations

import uuid
from datetime import datetime

from ninja import Schema
from pydantic import Field

from intentguard.domain.merge import MERGE_NOTE_MAX_CHARS


class IdentifierOut(Schema):
    kind: str
    value: str
    normalized: str
    position: int


class CustomerOut(Schema):
    id: uuid.UUID
    mid: str
    full_name: str
    address: str
    attributes: dict[str, object]
    identifiers: list[IdentifierOut]
    # The survivor's MID when this customer was merged into another (ADR-0017), else null.
    merged_into_mid: str | None
    # The MIDs merged into this customer (ADR-0022); its history covers theirs.
    merged_mids: list[str]
    created_at: datetime


class CustomerBriefOut(Schema):
    id: uuid.UUID
    mid: str
    full_name: str
    # The survivor's MID when this customer was merged (ADR-0017), else null.
    merged_into_mid: str | None


class CustomerPage(Schema):
    items: list[CustomerOut]
    next_cursor: str | None


class CustomerResolveIn(Schema):
    phone: str | None = Field(
        default=None,
        max_length=64,
        description="Any layout; read against the org's default region unless it starts with +",
    )
    email: str | None = Field(default=None, max_length=320)
    full_name: str = Field(default="", max_length=240)
    address: str = Field(default="", max_length=2000)


class CustomerResolvedOut(Schema):
    status: str = Field(description="matched | new")
    customer: CustomerOut


class CustomerUpdateIn(Schema):
    full_name: str | None = Field(default=None, max_length=240)
    address: str | None = Field(default=None, max_length=2000)


class IdentifierIn(Schema):
    kind: str
    value: str = Field(min_length=1, max_length=320)


class ConflictCandidateOut(Schema):
    """A customer an identity conflict points at, as the reviewer sees it."""

    id: uuid.UUID
    mid: str
    full_name: str
    identifiers: list[IdentifierOut]
    merged_into_mid: str | None


class ConflictOut(Schema):
    id: uuid.UUID
    submitted: dict[str, object]
    candidate_mids: list[str]
    candidates: list[ConflictCandidateOut]
    status: str
    # How it was resolved (ADR-0022): same_customer (with survivor_mid), different_customers
    # or not_actionable; '' while open.
    verdict: str
    survivor_mid: str | None
    resolution: str
    # Where the first sighting came from: communication, contact_attempt or customer_form.
    source: str
    resolved_at: datetime | None
    created_at: datetime


class MergeIn(Schema):
    merged_mid: str = Field(max_length=32, description="The customer merged into {mid}")
    conflict_id: uuid.UUID = Field(description="The conflict resolved as the same customer")
    note: str = Field(default="", max_length=MERGE_NOTE_MAX_CHARS)

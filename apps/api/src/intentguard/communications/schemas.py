"""Request and response shapes of communications in: one submission as JSON, and
batches of them (ADR-0025)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from ninja import Schema
from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError

from intentguard.communications.models import (
    BACKFILL_LIMIT_MAX,
    BatchFormat,
    BatchSource,
    BatchStatus,
    IngestedFileStatus,
    RecordOutcome,
)
from intentguard.domain.feedback import (
    MAX_ANSWER_CHARS,
    MAX_ANSWERS,
    MAX_COMMENT_CHARS,
    MAX_QUESTION_CHARS,
    MAX_RATING_SCALE,
)
from intentguard.domain.text import MAX_TRANSCRIPT_CHARS, contains_nul, contains_surrogate
from intentguard.orgs.schemas import UserOut

MAX_RECORDS_PER_REQUEST = 1_000

# ---- one communication --------------------------------------------------------------


class NulFreeSchema(Schema):
    """Postgres keeps no NUL in text, varchar or jsonb: a field holding one, at any
    depth, is a 422 naming it, not a 500 at the insert. A field validator sees each raw
    value (Ninja hands a model validator its own wrapper of the input)."""

    @field_validator("*", mode="before")
    @classmethod
    def _refuse_nul(cls, value: Any) -> Any:
        if contains_nul(value):
            raise PydanticCustomError("nul_character", "contains a NUL character")
        if contains_surrogate(value):
            raise PydanticCustomError("surrogate_character", "contains an unpaired surrogate")
        return value


class CustomerRefIn(NulFreeSchema):
    mid: str | None = Field(default=None, max_length=32)
    phone: str | None = Field(default=None, max_length=64)
    email: str | None = Field(default=None, max_length=320)
    full_name: str = Field(default="", max_length=240)
    address: str = Field(default="", max_length=2000)


class CommunicationIn(NulFreeSchema):
    text: str = Field(min_length=1, max_length=MAX_TRANSCRIPT_CHARS)
    channel: str = "call"
    product_id: uuid.UUID | None = None
    product_code: str | None = Field(default=None, max_length=64)
    campaign_id: uuid.UUID | None = None
    event_time: datetime | None = None
    date_of_call: str | None = Field(default=None, max_length=40)
    customer: CustomerRefIn = Field(default_factory=CustomerRefIn)
    interaction_ref: str = Field(default="", max_length=200)
    idempotency_key: str | None = Field(default=None, max_length=128)
    model: str | None = Field(
        default=None,
        max_length=64,
        description=(
            "An active model's name (a built-in or the organization's own); none: the model "
            "the campaign's current policy version names, else the default (ADR-0030). A "
            "candidate is refused (422)."
        ),
    )
    prompt_style: str | None = Field(default=None, max_length=32)
    metadata: dict[str, object] = Field(default_factory=dict)


class FormAnswerIn(NulFreeSchema):
    question: str = Field(default="", max_length=MAX_QUESTION_CHARS)
    answer: str = Field(default="", max_length=MAX_ANSWER_CHARS)


class FormIn(NulFreeSchema):
    """A feedback form's submission (ADR-0034). Only the customer's words are scored:
    each answer and the comment; the rating is kept as a number, and a form with a rating
    and no words is refused (422)."""

    rating: int | None = Field(default=None, ge=0, le=MAX_RATING_SCALE)
    max_rating: int | None = Field(
        default=None, ge=1, le=MAX_RATING_SCALE, description="The rating's scale, as 5 or 10"
    )
    answers: list[FormAnswerIn] = Field(default_factory=list, max_length=MAX_ANSWERS)
    comment: str = Field(default="", max_length=MAX_COMMENT_CHARS)


class CommunicationCreateIn(CommunicationIn):
    """One communication as JSON: `text`, or a feedback `form` in its place (channel
    `form`, which it implies)."""

    text: str | None = Field(  # type: ignore[assignment]
        default=None,
        min_length=1,
        max_length=MAX_TRANSCRIPT_CHARS,
        description=(
            "The transcript, or the email's text (only the sender's reply is kept); "
            "omitted when `form` is sent."
        ),
    )
    form: FormIn | None = Field(
        default=None, description="A feedback form, in place of `text` (channel `form`)."
    )


# ---- batches in -------------------------------------------------------------------------

_DEFAULT_FIELDS = ("channel", "product_code", "product_id", "campaign_id", "model", "prompt_style")


class BatchDefaultsIn(NulFreeSchema):
    """What records that leave these out take; the product and campaign only for
    records that name none of the three."""

    channel: str | None = Field(default=None, max_length=16)
    product_code: str | None = Field(default=None, max_length=64)
    product_id: uuid.UUID | None = None
    campaign_id: uuid.UUID | None = None
    model: str | None = Field(default=None, max_length=64)
    prompt_style: str | None = Field(default=None, max_length=32)

    @field_validator(*_DEFAULT_FIELDS, mode="before")
    @classmethod
    def _blank_is_absent(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value


class BatchCreateIn(Schema):
    name: str = Field(default="", max_length=200)

    @field_validator("name", mode="before")
    @classmethod
    def _name_without_nul(cls, value: Any) -> Any:
        # The records and the defaults check themselves, with the record named.
        if contains_nul(value):
            raise PydanticCustomError("nul_character", "contains a NUL character")
        if contains_surrogate(value):
            raise PydanticCustomError("surrogate_character", "contains an unpaired surrogate")
        return value

    defaults: BatchDefaultsIn = Field(default_factory=BatchDefaultsIn)
    records: list[CommunicationIn] = Field(default_factory=list, max_length=MAX_RECORDS_PER_REQUEST)
    finalize: bool = False


class BatchRecordsIn(Schema):
    records: list[CommunicationIn] = Field(min_length=1, max_length=MAX_RECORDS_PER_REQUEST)


class BatchUploadFormIn(BatchDefaultsIn):
    """The multipart fields beside the file: every value arrives as a string."""

    name: str = Field(default="", max_length=200)


# ---- batches out ---------------------------------------------------------------------------


class RecordCountsOut(Schema):
    pending: int
    created: int
    duplicate: int
    rejected: int
    identity_conflict: int
    failed: int
    cancelled: int


class ScoringCountsOut(Schema):
    pending: int
    scored: int
    failed: int
    skipped: int


class BatchProgressOut(Schema):
    """Records by outcome, the communications the batch created by scoring status, and
    how many records are settled out of the total."""

    records: RecordCountsOut
    scoring: ScoringCountsOut
    settled: int
    total: int


class BatchOut(Schema):
    id: uuid.UUID
    name: str
    source: BatchSource
    format: BatchFormat
    status: BatchStatus
    source_name: str
    record_count: int
    defaults: dict[str, str]
    actor_display: str
    error: str
    created_at: datetime
    finalized_at: datetime | None
    completed_at: datetime | None
    cancelled_at: datetime | None
    progress: BatchProgressOut


class BatchPage(Schema):
    items: list[BatchOut]
    next_cursor: str | None


class BatchRetryOut(Schema):
    """What a retry queued again (both 0: nothing could be), and the batch afterwards."""

    records: int  # failed and conflicting records back to pending
    scoring: int  # failed communications queued for scoring again
    batch: BatchOut


class RecordProblemOut(Schema):
    field: str
    message: str


class BatchRecordOut(Schema):
    id: uuid.UUID
    position: int
    line: int | None
    member: str
    outcome: RecordOutcome
    communication_id: uuid.UUID | None
    conflict_id: uuid.UUID | None
    error_code: str
    errors: list[RecordProblemOut]
    error: str
    attempts: int
    finished_at: datetime | None


class BatchRecordPage(Schema):
    items: list[BatchRecordOut]
    next_cursor: str | None


# ---- the inbox (ADR-0027) -------------------------------------------------------------------


class InboxScanOut(Schema):
    # False when a scan already waited: it reads the same files.
    queued: bool


class IngestedFileOut(Schema):
    """A version of a file discovery saw in the inbox, and what became of it."""

    id: uuid.UUID
    name: str  # under the inbox; masked when the organization masks, "" after retention
    size: int
    modified_at: datetime
    status: IngestedFileStatus
    reason: str  # why it failed or was skipped
    batch_id: uuid.UUID | None
    created_at: datetime  # when this version was first seen


class IngestedFilePage(Schema):
    items: list[IngestedFileOut]
    next_cursor: str | None


# ---- backfills (ADR-0036, slice 4.11) ------------------------------------------------------


class BackfillRangeIn(Schema):
    """What to score: a campaign's communications with an event time in [`range_from`,
    `range_to`), at most `limit` of them (oldest first), that the model version did not
    decide itself and has no shadow row for. `mode` `jobs` is one job per communication;
    `provider_batch` submits one batch through the provider (Anthropic or Google). Blank
    `prompt_style` is the model's own default."""

    campaign_id: uuid.UUID
    range_from: datetime
    range_to: datetime
    limit: int = Field(ge=1, le=BACKFILL_LIMIT_MAX)
    mode: Literal["jobs", "provider_batch"] = "jobs"
    prompt_style: str = Field(default="", max_length=32)


class BackfillCreateIn(BackfillRangeIn):
    count_token: str = Field(
        pattern=r"^[0-9a-f]{64}$",
        description="The `count_token` of the estimate just seen (64 hexadecimal characters).",
    )


class BackfillEstimateOut(Schema):
    """What starting the backfill would do; nothing was written."""

    count: int = Field(description="The communications that would be scored.")
    requests: int = Field(description="The provider calls that may be made (0 for a local model).")
    characters: int = Field(
        description="The characters that would be sent, after masking and the cut (0 if local)."
    )
    characters_sampled: bool = Field(
        description="`characters` was measured on a sample of the communications and scaled."
    )
    request_bytes: int = Field(description="A provider batch's size in bytes, estimated.")
    cap_remaining: int | None = Field(
        description="The credential's requests left today (UTC); null for a local model."
    )
    consent_granted: bool | None = Field(
        description="An owner's consent for the credential's host stands; null for a local model."
    )
    batch_supported: bool = Field(description="`provider_batch` is available for this model.")
    fits_one_batch: bool = Field(
        description="In `provider_batch` mode, the range fits one batch of the provider (else "
        "422 `backfill_too_large_for_batch` on start); always true in `jobs` mode."
    )
    count_token: str = Field(description="Send it back to start: a hash of the count and range.")


class BackfillOut(Schema):
    """A backfill and its progress: `done` and `failed` count what settled, of `total`."""

    id: uuid.UUID
    model_version_id: uuid.UUID
    campaign_id: uuid.UUID
    prompt_style: str
    range_from: datetime
    range_to: datetime
    limit: int
    mode: str
    status: str
    submitted: bool = Field(description="A provider batch was submitted (provider_batch mode).")
    submitted_at: datetime | None
    last_polled_at: datetime | None
    total: int
    done: int
    failed: int
    error_code: str = Field(description="A fixed code for the first failure; empty if none.")
    created_by: UserOut | None
    created_at: datetime
    completed_at: datetime | None


class BackfillPage(Schema):
    items: list[BackfillOut]
    next_cursor: str | None

"""Request and response shapes for the scoring endpoints: communications in,
assessments and decisions out."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from ninja import Schema
from pydantic import Field, field_validator

from intentguard.catalog.schemas import CampaignBriefOut
from intentguard.communications.schemas import NulFreeSchema
from intentguard.core.envelope import FieldErrorOut, MetaOut
from intentguard.customers.schemas import CustomerBriefOut
from intentguard.domain.signals import Evidence
from intentguard.modelregistry.schemas import ModelVersionBriefOut

# ---- extraction preview ------------------------------------------------------


class FieldOut(Schema):
    value: str | None
    found: bool


class EmailPreviewOut(Schema):
    """What a `.eml` brings (ADR-0034): the sender's address (null when it holds no valid
    one), its `Date` (null when absent), how long the reply is once quotes, the quoted
    thread and the signature are gone, whether its subject is scored with it (not a
    reply's or a forward's), its attachments (counted, never read), and whether it has a
    Message-ID (a resent copy is then a replay)."""

    sender: str | None
    sent_at: datetime | None
    reply_chars: int
    subject_scored: bool
    attachments: int
    # The body's lines (not blank) the reply leaves out: the quoted thread, attributions,
    # a signature.
    quoted_lines: int
    has_message_id: bool


class ExtractOut(Schema):
    fields: dict[str, FieldOut]
    missing: list[str]
    scope: str
    customer_turns: int
    body_chars: int
    # Set for a `.eml` (ADR-0034); null for a transcript.
    email: EmailPreviewOut | None


# ---- ingestion ------------------------------------------------------------------


_OPTIONAL_FORM_FIELDS = (
    "product_id",
    "product_code",
    "campaign_id",
    "event_time",
    "date_of_call",
    "mid",
    "phone",
    "email",
    "idempotency_key",
    "model",
    "prompt_style",
)


class CommunicationFormIn(NulFreeSchema):
    """The multipart variant: every field arrives as a string, blanks mean absent."""

    channel: str = "call"
    product_id: uuid.UUID | None = None
    product_code: str | None = Field(default=None, max_length=64)
    campaign_id: uuid.UUID | None = None
    event_time: datetime | None = None
    date_of_call: str | None = Field(default=None, max_length=40)
    mid: str | None = Field(default=None, max_length=32)
    phone: str | None = Field(default=None, max_length=64)
    email: str | None = Field(default=None, max_length=320)
    full_name: str = Field(default="", max_length=240)
    address: str = Field(default="", max_length=2000)
    interaction_ref: str = Field(default="", max_length=200)
    idempotency_key: str | None = Field(default=None, max_length=128)
    model: str | None = Field(default=None, max_length=64)
    prompt_style: str | None = Field(default=None, max_length=32)

    @field_validator(*_OPTIONAL_FORM_FIELDS, mode="before")
    @classmethod
    def _blank_is_absent(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value


# ---- responses ------------------------------------------------------------------


class CommunicationOut(Schema):
    id: uuid.UUID
    customer: CustomerBriefOut
    campaign: CampaignBriefOut
    channel: str
    interaction_ref: str
    event_time: datetime
    # True when the source gave only a date: event_time is midnight UTC of that day.
    event_date_only: bool
    source: str
    status: str
    error: str
    text_chars: int
    has_text: bool
    has_raw: bool
    requested_model: str
    requested_prompt_style: str
    scored_at: datetime | None
    # Retention and masking (ADR-0024): when the text was removed, and whether it was
    # stored with phones and emails masked.
    text_purged_at: datetime | None
    masked: bool
    # The batch whose record created it (ADR-0025); null for a single upload.
    batch_id: uuid.UUID | None
    # Channels' numbers (ADR-0034): a form's rating and its scale, null for any other
    # channel or when the form gave none; an email's attachments (counted, never read)
    # and the lines its reply left out, null for any other channel or an email sent as
    # text.
    form_rating: int | None
    form_max_rating: int | None
    email_attachments: int | None
    email_quoted_lines: int | None
    created_at: datetime


class CommunicationFullOut(CommunicationOut):
    text: str | None


class AssessmentOut(Schema):
    id: uuid.UUID
    communication_id: uuid.UUID
    model_version: ModelVersionBriefOut
    prompt_style: str
    scored_scope: str
    label: str
    score: float
    calibrated_score: float | None
    guard: str
    insufficient_signal: bool
    opt_out_detected: bool
    evidence: Evidence
    policy_id: uuid.UUID
    latency_ms: int
    created_at: datetime


class ShadowAssessmentOut(Schema):
    """Another model version's output for the communication, beside the assessment that
    decided (`primary_id`); no decision reads it (ADR-0032). `score_used` is the score
    its label was read from: `calibrated_score` when `score_kind` is `calibrated`."""

    id: uuid.UUID
    communication_id: uuid.UUID
    primary_id: uuid.UUID
    model_version: ModelVersionBriefOut
    policy_id: uuid.UUID
    prompt_style: str
    scored_scope: str
    label: str
    score: float
    calibrated_score: float | None
    score_kind: str
    score_used: float
    # A calibrated policy met a version with no calibration for the style: the label is
    # the raw score's, and a decision would have gone to review.
    calibration_missing: bool
    guard: str
    insufficient_signal: bool
    opt_out_detected: bool
    evidence: Evidence
    latency_ms: int
    created_at: datetime


class DecisionInputOut(Schema):
    assessment_id: uuid.UUID
    # The assessment's communication: the review page shows each input's text and
    # evidence (`communications_get`).
    communication_id: uuid.UUID
    channel: str
    score_used: float
    # Which score it used (ADR-0031): the assessment's `score` (`raw`) or its
    # `calibrated_score` (`calibrated`).
    score_kind: str
    # Why it sent its decision to review when the band could not read it, a code:
    # `calibration_missing` (a calibrated policy, a scoring version with no calibration
    # for its prompt style; the raw score kept), `calibration_missing_for_style`,
    # `verdict_contested` (ADR-0035: a person decided the window, and this input, which
    # the verdict had not read, fuses to another outcome), else blank.
    review_reason: str
    weight_used: float
    # What it was to a fused score (ADR-0035): `present` (it counts, by `weight_used`;
    # the weights of a version's present inputs sum to 1), `no_signal` (a bare reply),
    # `unweighted` (its channel weighs 0) or `opt_out` (an earlier opt-out of the window,
    # kept because it decides) or `model_inactive` (its model version is no longer
    # active). A per-communication version's one input is `present` (a recompute's may be
    # `no_signal` or `model_inactive`).
    availability: str


class DecisionOut(Schema):
    id: uuid.UUID
    customer: CustomerBriefOut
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
    # Provenance (ADR-0018): `engine`, `review` or `override`; "Engine" or the author's
    # email; the version a human verdict replaced.
    source: str
    author_display: str
    # The version it replaced: a human verdict's, and from 4.7 every engine version's
    # too (the window's current version when it was written).
    supersedes_id: uuid.UUID | None
    inputs: list[DecisionInputOut]
    # Windows (ADR-0035): a windowed version's bounds (a month: start inclusive, end
    # exclusive; a rolling window: both inclusive, the end the pair's newest event),
    # null in window `default`; the policy's expected channels it had no input from;
    # how it fused (`average` or `weighted`), null in window `default`.
    window_start: datetime | None
    window_end: datetime | None
    missing_channels: list[str]
    fusion: str | None
    # Why the version is in review when no input can say, a code (slice 4.8):
    # `no_valid_input`, a window decided at its cutoff with no assessment at all (every
    # communication failed or was skipped: no inputs, the score 0.5); else blank.
    review_reason: str
    created_at: datetime


class WaitingWindowOut(Schema):
    """A windowed campaign's window with no version yet, waiting for more channels than
    it has heard (slice 4.8): its bounds as last evaluated (a month: start inclusive,
    end exclusive; a rolling window: both inclusive) and when it is decided anyway with
    what it has (`cutoff_at`, the policy's `cutoff_hours` after its first communication
    was received). The `close_windows` sweep runs every five minutes, so a window is
    decided within minutes after its cutoff."""

    window_id: str
    window_start: datetime
    window_end: datetime
    cutoff_at: datetime


class CommunicationDetailOut(Schema):
    communication: CommunicationFullOut
    assessment: AssessmentOut | None
    decision: DecisionOut | None
    # The window the communication belongs to while it waits; null once it is decided,
    # and in a per-communication campaign.
    waiting: WaitingWindowOut | None


class CommunicationPage(Schema):
    items: list[CommunicationOut]
    next_cursor: str | None


class DecisionPage(Schema):
    items: list[DecisionOut]
    next_cursor: str | None


# ---- a recompute's refusals (slice 4.8) ------------------------------------------------

RecomputeRefusal = Literal[
    "no_change",
    "decision_superseded",
    "human_verdict_current",
    "window_waiting",
    "legacy_decision",
    "model_inactive",
]


class RecomputeProblemOut(Schema):
    """Why a recompute was refused (409): `no_change` (the result is what the version
    says), `decision_superseded` (it is not its window's current version),
    `human_verdict_current` (a person's verdict holds the window), `window_waiting` (the
    window waits for more channels: it is decided at its cutoff, or when the next channel
    arrives), `legacy_decision` (a `default` version of a windowed campaign, made before it
    decided by windows) or `model_inactive` (the policy's model is no longer active)."""

    code: RecomputeRefusal
    title: str
    detail: str | None = None
    fields: list[FieldErrorOut] = Field(default_factory=list)
    instance: str | None = None


class RecomputeRefusedOut(Schema):
    """The envelope of a refused recompute."""

    success: bool = False
    data: None = None
    error: RecomputeProblemOut
    meta: MetaOut

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from ninja import Schema
from pydantic import AfterValidator, AliasChoices, Field

from intentguard.domain.fusion import WEIGHT_MIN
from intentguard.modelregistry.schemas import ModelVersionBriefOut
from intentguard.orgs.schemas import UserOut


class ProductOut(Schema):
    id: uuid.UUID
    code: str
    name: str
    description: str
    metadata: dict[str, object]
    is_archived: bool
    created_at: datetime


class ProductIn(Schema):
    code: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9](?:[a-z0-9_-]*[a-z0-9])?$")
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    metadata: dict[str, object] = Field(default_factory=dict)


class ProductUpdateIn(Schema):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    is_archived: bool | None = None


class CampaignBriefOut(Schema):
    id: uuid.UUID
    name: str
    product_id: uuid.UUID
    # Every product has a "Default" campaign; the product's name tells them apart.
    # The Campaign.product_name property, which the selectors load.
    product_name: str


class CampaignOut(Schema):
    id: uuid.UUID
    product_id: uuid.UUID
    # The Campaign.product_name property, not a resolve_* method, so this schema
    # validates identically from an ORM row and from a schema instance.
    product_name: str
    name: str
    status: str
    window_policy: str
    is_default: bool
    created_at: datetime
    # The model its current policy version names; null: the default model (ADR-0030).
    model_version: ModelVersionBriefOut | None


class CampaignIn(Schema):
    product_id: uuid.UUID
    name: str = Field(min_length=1, max_length=200)
    window_policy: str = "per_communication"


class CampaignUpdateIn(Schema):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    status: str | None = None


class LearnedFusionOut(Schema):
    """A learned fusion's numbers (slice 4.9), as a policy version stores them under
    `config.learned`: the fused score is the sigmoid of `intercept` plus, per channel,
    `score[c]` times its score (0.5 when absent) and `presence[c]` times its presence (1
    or 0). A channel not in `channels` takes no part. `schema_version` is the stored
    block's `schema`: a block posted in `config.learned` names it `schema`."""

    # Read from `schema_version` on a schema, from the block's `schema` on a row (in that
    # order: a schema's own `schema` is pydantic's deprecated method).
    schema_version: int = Field(validation_alias=AliasChoices("schema_version", "schema"))
    channels: list[str]
    intercept: float
    score: dict[str, float]
    presence: dict[str, float]
    fitted_by: str  # the fusion run that fitted them, or blank when stated by hand


class PolicyOut(Schema):
    id: uuid.UUID
    campaign_id: uuid.UUID
    version: int
    threshold: float
    review_low: float
    review_high: float
    cost_false_stop: float
    cost_false_continue: float
    fusion: str
    config: dict[str, object]
    note: str
    created_by: UserOut | None
    created_at: datetime
    # The model that scores the campaign's communications ingested under this version;
    # null: the default model (ADR-0030).
    model_version: ModelVersionBriefOut | None
    # The score its band and threshold read: `raw` or `calibrated` (ADR-0031).
    score_kind: str
    # What a review costs beside a false stop and a false continue (ADR-0033).
    cost_review: float
    # The `threshold` run its numbers came from; null: stated by hand (ADR-0033).
    source_run_id: uuid.UUID | None
    # How a windowed campaign fuses a window's channels (ADR-0035); a per-communication
    # campaign never reads them. Each channel's weight under `weighted` (a channel not
    # named weighs 1: `{}` is equal weights); the channels a decision reports missing;
    # `latest` (a channel's newest communication) or `mean`; whether an INTERESTED and
    # a DISENGAGED channel send the window to review.
    channel_weights: dict[str, float]
    expected_channels: list[str]
    within_channel: str
    review_on_conflict: bool
    # Readiness (slice 4.8), read only by a windowed campaign: a window with no version
    # waits until `min_channels` channels count (an input with a usable score and a weight
    # above 0: never a bare reply; an opt-out never waits), and is decided with what it
    # has `cutoff_hours` after its first communication was received.
    min_channels: int
    cutoff_hours: int
    # `learned`'s numbers when `config.learned` holds a valid block (slice 4.9); a version
    # stored with `learned` before 4.9 has none and fuses as `average`.
    learned: LearnedFusionOut | None


def _zero_or_at_least_the_floor(weight: float) -> float:
    if 0 < weight < WEIGHT_MIN:
        msg = f"a weight is 0 or at least {WEIGHT_MIN:g}"
        raise ValueError(msg)
    return weight


# A channel's weight: 0 or a number from 1e-6 to 1e6 (`domain.fusion.WEIGHT_MIN`,
# `WEIGHT_MAX`); the service refuses every channel at 0.
ChannelWeight = Annotated[
    float,
    Field(ge=0.0, le=1e6, allow_inf_nan=False),
    AfterValidator(_zero_or_at_least_the_floor),
]


class PolicyIn(Schema):
    """Finite numbers only: an infinite cost could be stored, but not in the version's
    audit event, which is JSON."""

    threshold: float = Field(default=0.5, ge=0.0, le=1.0, allow_inf_nan=False)
    review_low: float = Field(default=0.4, ge=0.0, le=1.0, allow_inf_nan=False)
    review_high: float = Field(default=0.6, ge=0.0, le=1.0, allow_inf_nan=False)
    cost_false_stop: float = Field(default=1.0, ge=0.0, allow_inf_nan=False)
    cost_false_continue: float = Field(default=1.0, ge=0.0, allow_inf_nan=False)
    fusion: str = "average"
    config: dict[str, object] = Field(default_factory=dict)
    note: str = Field(default="", max_length=500)
    # An active model the organization may use (a built-in or its own); null: the
    # default model. A candidate, a disabled model or another organization's is 422.
    model_version_id: uuid.UUID | None = None
    # `calibrated` needs `model_version_id` and that model's calibration for its prompt
    # style (422 `score_kind` otherwise).
    score_kind: Literal["raw", "calibrated"] = "raw"
    cost_review: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    # A `threshold` run the organization may read that holds this version's threshold,
    # band, costs, score kind and model, or a `fusion` run that holds its model, score
    # kind and `weighted`'s weights or `learned`'s numbers (422 `policy_run_mismatch`
    # otherwise).
    source_run_id: uuid.UUID | None = None
    # Fusion (ADR-0035): channels are `call`, `email`, `chat` and `form`; weights are 0
    # or 1e-6 to 1e6, and not all 0 (422 `channel_weights`); each expected channel once (422
    # `expected_channels`). `fusion` is `average`, `weighted` or `learned`; `learned` needs
    # its numbers in `config.learned` (`{"schema": 1, "channels": [...], "intercept": x,
    # "score": {c: x}, "presence": {c: x}, "fitted_by": "<run id>" or ""}`, every number
    # finite and at most 1e3 in size; 422 `learned_config_invalid`, field `config.learned`,
    # otherwise).
    channel_weights: dict[str, ChannelWeight] = Field(default_factory=dict)
    expected_channels: list[str] = Field(default_factory=list, max_length=4)
    within_channel: Literal["latest", "mean"] = "latest"
    review_on_conflict: bool = True
    # Readiness (slice 4.8): 1 to 4 channels before deciding (422 `min_channels`), and the
    # hours after a window's first communication was received at which it is decided
    # anyway, 1 to 720 (422 `cutoff_hours`). The defaults decide at the first assessment.
    min_channels: int = Field(default=1, ge=1, le=4)
    cutoff_hours: int = Field(default=72, ge=1, le=720)


class ShadowRuleOut(Schema):
    """A model version that scores a sample of the campaign's communications beside the
    one that decides (ADR-0032). A stopped rule is kept: `enabled` false, `stopped_at`."""

    id: uuid.UUID
    campaign_id: uuid.UUID
    model_version: ModelVersionBriefOut
    # The shadowed version's status now: a disabled one's jobs score nothing.
    model_status: str
    prompt_style: str  # the style it scores with ('' for a model that takes none)
    sample_percent: int
    enabled: bool
    created_by: UserOut | None
    created_at: datetime
    stopped_at: datetime | None


class ShadowRuleIn(Schema):
    # A candidate or an active model the organization may read (a built-in or its own);
    # a disabled one, another organization's or none is 422 (`model_version_id`).
    model_version_id: uuid.UUID
    # Blank: the model's own default style.
    prompt_style: str = Field(default="", max_length=32)
    sample_percent: int = Field(default=100, ge=1, le=100)

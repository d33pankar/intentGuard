from __future__ import annotations

import uuid
from datetime import datetime

from ninja import Schema
from pydantic import AliasChoices, Field

from intentguard.modelregistry.models import MAX_EVIDENCE, REASON_MAX, REASON_MIN
from intentguard.orgs.schemas import UserOut


class LlmModelOut(Schema):
    """An `llm` version's provider, endpoint host, the provider's model id and the prompt
    version it was registered with (ADR-0036); its credential by id."""

    provider: str
    host: str
    model: str
    prompt_version: str
    credential_id: uuid.UUID


class ModelVersionOut(Schema):
    id: uuid.UUID
    name: str
    version: str
    kind: str
    label: str
    description: str
    prompt_styles: list[str]
    default_prompt_style: str
    # `candidate` (never decides), `active` or `disabled`.
    status: str
    is_default: bool
    created_at: datetime
    # Which code builds its scorer: baseline, zeroshot, tfidf, onnx_classifier or llm.
    family: str
    # Whether the caller's organization owns it; false for the built-ins.
    owned: bool
    # The bundle's SHA-256; blank for a built-in.
    artifact_sha256: str
    # Whether the version has a calibration for its default prompt style (ADR-0031): the
    # one it scores with when a request names none. `models_get` lists every style's.
    calibrated: bool
    # An `llm` version's provider, host, model id and prompt version; null otherwise.
    llm: LlmModelOut | None = None


class IntervalOut(Schema):
    """An estimate with its 95% interval from `n` observations (`scoring.stats`)."""

    estimate: float
    low: float
    high: float
    n: int
    method: str
    confidence: float
    seed: int | None = None
    resamples: int | None = None


class BeforeAfterOut(Schema):
    before: IntervalOut  # the raw score
    after: IntervalOut  # the calibrated score, out of fold


class ReliabilityBinOut(Schema):
    """One equal-width bin of [0, 1]: its predictions' count and mean, and the share of
    their items that were INTERESTED (both null when it is empty)."""

    low: float
    high: float
    count: int
    predicted: float | None
    observed: float | None


class ReliabilityOut(Schema):
    bins: int
    before: list[ReliabilityBinOut]
    after: list[ReliabilityBinOut]


class CalibrationMetricsOut(Schema):
    """Over the stop-or-continue items the model judged (`scored_labels`), whatever the
    method fits: the Brier score and the expected calibration error before and after,
    with intervals, and the reliability tables. The "after" scores are out of fold."""

    n: int
    scored_labels: list[str]  # INTERESTED (1) and DISENGAGED (0)
    brier: BeforeAfterOut
    ece: BeforeAfterOut
    reliability: ReliabilityOut


class LeftOutOut(Schema):
    guard: int  # decided by a guard, so never the model's score
    uncertain: int  # UNCERTAIN items, which a Platt fit leaves out


class CalibrationFitOut(Schema):
    """The data a calibration was fitted on, as plain values."""

    dataset: str
    version: int
    content_sha256: str
    split: str
    n: int
    folds: int
    seed: int
    left_out: LeftOutOut
    # What each label was fitted as: isotonic fits UNCERTAIN as 0.5 (INTERESTED 1,
    # DISENGAGED 0); Platt fits INTERESTED and DISENGAGED only.
    targets: dict[str, float]


class CalibrationOut(Schema):
    """A model version's one calibration for a prompt style (ADR-0031). `params` are
    the numbers applied: an isotonic calibration's knots `x` and `y`, a Platt
    calibration's `a` and `b`."""

    id: uuid.UUID
    created_at: datetime
    prompt_style: str
    method: str
    params: dict[str, object]
    fit: CalibrationFitOut
    metrics: CalibrationMetricsOut
    run_id: uuid.UUID


class ModelVersionDetailOut(ModelVersionOut):
    """A version with its training configuration and headline val metrics."""

    updated_at: datetime
    artifact_size: int | None
    base_model: str
    config: dict[str, object]
    metrics: dict[str, object]
    created_by: UserOut | None
    # One per calibrated prompt style ('' for a model that takes none), by prompt style.
    calibrations: list[CalibrationOut]


class ModelVersionBriefOut(Schema):
    id: uuid.UUID
    name: str
    version: str
    kind: str


class ModelPromotionOut(Schema):
    """One change of a version's status. `actor` is null when the system made it (an
    operator's `model_status`)."""

    id: uuid.UUID
    created_at: datetime
    action: str
    from_status: str
    to_status: str
    actor: UserOut | None
    # Read from `ModelPromotion.shown_reason` on a row, from `reason` on a schema.
    reason: str = Field(
        validation_alias=AliasChoices("shown_reason", "reason"),
        description=(
            "Why, as the organization's staff wrote it. Empty on a built-in's promotions: "
            "an operator's reasons are withheld from the organizations that read them."
        ),
    )
    evidence_run_ids: list[uuid.UUID]


class ModelPromotionPage(Schema):
    items: list[ModelPromotionOut]
    next_cursor: str | None


class PromoteIn(Schema):
    reason: str = Field(min_length=REASON_MIN, max_length=REASON_MAX)
    # Recorded val or test evaluation runs of this model version (at least one).
    evidence_run_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_EVIDENCE)


class DemoteIn(Schema):
    reason: str = Field(min_length=REASON_MIN, max_length=REASON_MAX)


class LlmScorerIn(Schema):
    """An `llm` candidate from one of the organization's active credentials."""

    credential_id: uuid.UUID
    name: str = Field(min_length=1, max_length=64)
    version: str = Field(min_length=1, max_length=100)
    label: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=2000)

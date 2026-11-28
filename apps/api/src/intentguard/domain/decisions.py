"""The WTS decision policy (spec sections 2.3, 8.3, 8.5) as pure functions."""

from __future__ import annotations

from dataclasses import dataclass

from intentguard.domain.labels import DecisionStatus, EngineResolution, Label


@dataclass(frozen=True, slots=True)
class PolicyParams:
    """Thresholds of one policy version. `0 <= review_low <= threshold <= review_high <= 1`."""

    threshold: float = 0.5
    review_low: float = 0.4
    review_high: float = 0.6

    def __post_init__(self) -> None:
        if not 0.0 <= self.review_low <= self.threshold <= self.review_high <= 1.0:
            msg = "expected 0 <= review_low <= threshold <= review_high <= 1"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class Decision:
    status: DecisionStatus
    engine_resolution: EngineResolution | None
    to_stop: bool | None


REVIEW = Decision(DecisionStatus.REQUIRES_REVIEW, None, None)


def label_for_score(score: float, params: PolicyParams) -> Label:
    """Map a model score to a label through the review band."""
    if score >= params.review_high:
        return Label.INTERESTED
    if score < params.review_low:
        return Label.DISENGAGED
    return Label.UNCERTAIN


def decide(label: Label, score: float, params: PolicyParams, *, opt_out: bool = False) -> Decision:
    """Explicit opt-out is a rule, not a model judgement; uncertainty is never forced."""
    if opt_out or label == Label.DISENGAGED:
        return Decision(DecisionStatus.DECIDED, EngineResolution.NOT_INTERESTED, True)
    if label == Label.INTERESTED and score >= params.threshold:
        return Decision(DecisionStatus.DECIDED, EngineResolution.INTERESTED, False)
    return REVIEW


def engine_decision(
    label: Label,
    score: float,
    params: PolicyParams,
    *,
    opt_out: bool = False,
    calibration_missing: bool = False,
) -> Decision:
    """What the engine decides from one assessment (`decisions.services.record_decision`):
    review when a calibrated policy met a version with no calibration for its style
    (ADR-0031), else `decide`. The comparison's SQL replay
    (`decisions.selectors.replayed_outcome`) is held to this function by a property test,
    so a change to either fails until the other follows."""
    if calibration_missing:
        return REVIEW
    return decide(label, score, params, opt_out=opt_out)

import pytest

from intentguard.domain.decisions import (
    REVIEW,
    PolicyParams,
    decide,
    engine_decision,
    label_for_score,
)
from intentguard.domain.labels import DecisionStatus, EngineResolution, Label

P = PolicyParams()


@pytest.mark.parametrize(
    ("score", "label"),
    [
        (0.0, Label.DISENGAGED),
        (0.39, Label.DISENGAGED),
        (0.4, Label.UNCERTAIN),
        (0.59, Label.UNCERTAIN),
        (0.6, Label.INTERESTED),
        (1.0, Label.INTERESTED),
    ],
)
def test_review_band_boundaries(score: float, label: Label) -> None:
    assert label_for_score(score, P) == label


def test_interested_above_threshold_continues() -> None:
    d = decide(Label.INTERESTED, 0.8, P)
    assert (d.status, d.engine_resolution, d.to_stop) == (
        DecisionStatus.DECIDED,
        EngineResolution.INTERESTED,
        False,
    )


def test_disengaged_stops() -> None:
    d = decide(Label.DISENGAGED, 0.1, P)
    assert (d.status, d.engine_resolution, d.to_stop) == (
        DecisionStatus.DECIDED,
        EngineResolution.NOT_INTERESTED,
        True,
    )


def test_uncertain_and_contradictions_go_to_review() -> None:
    assert decide(Label.UNCERTAIN, 0.5, P).status == DecisionStatus.REQUIRES_REVIEW
    contradictory = decide(Label.INTERESTED, 0.3, P)  # label says yes, score below threshold
    assert contradictory.status == DecisionStatus.REQUIRES_REVIEW
    assert contradictory.engine_resolution is None and contradictory.to_stop is None


def test_opt_out_overrides_any_label() -> None:
    d = decide(Label.INTERESTED, 0.99, P, opt_out=True)
    assert d.engine_resolution == EngineResolution.NOT_INTERESTED and d.to_stop is True


def test_not_contacted_is_never_a_decision_output() -> None:
    outcomes = {decide(label, s, P).engine_resolution for label in Label for s in (0.0, 0.5, 1.0)}
    assert EngineResolution.NOT_CONTACTED not in outcomes


@pytest.mark.parametrize(
    "kwargs", [{"review_low": 0.7}, {"review_high": 0.2}, {"threshold": 1.5}, {"review_low": -0.1}]
)
def test_policy_params_validation(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError, match="review_low"):
        PolicyParams(**kwargs)


def test_the_engine_reviews_a_missing_calibration_and_otherwise_decides() -> None:
    """`engine_decision` is the rule `record_decision` applies (and the comparison's SQL
    replays): a calibrated policy that met no calibration goes to review whatever the
    label says; anything else is `decide`'s answer."""
    params = PolicyParams()
    for label in Label:
        for opt_out in (False, True):
            assert (
                engine_decision(label, 0.9, params, opt_out=opt_out, calibration_missing=True)
                == REVIEW
            )
            assert engine_decision(label, 0.9, params, opt_out=opt_out) == decide(
                label, 0.9, params, opt_out=opt_out
            )

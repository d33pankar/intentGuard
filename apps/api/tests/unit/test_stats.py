"""The statistics every reported number carries (ADR-0028): worked values, and with
hypothesis the properties an interval must keep."""

from __future__ import annotations

from collections.abc import Sequence

import pytest
from hypothesis import given
from hypothesis import strategies as st

from intentguard.scoring.stats import (
    bootstrap_interval,
    brier,
    expected_calibration_error,
    mcnemar_exact,
    mcnemar_from_pairs,
    wilson_interval,
)


def _mean(values: Sequence[int]) -> float:
    return sum(values) / len(values)


# ---- Wilson -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("successes", "n", "low", "high"),
    [
        # Bounds from the score interval's quadratic, solved on its own (z = 1.95996).
        (0, 10, 0.0, 0.277533),
        (10, 10, 0.722467, 1.0),
        (15, 23, 0.448903, 0.811887),  # the baseline's published test accuracy
        (14, 17, 0.589705, 0.938089),  # and its val accuracy
    ],
)
def test_wilson_worked_values(successes: int, n: int, low: float, high: float) -> None:
    interval = wilson_interval(successes, n)

    assert interval.estimate == pytest.approx(successes / n)
    assert interval.low == pytest.approx(low, abs=1e-6)
    assert interval.high == pytest.approx(high, abs=1e-6)
    assert (interval.n, interval.method, interval.confidence) == (n, "wilson", 0.95)


def test_wilson_refuses_what_is_not_a_proportion() -> None:
    for successes, n in ((0, 0), (-1, 5), (6, 5)):
        with pytest.raises(ValueError, match=r"proportion|successes"):
            wilson_interval(successes, n)
    with pytest.raises(ValueError, match="confidence"):
        wilson_interval(1, 2, confidence=1.0)


def test_a_wider_confidence_gives_a_wider_interval() -> None:
    narrow, wide = wilson_interval(7, 20, confidence=0.8), wilson_interval(7, 20, confidence=0.99)

    assert wide.low < narrow.low and wide.high > narrow.high


@given(
    st.integers(min_value=1, max_value=2000).flatmap(
        lambda n: st.tuples(st.integers(0, n), st.just(n))
    )
)
def test_a_wilson_interval_holds_its_estimate_inside_zero_and_one(case: tuple[int, int]) -> None:
    successes, n = case
    interval = wilson_interval(successes, n)

    assert 0.0 <= interval.low <= interval.estimate <= interval.high <= 1.0


@given(
    st.integers(min_value=1, max_value=200).flatmap(
        lambda n: st.tuples(st.integers(0, n), st.just(n), st.integers(2, 20))
    )
)
def test_a_wilson_interval_narrows_as_n_grows(case: tuple[int, int, int]) -> None:
    """The same proportion over `scale` times the items gives a narrower interval."""
    successes, n, scale = case
    small, large = wilson_interval(successes, n), wilson_interval(successes * scale, n * scale)

    assert large.high - large.low < small.high - small.low


# ---- bootstrap ---------------------------------------------------------------------------


def test_a_bootstrap_repeats_with_its_seed() -> None:
    sample = [1, 0, 1, 1, 0, 1, 0, 1, 1, 1, 0, 1]
    first = bootstrap_interval(sample, _mean, seed=7, resamples=500)
    again = bootstrap_interval(sample, _mean, seed=7, resamples=500)

    assert first == again
    assert (first.seed, first.resamples, first.method, first.n) == (
        7,
        500,
        "percentile_bootstrap",
        12,
    )
    assert first.estimate == pytest.approx(8 / 12)


def test_a_constant_sample_has_a_point_interval() -> None:
    interval = bootstrap_interval([1, 1, 1, 1], _mean, seed=0, resamples=200)

    assert (interval.estimate, interval.low, interval.high) == (1.0, 1.0, 1.0)


def test_a_bootstrap_draws_from_the_stream_python_keeps_stable() -> None:
    """Imports recompute a run's figures exactly, so a seed must give the same interval
    on every Python: the draws come from `random()`, whose stream Python keeps for a
    seed, and these bounds are pinned (a change to the draw changes them)."""
    sample = [1, 0, 1, 1, 0, 1, 0, 1, 1, 1, 0, 1]

    interval = bootstrap_interval(sample, _mean, seed=7, resamples=500)

    assert (interval.low, interval.high) == (5 / 12, 11 / 12)


def test_a_bootstrap_refuses_an_empty_sample_or_no_resamples() -> None:
    with pytest.raises(ValueError, match="observation"):
        bootstrap_interval([], _mean, seed=0)
    with pytest.raises(ValueError, match="resamples"):
        bootstrap_interval([1], _mean, seed=0, resamples=0)


@given(
    st.lists(st.integers(0, 1), min_size=1, max_size=60),
    st.integers(min_value=0, max_value=2**32),
)
def test_a_bootstrap_interval_of_a_proportion_holds_its_estimate(
    sample: list[int], seed: int
) -> None:
    interval = bootstrap_interval(sample, _mean, seed=seed, resamples=300)

    assert 0.0 <= interval.low <= interval.estimate <= interval.high <= 1.0


def test_as_dict_rounds_the_bounds_and_drops_what_does_not_apply() -> None:
    wilson = wilson_interval(15, 23).as_dict(3)

    assert wilson == {
        "estimate": 0.652,
        "low": 0.449,
        "high": 0.812,
        "n": 23,
        "method": "wilson",
        "confidence": 0.95,
    }


# ---- McNemar -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("b", "c", "p_value"),
    [(0, 0, 1.0), (1, 5, 14 / 64), (5, 1, 14 / 64), (0, 6, 2 / 64), (3, 3, 1.0), (0, 1, 1.0)],
)
def test_mcnemar_exact_worked_values(b: int, c: int, p_value: float) -> None:
    result = mcnemar_exact(b, c)

    assert (result.b, result.c) == (b, c)
    assert result.p_value == pytest.approx(p_value)


def test_mcnemar_counts_the_discordant_items() -> None:
    first = [True, True, False, True, False, True]
    second = [True, False, True, False, False, False]

    assert mcnemar_from_pairs(first, second) == mcnemar_exact(3, 1)
    with pytest.raises(ValueError, match="same items"):
        mcnemar_from_pairs([True], [True, False])
    with pytest.raises(ValueError, match="negative"):
        mcnemar_exact(-1, 2)


@given(st.integers(0, 60), st.integers(0, 60))
def test_mcnemar_is_symmetric_and_a_probability(b: int, c: int) -> None:
    p_value = mcnemar_exact(b, c).p_value

    assert 0.0 < p_value <= 1.0
    assert p_value == mcnemar_exact(c, b).p_value


# ---- calibration -------------------------------------------------------------------------


def test_brier_worked_value() -> None:
    assert brier([1.0, 0.0, 0.5], [1, 0, 1]) == pytest.approx(0.25 / 3)
    assert brier([0.2], [True]) == pytest.approx(0.64)


def test_expected_calibration_error_worked_value() -> None:
    # Bin 9 holds two 0.9s, one right: |0.5 - 0.9| * 2/4. Bin 1 two 0.1s, none: 0.1 * 2/4.
    assert expected_calibration_error([0.9, 0.9, 0.1, 0.1], [1, 0, 0, 0]) == pytest.approx(0.25)
    # A probability of exactly 1 falls in the last bin, and a perfect forecast scores 0.
    assert expected_calibration_error([1.0, 0.0], [1, 0]) == pytest.approx(0.0)


def test_calibration_scores_refuse_bad_input() -> None:
    for probabilities, outcomes in (([0.5], [1, 0]), ([], []), ([1.5], [1]), ([0.5], [2])):
        with pytest.raises(ValueError):
            brier(probabilities, outcomes)
    with pytest.raises(ValueError, match="bin"):
        expected_calibration_error([0.5], [1], bins=0)


@given(
    st.lists(
        st.tuples(st.floats(0.0, 1.0, allow_nan=False), st.integers(0, 1)), min_size=1, max_size=50
    )
)
def test_calibration_scores_stay_in_zero_and_one(pairs: list[tuple[float, int]]) -> None:
    probabilities, outcomes = [p for p, _ in pairs], [y for _, y in pairs]

    assert 0.0 <= brier(probabilities, outcomes) <= 1.0
    assert 0.0 <= expected_calibration_error(probabilities, outcomes) <= 1.0

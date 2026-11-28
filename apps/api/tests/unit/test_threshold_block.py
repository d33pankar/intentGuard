"""The threshold block (`scoring/thresholds.py`, ADR-0033): what it refuses, and that its
intervals are the bootstrap of each policy's per-item costs, every policy and paired
difference over the same draws."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from intentguard.domain.costs import (
    MAX_CANDIDATES,
    Costs,
    Item,
    Search,
    TooManyCandidatesError,
    item_costs,
)
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.labels import Label
from intentguard.scoring.benchmark import Row
from intentguard.scoring.stats import Interval, bootstrap_interval
from intentguard.scoring.thresholds import (
    DIGITS,
    Settings,
    ThresholdError,
    calibration_used,
    frozen_block,
    items_of,
    policy_choices,
    selection_block,
    settings_of,
    verdict,
)

SETTINGS = Settings((1.0, 5.0), (0.1,), ("expected_loss", "accuracy"))
GOOD = {"cost_ratios": [1.0], "review_costs": [], "objectives": ["accuracy"]}


def _rows() -> list[Row]:
    """Interested and disengaged items that overlap in the middle, an uncertain one, an
    opt-out and a bare reply."""
    found = []
    for index, (gold, score) in enumerate(
        [
            ("INTERESTED", 0.9),
            ("INTERESTED", 0.55),
            ("INTERESTED", 0.4),
            ("DISENGAGED", 0.1),
            ("DISENGAGED", 0.45),
            ("DISENGAGED", 0.6),
            ("UNCERTAIN", 0.5),
        ]
    ):
        found.append(Row(f"r{index}", "s", gold, gold, score, None, ""))
    found.append(Row("opt", "s", "INTERESTED", "DISENGAGED", 0.15, "opt_out", ""))
    found.append(Row("bare", "s", "DISENGAGED", "UNCERTAIN", 0.5, "bare_reply", ""))
    return found


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def _params(choice: dict[str, Any]) -> PolicyParams:
    return PolicyParams(choice["threshold"], choice["review_low"], choice["review_high"])


def test_each_interval_is_the_bootstrap_of_its_per_item_costs() -> None:
    """The block draws once for every policy and pair; each interval is what a bootstrap
    of that policy's (or that pair's) per-item values alone gives."""
    rows = _rows()
    judged = [i for i in items_of(rows, None) if i.gold != Label.UNCERTAIN]
    selection = selection_block(rows, SETTINGS, None, seed=7)
    test = frozen_block(rows, selection, seed=11)

    for block, seed in ((selection, 7), (test, 11)):
        for choice in block["choices"]:  # type: ignore[attr-defined]
            costs = [
                float(c) for c in item_costs(judged, _params(choice), Costs(**choice["costs"]))
            ]
            alone = bootstrap_interval(costs, _mean, seed=seed).as_dict(DIGITS)
            assert {k: choice["figures"]["loss"][k] for k in ("low", "high", "n", "seed")} == {
                k: alone[k] for k in ("low", "high", "n", "seed")
            }
    for compared in test["comparisons"]:  # type: ignore[attr-defined]
        assert compared["difference"]["n"] == len(judged)
    assert len(test["comparisons"]) == 2 * (1 + 1)  # type: ignore[arg-type]


def test_a_search_refuses_more_candidates_than_it_takes() -> None:
    many = [Item(Label.INTERESTED, k / 20_000) for k in range(MAX_CANDIDATES)]
    with pytest.raises(TooManyCandidatesError, match="at most 10001"):
        Search(many)
    rows = [
        Row(f"r{k}", "s", "INTERESTED", "INTERESTED", k / 20_000, None, "")
        for k in range(MAX_CANDIDATES)
    ]
    with pytest.raises(ThresholdError, match="at most 10001"):
        selection_block(rows, SETTINGS, None, seed=0)
    assert len(Search(many[: MAX_CANDIDATES - 2]).points) == MAX_CANDIDATES - 1


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (None, "are cost_ratios, review_costs, objectives"),
        ({**GOOD, "extra": 1}, "are cost_ratios, review_costs, objectives"),
        ({**GOOD, "cost_ratios": "1"}, "lists of distinct values"),
        ({**GOOD, "cost_ratios": [float(k) for k in range(1, 22)]}, "at most 20 cost ratios"),
        ({**GOOD, "review_costs": [0.1, 0.1]}, "lists of distinct values"),
        ({**GOOD, "objectives": ["accuracy", "accuracy"]}, "lists of distinct values"),
        ({**GOOD, "cost_ratios": [-1.0]}, "do not validate"),
        ({**GOOD, "objectives": ["f1"]}, "do not validate"),
        ({**GOOD, "cost_ratios": []}, "at least one cost ratio and one objective"),
    ],
    ids=[
        "none",
        "extra",
        "not-list",
        "too-many",
        "twice",
        "objective-twice",
        "negative",
        "f1",
        "empty",
    ],
)
def test_settings_that_are_not_settings_are_refused(value: object, message: str) -> None:
    with pytest.raises(ThresholdError, match=message):
        settings_of(value)


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ({"method": "isotonic"}, "its method and params"),
        ({"method": "isotonic", "params": {"x": [0.5, 0.2], "y": [0.0, 1.0]}}, "not one"),
        ({"method": "magic", "params": {}}, "not one"),
    ],
)
def test_a_calibration_that_is_not_one_is_refused(value: object, message: str) -> None:
    with pytest.raises(ThresholdError, match=message):
        calibration_used(value)
    assert calibration_used(None) is None


def test_a_split_without_a_stop_or_continue_item_is_refused() -> None:
    uncertain = [Row("u", "s", "UNCERTAIN", "UNCERTAIN", 0.5, None, "")]
    with pytest.raises(ThresholdError, match="no stop-or-continue item"):
        selection_block(uncertain, SETTINGS, None, seed=0)


def _selection() -> dict[str, Any]:
    return selection_block(_rows(), SETTINGS, None, seed=0)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda b: {**b, "stage": "test"}, "freezes the choices of a selection block"),
        (lambda b: {**b, "choices": []}, "holds no choice"),
        (lambda b: {**b, "choices": [{"policy": "two_way"}]}, "does not validate"),
        (
            lambda b: {
                **b,
                "choices": [{**b["choices"][0], "review_low": 0.9, "review_high": 0.1}],
            },
            "does not validate",
        ),
        (lambda b: {**b, "score_kind": "calibrated"}, "score kind is not its calibration's"),
    ],
    ids=["stage", "no-choice", "missing-keys", "bad-band", "score-kind"],
)
def test_a_test_block_refuses_a_selection_it_cannot_freeze(change: Any, message: str) -> None:
    with pytest.raises(ThresholdError, match=message):
        frozen_block(_rows(), change(_selection()), seed=0)


def test_a_policy_takes_only_two_way_and_three_way_choices() -> None:
    block: dict[str, Any] = selection_block(
        _rows(), SETTINGS, {"method": "platt", "params": {"a": 4.0, "b": -2.0}}, seed=0
    )
    kinds = {choice["policy"] for choice in block["choices"]}
    assert kinds == {"two_way", "three_way", "analytic"}

    taken = policy_choices(block)
    assert len(taken) == sum(1 for c in block["choices"] if c["policy"] != "analytic")
    assert {choice.score_kind for choice in taken} == {"calibrated"}
    choices: list[Any] = list(block["choices"])
    broken = {**block, "choices": [*choices, "not a choice", {"policy": "two_way"}]}
    assert len(policy_choices(broken)) == len(taken)  # malformed entries are no choice
    assert policy_choices({**block, "score_kind": "other"}) == []
    assert policy_choices({"score_kind": "raw", "choices": None}) == []


@pytest.mark.parametrize(
    ("unrounded", "expected"),
    [
        ((-0.01, -0.02, -0.004), "supported"),
        ((-0.01, -0.02, -0.00004), "inconclusive"),  # its upper bound is stored as -0.0
        ((-0.01, -0.02, 0.0), "inconclusive"),
        ((0.01, 0.004, 0.02), "not_supported"),
        ((0.01, 0.00004, 0.02), "inconclusive"),  # its lower bound is stored as 0.0
        ((0.00004, 0.00001, 0.00009), "inconclusive"),  # all of it rounds to zero
        ((0.0, -0.01, 0.01), "inconclusive"),
    ],
)
def test_the_verdict_is_read_from_the_bounds_as_stored(
    unrounded: tuple[float, float, float], expected: str
) -> None:
    """A stored block never says `supported` beside an upper bound stored as -0.0: the
    verdict reads the rounded figures."""
    estimate, low, high = unrounded
    stored = Interval(estimate, low, high, 8, "percentile_bootstrap", seed=0, resamples=2000)
    figures = stored.as_dict(DIGITS)

    assert verdict(figures) == expected


@given(
    golds=st.lists(
        st.sampled_from(["INTERESTED", "DISENGAGED", "UNCERTAIN"]), min_size=2, max_size=14
    ),
    scores=st.lists(st.integers(0, 1000), min_size=14, max_size=14),
    seed=st.integers(0, 50),
)
@settings(max_examples=40, deadline=None)
def test_no_stored_comparison_contradicts_its_verdict(
    golds: list[str], scores: list[int], seed: int
) -> None:
    rows = [
        Row(f"r{i}", "s", gold, gold, score / 1000, None, "")
        for i, (gold, score) in enumerate(zip(golds, scores, strict=False))
    ]
    if not any(gold != "UNCERTAIN" for gold in golds):
        return
    selection = selection_block(rows, SETTINGS, None, seed=seed)
    test = frozen_block(rows, selection, seed=seed)

    for compared in test["comparisons"]:  # type: ignore[attr-defined]
        difference = compared["difference"]
        assert compared["verdict"] == verdict(difference)
        if compared["verdict"] == "supported":
            assert difference["estimate"] < 0 and difference["high"] < 0
        if compared["verdict"] == "not_supported":
            assert difference["estimate"] > 0 and difference["low"] > 0


def test_without_the_accuracy_objective_there_is_nothing_to_compare() -> None:
    alone = Settings((1.0, 5.0), (0.1,), ("expected_loss",))
    selection = selection_block(_rows(), alone, None, seed=0)

    assert frozen_block(_rows(), selection, seed=0)["comparisons"] == []

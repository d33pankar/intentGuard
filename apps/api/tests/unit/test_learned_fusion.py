"""Learned fusion (slice 4.9, ADR-0035): the arithmetic the engine applies equals
scikit-learn's prediction, an absent channel enters as 0.5 with its presence off, a
channel the numbers do not name takes no part, the sigmoid never overflows, the rules of
4.7 still come first, the numbers are validated before a policy stores them, and the fit
reads UNCERTAIN cases twice at half weight."""

from __future__ import annotations

import itertools
import math
import subprocess
import sys
import tomllib
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from sklearn.linear_model import LogisticRegression

from intentguard.domain.decisions import PolicyParams, label_for_score
from intentguard.domain.fusion import (
    AVERAGE,
    LEARNED,
    LEARNED_BOUND,
    PRESENT,
    RULE_BAND,
    RULE_CONFLICT,
    RULE_NO_VALID_INPUT,
    RULE_OPT_OUT,
    UNWEIGHTED,
    WEIGHTED,
    FusionInput,
    FusionPolicy,
    LearnedFusion,
    fuse,
    learned_from_config,
    learned_problem,
    same_learned,
    sigmoid,
    weights_problem,
)
from intentguard.domain.labels import Label
from intentguard.scoring.fusion_fit import Example, FusionFitError, fit

CHANNELS = ("call", "email", "form")
API = Path(__file__).resolve().parents[2]
NUMBER = st.floats(min_value=-LEARNED_BOUND, max_value=LEARNED_BOUND, allow_nan=False)
SCORE = st.floats(min_value=0.0, max_value=1.0, allow_nan=False)
AT = datetime(2026, 11, 2, tzinfo=UTC)


def _learned(intercept: float, score: list[float], presence: list[float]) -> LearnedFusion:
    return LearnedFusion(
        channels=CHANNELS,
        intercept=intercept,
        score_coef=dict(zip(CHANNELS, score, strict=True)),
        presence_coef=dict(zip(CHANNELS, presence, strict=True)),
    )


def _sklearn(learned: LearnedFusion) -> LogisticRegression:
    """A fitted-looking `LogisticRegression` holding exactly these numbers."""
    model = LogisticRegression()
    model.classes_ = np.array([0, 1])
    model.coef_ = np.array(
        [
            [
                *(learned.score_coef[c] for c in CHANNELS),
                *(learned.presence_coef[c] for c in CHANNELS),
            ]
        ]
    )
    model.intercept_ = np.array([learned.intercept])
    model.n_features_in_ = 2 * len(CHANNELS)
    return model


@settings(max_examples=300, deadline=None)
@given(
    intercept=NUMBER,
    score=st.lists(NUMBER, min_size=3, max_size=3),
    presence=st.lists(NUMBER, min_size=3, max_size=3),
    scores=st.lists(st.one_of(st.none(), SCORE), min_size=3, max_size=3),
)
def test_the_arithmetic_is_scikit_learns_prediction(
    intercept: float, score: list[float], presence: list[float], scores: list[float | None]
) -> None:
    learned = _learned(intercept, score, presence)
    heard = {c: s for c, s in zip(CHANNELS, scores, strict=True) if s is not None}

    expected = _sklearn(learned).predict_proba([learned.features(heard)])[0][1]

    assert learned.score(heard) == pytest.approx(expected, abs=1e-9)


def test_an_absent_channel_enters_as_half_with_its_presence_off() -> None:
    learned = _learned(-0.3, [2.0, 1.5, -1.0], [0.4, -0.2, 0.7])

    alone = learned.score({"call": 0.8})

    logit = -0.3 + 2.0 * 0.8 + 0.4 + 1.5 * 0.5 + -1.0 * 0.5
    assert alone == pytest.approx(1 / (1 + math.exp(-logit)), abs=1e-12)
    assert learned.features({"call": 0.8}) == [0.8, 0.5, 0.5, 1.0, 0.0, 0.0]
    # A channel the numbers do not name takes no part.
    assert learned.score({"call": 0.8, "chat": 0.01}) == alone


def test_the_sigmoid_never_overflows() -> None:
    assert sigmoid(-7_000.0) == 0.0
    assert sigmoid(7_000.0) == 1.0
    assert sigmoid(0.0) == 0.5
    learned = _learned(-LEARNED_BOUND, [-LEARNED_BOUND] * 3, [-LEARNED_BOUND] * 3)
    assert learned.score(dict.fromkeys(CHANNELS, 1.0)) == 0.0


def _block(**changes: object) -> dict[str, object]:
    block: dict[str, object] = {
        "schema": 1,
        "channels": ["call", "email", "form"],
        "intercept": 0.1,
        "score": {"call": 1.0, "email": 2.0, "form": -0.5},
        "presence": {"call": 0.0, "email": 0.3, "form": 0.2},
        "fitted_by": "",
    }
    return {**block, **changes}


@pytest.mark.parametrize(
    ("block", "problem"),
    [
        ("learned", "an object"),
        ({"schema": 1}, "exactly"),
        (_block(extra=1), "exactly"),
        (_block(schema=2), "schema is 1"),
        (_block(schema=True), "schema is 1"),
        (_block(channels=[]), "at least one"),
        (_block(channels="call"), "at least one"),
        (_block(channels=["call", "sms", "form"]), "names a channel other than"),
        (_block(channels=["call", "call", "form"]), "once"),
        (_block(intercept=math.nan), "finite"),
        (_block(intercept=math.inf), "finite"),
        (_block(intercept=1000.5), "from -1000 to 1000"),
        (_block(intercept=True), "not a number"),
        (_block(intercept="1"), "not a number"),
        (_block(score={"call": 1.0, "email": 2.0}), "names exactly"),
        (_block(presence={"call": 0, "email": 0, "form": [1]}), "not a number"),
        (_block(score={"call": 1.0, "email": -1001.0, "form": 0}), "from -1000 to 1000"),
        (_block(fitted_by="run 7"), "a run id or blank"),
        (_block(fitted_by=7), "not a string"),
    ],
)
def test_numbers_a_policy_cannot_store_are_refused(block: object, problem: str) -> None:
    assert problem in learned_problem(block)
    assert learned_from_config(block) is None


def test_numbers_a_policy_can_store_read_back() -> None:
    run = str(uuid.uuid7())
    block = _block(fitted_by=run, intercept=-1000, channels=["call", "email", "form", "chat"])
    block["score"] = {"call": 1.0, "email": 2.0, "form": -0.5, "chat": 0.0}
    block["presence"] = {"call": 0, "email": 0.3, "form": 0.2, "chat": 1000}

    assert learned_problem(block) == ""
    learned = learned_from_config(block)
    assert learned is not None and learned.fitted_by == run
    assert learned.as_config() == {
        **block,
        "intercept": -1000.0,
        "presence": {"call": 0.0, "email": 0.3, "form": 0.2, "chat": 1000.0},
    }
    assert same_learned(learned, learned_from_config(learned.as_config()))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="numbers"):
        FusionPolicy(method=LEARNED)


def _input(key: str, channel: str, score: float, **flags: Any) -> FusionInput:
    return FusionInput(
        key=key,
        channel=channel,
        event_time=AT + timedelta(minutes=len(key)),
        score=flags.pop("raw", score),
        score_used=score,
        score_kind=flags.pop("kind", "raw"),
        **flags,
    )


def _policy(learned: LearnedFusion) -> FusionPolicy:
    return FusionPolicy(params=PolicyParams(), method=LEARNED, learned=learned)


def test_the_band_reads_the_learned_score_after_the_rules_of_4_7() -> None:
    learned = _learned(-2.0, [4.0, 1.0, 1.0], [0.0, 0.0, 0.0])
    inputs = [_input("a1", "call", 0.9), _input("b22", "email", 0.55)]

    fused = fuse(inputs, _policy(learned))

    expected = learned.score({"call": 0.9, "email": 0.55})
    assert fused.rule == RULE_BAND and fused.score_used == pytest.approx(expected)
    assert fused.decision.to_stop is (expected < 0.4)
    assert [u.weight for u in fused.inputs] == [0.5, 0.5]  # average's shares
    # The rules come first: an opt-out stops, no counted input is a review, and an
    # interested and a disengaged channel are a review.
    stopped = fuse([*inputs, _input("c333", "form", 0.1, opt_out=True)], _policy(learned))
    assert stopped.rule == RULE_OPT_OUT and stopped.decision.to_stop is True
    bare = fuse([_input("a1", "call", 0.5, no_signal=True)], _policy(learned))
    assert (bare.rule, bare.decision.to_stop, bare.score_used) == (RULE_NO_VALID_INPUT, None, None)
    conflict = fuse([_input("a1", "call", 0.9), _input("b22", "email", 0.1)], _policy(learned))
    assert conflict.rule == RULE_CONFLICT and conflict.decision.to_stop is None


def test_a_channel_the_numbers_do_not_name_is_unweighted() -> None:
    learned = _learned(0.0, [3.0, 0.0, 0.0], [0.0, 0.0, 0.0])

    fused = fuse([_input("a1", "call", 0.8), _input("b22", "chat", 0.05)], _policy(learned))

    by_channel = {u.input.channel: u for u in fused.inputs}
    assert (by_channel["call"].availability, by_channel["chat"].availability) == (
        PRESENT,
        UNWEIGHTED,
    )
    assert by_channel["chat"].weight == 0.0
    assert fused.score_used == pytest.approx(learned.score({"call": 0.8}))
    alone = fuse([_input("b22", "chat", 0.05)], _policy(learned))
    assert alone.rule == RULE_NO_VALID_INPUT


def test_the_aggregate_is_the_learned_function_of_the_raw_scores() -> None:
    learned = _learned(0.5, [1.0, 2.0, 0.0], [0.1, 0.1, 0.0])
    inputs = [
        _input("a1", "call", 0.7, raw=0.6, kind="calibrated"),
        _input("b22", "email", 0.8, raw=0.9, kind="calibrated"),
    ]

    fused = fuse(inputs, _policy(learned))

    assert fused.aggregate_score == pytest.approx(learned.score({"call": 0.6, "email": 0.9}))
    assert fused.score_used == pytest.approx(learned.score({"call": 0.7, "email": 0.8}))
    assert fuse(inputs, FusionPolicy(method=AVERAGE)).aggregate_score == pytest.approx(0.75)


def _examples() -> list[Example]:
    return [
        Example({"call": 0.9, "email": 0.8}, "INTERESTED"),
        Example({"call": 0.8}, "INTERESTED"),
        Example({"form": 0.7}, "INTERESTED"),
        Example({"call": 0.2, "email": 0.3}, "DISENGAGED"),
        Example({"email": 0.1}, "DISENGAGED"),
        Example({"form": 0.25, "call": 0.3}, "DISENGAGED"),
        Example({"call": 0.55, "form": 0.5}, "UNCERTAIN"),
    ]


def test_the_fit_is_scikit_learns_with_uncertain_cases_twice_at_half_weight() -> None:
    examples = _examples()
    learned = fit(examples, channels=CHANNELS, regularization=1.0, fitted_by="")

    shape = _learned(0.0, [0.0] * 3, [0.0] * 3)
    features, targets, weights = [], [], []
    for example in examples:
        pairs = (
            [(1, 0.5), (0, 0.5)]
            if example.label == "UNCERTAIN"
            else [(1 if example.label == "INTERESTED" else 0, 1.0)]
        )
        for target, weight in pairs:
            features.append(shape.features(example.scores))
            targets.append(target)
            weights.append(weight)
    model = LogisticRegression(C=1.0, l1_ratio=0.0, solver="lbfgs", tol=1e-10, max_iter=10_000)
    model.fit(features, targets, sample_weight=weights)

    assert learned.intercept == round(float(model.intercept_[0]), 6)
    assert [learned.score_coef[c] for c in CHANNELS] == [
        round(float(v), 6) for v in model.coef_[0][:3]
    ]
    assert learned.score({"call": 0.55, "form": 0.5}) == pytest.approx(0.5, abs=0.2)
    assert fit(examples, channels=CHANNELS, regularization=1.0) == learned


def test_a_fit_needs_both_classes_in_train() -> None:
    only_interested = [e for e in _examples() if e.label != "DISENGAGED"]

    with pytest.raises(FusionFitError, match="labelled DISENGAGED"):
        fit(only_interested, channels=CHANNELS, regularization=1.0)


def test_scikit_learn_loads_only_when_a_fit_runs() -> None:
    """The fit joins the ADR-0006 contract as `calibration_fit` does: its one edge to
    scikit-learn is the lazy import the contract ignores, and importing the arithmetic,
    the fit or the run block loads no scikit-learn."""
    contracts = tomllib.loads((API / "pyproject.toml").read_text())["tool"]["importlinter"]
    (runtimes,) = (c for c in contracts["contracts"] if "ADR-0006" in c["name"])
    assert "intentguard.scoring.fusion_fit -> sklearn" in runtimes["ignore_imports"]
    assert "sklearn" in runtimes["forbidden_modules"]
    code = (
        "import sys; import intentguard.domain.fusion, intentguard.scoring.fusion_fit, "
        "intentguard.scoring.fusion_runs; print('sklearn' in sys.modules)"
    )
    done = subprocess.run(  # noqa: S603 - this interpreter with a fixed program
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, cwd=API
    )
    assert done.stdout.strip().splitlines()[-1] == "False"


# ---- totality (fix round 1) -------------------------------------------------------------

JUNK = st.recursive(
    st.none()
    | st.booleans()
    | st.integers(min_value=-(10**400), max_value=10**400)
    | st.floats(allow_nan=True, allow_infinity=True)
    | st.text(max_size=8)
    | st.sampled_from(["call", "email", "form", "chat", "", str(uuid.uuid7())]),
    lambda inner: (
        st.lists(inner, max_size=4) | st.dictionaries(st.text(max_size=8), inner, max_size=4)
    ),
    max_leaves=12,
)
KEYS = ["schema", "channels", "intercept", "score", "presence", "fitted_by"]


@settings(max_examples=400, deadline=None)
@given(
    changes=st.dictionaries(st.sampled_from([*KEYS, "extra"]), JUNK, max_size=4),
    dropped=st.lists(st.sampled_from(KEYS), max_size=2),
    whole=st.one_of(st.none(), JUNK),
)
def test_the_validator_is_total(
    changes: dict[str, object], dropped: list[str], whole: object
) -> None:
    """Whatever a stored `config.learned` holds (big ints, NaN, strings, nested junk,
    missing keys), the validator answers and the reader refuses: neither raises."""
    block = {key: value for key, value in _block(**changes).items() if key not in dropped}
    for value in (block, whole, {"learned": block}):
        problem = learned_problem(value)
        assert isinstance(problem, str)
        assert (learned_from_config(value) is None) == bool(problem)


def test_an_int_past_float_range_is_refused_not_raised() -> None:
    huge = 10**400
    assert "from -1000 to 1000" in learned_problem(_block(intercept=huge))
    assert "from -1000 to 1000" in learned_problem(
        _block(score={"call": huge, "email": 0, "form": 0})
    )
    assert "schema is 1" in learned_problem(_block(schema=1.0))  # the catalog check reads '1'
    assert "0 or a number" in weights_problem({"call": huge})


def test_the_numbers_cannot_be_changed() -> None:
    learned = _learned(0.1, [1.0, 2.0, 3.0], [0.0, 0.5, 1.0])
    with pytest.raises(TypeError):
        learned.score_coef["call"] = 9.0  # type: ignore[index]
    with pytest.raises(AttributeError):
        learned.intercept = 9.0  # type: ignore[misc]
    assert learned == _learned(0.1, [1.0, 2.0, 3.0], [0.0, 0.5, 1.0])


def test_a_score_on_a_band_edge_keeps_its_side_whatever_the_weights() -> None:
    """A channel's score is its representative's, never rebuilt as (w * s) / w, so a
    score on 0.4 or 0.6 is no conflict unless the labels say so, under every grid point."""
    params = PolicyParams()
    grid = [p for p in itertools.product((0.0, 0.5, 1.0, 2.0), repeat=3) if any(p)]
    for edge, other in ((0.4, 0.9), (0.6, 0.1), (0.4, 0.3), (0.6, 0.45)):
        for first, second in itertools.permutations(CHANNELS, 2):
            inputs = [_input("a", first, edge), _input("bb", second, other)]
            truly = {label_for_score(edge, params), label_for_score(other, params)}
            expected = Label.INTERESTED in truly and Label.DISENGAGED in truly
            for point in grid:
                weights = dict(zip(CHANNELS, point, strict=True))
                if weights[first] and weights[second]:
                    fused = fuse(inputs, FusionPolicy(method=WEIGHTED, weights=weights))
                    assert fused.conflict is expected, (edge, other, first, second, point)

"""Calibration (ADR-0031): the worker applies with plain arithmetic what scikit-learn
fitted, and the result is the same. Isotonic stays monotone and inside [0, 1]; Platt is
a logistic of the score. The fit's figures are out of fold and repeat exactly, and the
pipeline's band reads the score its policy names while a guard decides as before."""

from __future__ import annotations

import itertools
import math
import warnings
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from intentguard.domain.decisions import PolicyParams
from intentguard.domain.labels import Label
from intentguard.scoring import pipeline
from intentguard.scoring.benchmark import Row
from intentguard.scoring.calibration import (
    CALIBRATED,
    LABEL_VALUES,
    CalibrationError,
    Isotonic,
    Platt,
    calibrated,
    from_params,
)
from intentguard.scoring.calibration_fit import (
    CalibrationFitError,
    Point,
    Settings,
    calibration_block,
    fit,
    folds_of,
    settings_of,
)
from intentguard.scoring.protocol import ScoreResult
from intentguard.scoring.stats import reliability

INT, U, D = Label.INTERESTED, Label.UNCERTAIN, Label.DISENGAGED
scores = st.floats(min_value=0.0, max_value=1.0, allow_nan=False)
labelled = st.lists(st.tuples(scores, st.sampled_from([INT, U, D])), min_size=2, max_size=40)
probes = st.lists(st.floats(min_value=-0.5, max_value=1.5, allow_nan=False), max_size=30)


def _isotonic_model(pairs: list[tuple[float, str]]):  # type: ignore[no-untyped-def]
    from sklearn.isotonic import IsotonicRegression

    model = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip")
    return model.fit([s for s, _ in pairs], [LABEL_VALUES[label] for _, label in pairs])


@settings(max_examples=150, deadline=None)
@given(labelled, probes)
def test_isotonic_applies_what_scikit_learn_predicts(
    pairs: list[tuple[float, str]], xs: list[float]
) -> None:
    model = _isotonic_model(pairs)
    ours = Isotonic(tuple(model.X_thresholds_), tuple(model.y_thresholds_))

    expected = model.predict(xs) if xs else []
    for x, want in zip(xs, expected, strict=True):
        assert ours.apply(x) == pytest.approx(float(want), abs=1e-12)


@settings(max_examples=150, deadline=None)
@given(labelled, probes)
def test_isotonic_is_monotone_and_bounded(pairs: list[tuple[float, str]], xs: list[float]) -> None:
    model = _isotonic_model(pairs)
    ours = Isotonic(tuple(model.X_thresholds_), tuple(model.y_thresholds_))

    values = [ours.apply(x) for x in sorted(xs)]
    assert all(a <= b for a, b in itertools.pairwise(values))
    assert all(min(ours.y) <= v <= max(ours.y) and 0.0 <= v <= 1.0 for v in values)


@settings(max_examples=100, deadline=None)
@given(
    st.lists(st.tuples(scores, st.booleans()), min_size=4, max_size=40).filter(
        lambda pairs: len({y for _, y in pairs}) == 2
    ),
    probes,
)
def test_platt_applies_what_scikit_learn_predicts(
    pairs: list[tuple[float, bool]], xs: list[float]
) -> None:
    from sklearn.linear_model import LogisticRegression

    model = LogisticRegression(C=1.0).fit([[s] for s, _ in pairs], [int(y) for _, y in pairs])
    ours = Platt(float(model.coef_[0][0]), float(model.intercept_[0]))

    expected = model.predict_proba([[x] for x in xs])[:, 1] if xs else []
    for x, want in zip(xs, expected, strict=True):
        assert ours.apply(x) == pytest.approx(float(want), abs=1e-12)


def test_platt_never_overflows_and_stays_in_bounds() -> None:
    steep = Platt(1e6, -5e5)
    assert steep.apply(0.0) == 0.0 and steep.apply(1.0) == 1.0
    assert 0.0 < Platt(2.0, -1.0).apply(0.5) < 1.0
    assert calibrated(Platt(1.0, 0.0), 0.0) == 0.5


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("isotonic", {"x": [0.5, 0.5], "y": [0.1, 0.2]}),  # x must strictly increase
        ("isotonic", {"x": [0.1, 0.5], "y": [0.4, 0.2]}),  # y never decreases
        ("isotonic", {"x": [0.1], "y": [1.5]}),  # y in [0, 1]
        ("isotonic", {"x": [], "y": []}),
        ("isotonic", {"x": [0.1, 0.2], "y": [0.3]}),
        ("isotonic", {"x": [math.nan], "y": [0.3]}),
        ("isotonic", {"x": [True], "y": [0.3]}),  # a bool is no number
        ("isotonic", {"x": [0.1], "y": [0.3], "z": []}),
        ("isotonic", {"x": "0.1", "y": [0.3]}),
        ("platt", {"a": math.inf, "b": 0.0}),
        ("platt", {"a": 1.0}),
        ("sigmoid", {"a": 1.0, "b": 0.0}),
    ],
)
def test_numbers_that_are_not_a_calibration_are_refused(
    method: str, params: dict[str, object]
) -> None:
    with pytest.raises(CalibrationError):
        from_params(method, params)


def test_stored_numbers_round_trip() -> None:
    isotonic = from_params("isotonic", {"x": [0.2, 0.6], "y": [0.0, 1.0]})
    assert isotonic == Isotonic((0.2, 0.6), (0.0, 1.0))
    assert isotonic.apply(0.4) == pytest.approx(0.5, abs=1e-15)
    assert from_params("isotonic", isotonic.params()) == isotonic
    platt = from_params("platt", {"a": 6.5, "b": -2})
    assert platt == Platt(6.5, -2.0) and from_params("platt", platt.params()) == platt


def _rows(labels: list[tuple[str, float]], guard: list[int] = ()) -> list[Row]:  # type: ignore[assignment]
    return [
        Row(f"k{n:02}", "s", label, label, score, "opt_out" if n in guard else None)
        for n, (label, score) in enumerate(labels)
    ]


ROWS = _rows(
    [
        *[(INT, 0.82), (INT, 0.71), (INT, 0.66), (INT, 0.64), (U, 0.6), (U, 0.52), (U, 0.4)],
        *[(D, 0.31), (D, 0.2), (D, 0.15), (INT, 0.58), (D, 0.45)],
    ],
    guard=[9],  # the opt-out (D, 0.15): never fitted
)


@pytest.mark.parametrize("method", ["isotonic", "platt"])
def test_a_block_repeats_and_its_figures_are_out_of_fold(method: str) -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        block = calibration_block(ROWS, Settings(method, folds=3, seed=4))
    assert block == calibration_block(ROWS, Settings(method, folds=3, seed=4))
    assert block["left_out"] == {"guard": 1, "uncertain": 3 if method == "platt" else 0}
    assert block["n"] == (8 if method == "platt" else 11)
    figures: Any = block["metrics"]
    assert figures["n"] == 8  # stop-or-continue items the model judged
    assert figures["brier"]["before"]["n"] == figures["brier"]["after"]["n"] == 8
    table = figures["reliability"]
    assert table["bins"] == 10 and len(table["before"]) == len(table["after"]) == 10
    assert sum(b["count"] for b in table["before"]) == 8
    # The stored numbers are rounded, so an import computes the same block again.
    assert all(len(repr(v).split(".")[-1]) <= 6 for v in _numbers(block["params"]))
    assert settings_of(block) == Settings(method, folds=3, bins=10, seed=4)


def _numbers(params: object) -> list[float]:
    assert isinstance(params, dict)
    found: list[float] = []
    for value in params.values():
        found += value if isinstance(value, list) else [value]
    return found


def test_folds_are_stratified_by_label_and_follow_the_seed() -> None:
    points = [Point(f"p{n}", label, 0.5) for n, label in enumerate([INT] * 4 + [D] * 2 + [U] * 3)]

    fold = folds_of(points, 3, seed=1)

    assert sorted(fold.values()) == [0, 0, 0, 1, 1, 1, 2, 2, 2]
    for label in (INT, D, U):
        mine = [fold[p.id] for p in points if p.label == label]
        assert len(set(mine)) == min(len(mine), 3)  # one label spread over the folds
    assert folds_of(list(reversed(points)), 3, seed=1) == fold
    assert folds_of(points, 3, seed=2) != fold


def test_too_few_items_or_one_class_cannot_be_calibrated() -> None:
    with pytest.raises(CalibrationFitError, match="folds need"):
        calibration_block(ROWS[:3], Settings("isotonic", folds=5))
    with pytest.raises(CalibrationFitError, match="INTERESTED and DISENGAGED"):
        fit("platt", [Point("a", INT, 0.9), Point("b", INT, 0.8)])
    lonely = _rows([(INT, 0.9), (INT, 0.8), (INT, 0.7), (D, 0.1), (U, 0.5), (U, 0.4)])
    with pytest.raises(CalibrationFitError, match="fold"):
        calibration_block(lonely, Settings("platt", folds=2, seed=0))
    with pytest.raises(CalibrationFitError):
        Settings("sigmoid")
    with pytest.raises(CalibrationFitError):
        settings_of({"method": "isotonic", "settings": {"folds": "x"}})
    for bins in (1, 51, 10**9):  # an import's settings are held to what a config allows
        with pytest.raises(CalibrationFitError, match="bins"):
            settings_of({"method": "isotonic", "settings": {"folds": 2, "bins": bins, "seed": 0}})


def test_reliability_lists_every_bin() -> None:
    bins = reliability([0.05, 0.07, 0.95, 1.0], [0, 1, 1, 1], bins=4)

    assert [(b.low, b.high, b.count) for b in bins] == [
        (0.0, 0.25, 2),
        (0.25, 0.5, 0),
        (0.5, 0.75, 0),
        (0.75, 1.0, 2),
    ]
    assert bins[0].predicted == pytest.approx(0.06) and bins[0].observed == 0.5
    assert bins[1].predicted is None and bins[1].observed is None


class _Fixed:
    name = "fixed"
    version = "fixed-v1"
    kind = "test"
    prompt_style: str | None = None
    remote = False

    def __init__(self, score: float) -> None:
        self._score = score

    def load(self) -> None:
        return None

    def score(self, text: str) -> ScoreResult:
        return ScoreResult(score=self._score, verdict=f"fixed {self._score}")


DOWN = Isotonic((0.0, 1.0), (0.1, 0.2))  # every score calibrates to 0.1-0.2


def test_the_band_reads_the_score_the_policy_names() -> None:
    text = pipeline.prepare("Agent: Shall we? Customer: Yes, send me the details today please.")
    params = PolicyParams()

    raw = pipeline.assess(text, _Fixed(0.9), params, calibration=DOWN)
    used = pipeline.assess(text, _Fixed(0.9), params, calibration=DOWN, score_kind=CALIBRATED)

    assert (raw.label, raw.score, raw.calibrated_score, raw.score_used) == (INT, 0.9, 0.19, 0.9)
    assert (used.label, used.score, used.score_kind, used.score_used) == (D, 0.9, CALIBRATED, 0.19)
    with pytest.raises(ValueError, match="score kind"):
        pipeline.assess(text, _Fixed(0.9), params, score_kind="probability")


def test_a_guard_decides_as_before_and_is_never_calibrated() -> None:
    params = PolicyParams()
    opt_out = pipeline.prepare("Agent: Hello. Customer: Stop calling me, remove my number.")
    bare = pipeline.prepare("Agent: Shall we go ahead with the card? Customer: Hmm.")

    for prepared, guard in ((opt_out, "opt_out"), (bare, "bare_reply")):
        before = pipeline.assess(prepared, _Fixed(0.9), params)
        after = pipeline.assess(
            prepared, _Fixed(0.9), params, calibration=DOWN, score_kind=CALIBRATED
        )
        assert after.guard == before.guard == guard
        assert (after.label, after.score) == (before.label, before.score)
        assert (after.calibrated_score, after.score_kind) == (None, "raw")


def test_without_a_calibration_the_model_keeps_its_verdict_and_says_so() -> None:
    """The policy reads calibrated scores and the version has none: the label is the
    model's own (its raw score through the band, as a raw policy reads it), the raw score
    is kept, and `calibration_missing` sends the decision to review."""
    text = pipeline.prepare("Agent: Shall we? Customer: Yes, send me the details today please.")

    result = pipeline.assess(text, _Fixed(0.9), PolicyParams(), score_kind=CALIBRATED)

    assert (result.label, result.score, result.score_used) == (INT, 0.9, 0.9)
    assert (result.calibrated_score, result.score_kind, result.calibration_missing) == (
        None,
        "raw",
        True,
    )


SEPARABLE = [
    Point(f"s{n}", label, score)
    for n, (label, score) in enumerate(
        [
            *[(INT, 0.91), (INT, 0.83), (INT, 0.77), (INT, 0.7), (INT, 0.64)],
            *[(D, 0.41), (D, 0.33), (D, 0.22), (D, 0.1)],
        ]
    )
]


def _platt_reference(points: list[Point]) -> tuple[float, float]:
    """Platt's method written out: the targets (n+ + 1)/(n+ + 2) and 1/(n- + 2), and the
    unpenalized logistic likelihood minimized by scipy, a solver of its own."""
    import numpy as np
    from scipy.optimize import minimize  # type: ignore[import-untyped]

    positives = sum(1 for p in points if p.label == INT)
    negatives = len(points) - positives
    target: dict[str, float] = {INT: (positives + 1) / (positives + 2), D: 1 / (negatives + 2)}
    x = np.array([p.score for p in points])
    y = np.array([target[p.label] for p in points])

    def loss(w: np.ndarray) -> float:
        z = w[0] * x + w[1]
        return float(np.sum(np.logaddexp(0, z) - y * z))

    def gradient(w: np.ndarray) -> np.ndarray:
        p = 1 / (1 + np.exp(-(w[0] * x + w[1])))
        return np.array([np.sum((p - y) * x), np.sum(p - y)])

    found = minimize(loss, np.zeros(2), jac=gradient, method="BFGS", options={"gtol": 1e-12})
    return float(found.x[0]), float(found.x[1])


def test_platt_fits_the_smoothed_targets_without_a_penalty() -> None:
    """On separable items a 0/1 fit would run its slope off to infinity, and any penalty
    (scikit-learn's default C=1) pulls it in: the stored coefficients are Platt's
    smoothed-target fit with no penalty, to the six digits stored."""
    from sklearn.linear_model import LogisticRegression

    fitted = fit("platt", SEPARABLE)
    a, b = _platt_reference(SEPARABLE)
    penalized = LogisticRegression().fit(
        [[p.score] for p in SEPARABLE], [int(p.label == INT) for p in SEPARABLE]
    )

    assert isinstance(fitted, Platt) and math.isfinite(fitted.a)
    assert fitted.a == pytest.approx(a, abs=1e-5) and fitted.b == pytest.approx(b, abs=1e-5)
    assert abs(fitted.a - float(penalized.coef_[0][0])) > 1.0


def test_a_platt_fit_that_does_not_converge_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    from sklearn.exceptions import ConvergenceWarning

    from intentguard.scoring import calibration_fit

    monkeypatch.setattr(calibration_fit, "PLATT_MAX_ITER", 1)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ConvergenceWarning)
        with pytest.raises(CalibrationFitError, match="did not converge"):
            fit("platt", SEPARABLE)


def test_a_block_says_what_each_label_is_fitted_as_and_which_it_scores() -> None:
    isotonic = calibration_block(ROWS, Settings("isotonic", folds=3))
    platt = calibration_block(ROWS, Settings("platt", folds=3))

    assert isotonic["targets"] == {"INTERESTED": 1.0, "UNCERTAIN": 0.5, "DISENGAGED": 0.0}
    assert platt["targets"] == {"INTERESTED": 1.0, "DISENGAGED": 0.0}
    for block in (isotonic, platt):
        figures: Any = block["metrics"]
        assert figures["scored_labels"] == ["INTERESTED", "DISENGAGED"]

"""Fitting a calibration (ADR-0031), on the command line only: scikit-learn fits, and
`scoring.calibration` applies what it fitted with plain arithmetic.

A `calibrate` run scores one split with the model (the worker's pipeline), then fits
on the items the model judged: a guard's score is a rule's, never calibrated.

- `isotonic` fits the label as a number (INTERESTED 1, UNCERTAIN 0.5, DISENGAGED 0)
  with `IsotonicRegression(y_min=0, y_max=1, out_of_bounds="clip")`. The figures still
  score only the stop-or-continue items (`metrics.scored_labels`), so its UNCERTAIN
  items shape the fit and never the Brier score or the expected calibration error.
- `platt` fits stop-or-continue (INTERESTED 1, DISENGAGED 0; UNCERTAIN items are left
  out) with a one-feature logistic regression and no regularization (`C=inf`), on
  Platt's targets `(n+ + 1) / (n+ + 2)` and `1 / (n- + 2)`, given as sample weights: a
  small split is often separable, and on 0/1 targets its coefficient would run off. A
  fit that stops at its iteration cap without converging is refused, never stored.

The figures are honest about the fit: the "after" scores are out of fold. The items are
dealt to `folds` folds (stratified by label, in an order the seed fixes), each fold is
predicted by a fit on the others, and the calibration stored is the fit on every item.
Brier score and expected calibration error, before (the raw score) and after, are over
the stop-or-continue items, with seeded bootstrap intervals, and so is the reliability
table. Every number is computed from the run's rows (their scores rounded as a run
stores them) and the settings, and the fitted numbers are rounded to `PARAM_DIGITS`
before anything uses them, so an import computes the same block again.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass

from intentguard.domain.labels import Label
from intentguard.scoring.benchmark import Row
from intentguard.scoring.calibration import (
    ISOTONIC,
    LABEL_VALUES,
    PLATT,
    Calibration,
    CalibrationError,
    Isotonic,
    Platt,
    calibrated,
)
from intentguard.scoring.stats import (
    CALIBRATION_BINS,
    bootstrap_interval,
    brier,
    expected_calibration_error,
    reliability,
)

FOLDS = 5
MIN_FOLDS = 2
MAX_FOLDS = 10
MIN_BINS = 2
MAX_BINS = 50  # as a config allows (`experiments.configs.CalibrationSettings`)
PLATT_MAX_ITER = 10_000
PARAM_DIGITS = 6
DIGITS = 3
BINARY: dict[str, int] = {Label.INTERESTED: 1, Label.DISENGAGED: 0}


class CalibrationFitError(ValueError):
    """The split cannot be calibrated as asked: too few items the model judged, or a
    fold that would fit on one class."""


@dataclass(frozen=True, slots=True)
class Settings:
    method: str
    folds: int = FOLDS
    bins: int = CALIBRATION_BINS
    seed: int = 0

    def __post_init__(self) -> None:
        if self.method not in (ISOTONIC, PLATT):
            raise CalibrationFitError(f"unknown calibration method {self.method!r}")
        if not MIN_FOLDS <= self.folds <= MAX_FOLDS:
            raise CalibrationFitError(f"folds lie between {MIN_FOLDS} and {MAX_FOLDS}")
        if not MIN_BINS <= self.bins <= MAX_BINS:
            raise CalibrationFitError(f"bins lie between {MIN_BINS} and {MAX_BINS}")


@dataclass(frozen=True, slots=True)
class Point:
    id: str
    label: str
    score: float


def points_of(rows: Sequence[Row]) -> list[Point]:
    """The items the model judged, in key order: a guard decided the others."""
    return sorted(
        (Point(row.id, row.expected, row.score) for row in rows if row.guard is None),
        key=lambda point: point.id,
    )


def _fitted_on(method: str, points: Sequence[Point]) -> list[Point]:
    """The points a method fits on: every one for isotonic, stop-or-continue for Platt."""
    return list(points) if method == ISOTONIC else [p for p in points if p.label in BINARY]


def _rounded(value: float) -> float:
    return round(float(value), PARAM_DIGITS)


def fit(method: str, points: Sequence[Point]) -> Calibration:
    """The calibration `method` fits on `points` (those it uses), its numbers rounded."""
    used = _fitted_on(method, points)
    if method == ISOTONIC:
        if not used:
            raise CalibrationFitError("an isotonic fit needs at least one item the model judged")
        return _isotonic(used)
    if {p.label for p in used} != set(BINARY):
        raise CalibrationFitError("a Platt fit needs INTERESTED and DISENGAGED items")
    return _platt(used)


def _isotonic(points: Sequence[Point]) -> Isotonic:
    # scikit-learn is imported here, on the command line, never by the worker or the
    # API process (ADR-0006).
    from sklearn.isotonic import IsotonicRegression

    model = IsotonicRegression(y_min=0.0, y_max=1.0, increasing=True, out_of_bounds="clip")
    model.fit([p.score for p in points], [LABEL_VALUES[p.label] for p in points])
    try:
        return Isotonic(
            tuple(_rounded(v) for v in model.X_thresholds_),
            tuple(_rounded(v) for v in model.y_thresholds_),
        )
    except CalibrationError as exc:  # rounding merged two knots: scores this close
        raise CalibrationFitError(str(exc)) from None


def _platt(points: Sequence[Point]) -> Platt:
    from sklearn.linear_model import LogisticRegression

    positives = sum(1 for p in points if BINARY[p.label] == 1)
    negatives = len(points) - positives
    target = {1: (positives + 1) / (positives + 2), 0: 1 / (negatives + 2)}
    weights = [target[BINARY[p.label]] for p in points]
    scores = [[p.score] for p in points]
    model = LogisticRegression(C=math.inf, tol=1e-12, max_iter=PLATT_MAX_ITER)
    model.fit(
        scores + scores,
        [1] * len(points) + [0] * len(points),
        sample_weight=weights + [1 - w for w in weights],
    )
    if int(model.n_iter_[0]) >= PLATT_MAX_ITER:  # stopped, not converged: never stored
        msg = f"the Platt fit did not converge in {PLATT_MAX_ITER} iterations"
        raise CalibrationFitError(msg)
    return Platt(_rounded(model.coef_[0][0]), _rounded(model.intercept_[0]))


def _draw(seed: int, key: str) -> str:
    return hashlib.sha256(f"{seed}:fold:{key}".encode()).hexdigest()


def folds_of(points: Sequence[Point], folds: int, seed: int) -> dict[str, int]:
    """Each point's fold: within each label in the seed's order, dealt in turn, the
    count carried from one label to the next so the folds stay even."""
    order = sorted(points, key=lambda p: (p.label, _draw(seed, p.id)))
    return {point.id: index % folds for index, point in enumerate(order)}


def out_of_fold(settings: Settings, points: Sequence[Point]) -> dict[str, float]:
    """Each point's calibrated score from a fit on the other folds."""
    fold = folds_of(points, settings.folds, settings.seed)
    predicted: dict[str, float] = {}
    for held in range(settings.folds):
        inside = [p for p in points if fold[p.id] == held]
        if not inside:
            continue
        try:
            calibration = fit(settings.method, [p for p in points if fold[p.id] != held])
        except CalibrationFitError as exc:
            msg = f"fold {held + 1} of {settings.folds} cannot be fitted: {exc}"
            raise CalibrationFitError(msg) from None
        predicted.update({p.id: calibrated(calibration, p.score) for p in inside})
    return predicted


def _interval(
    pairs: Sequence[tuple[float, int]], statistic: Callable[..., float], seed: int
) -> dict[str, object]:
    def of(sample: Sequence[tuple[float, int]]) -> float:
        return statistic([p for p, _ in sample], [y for _, y in sample])

    return bootstrap_interval(pairs, of, seed=seed).as_dict(DIGITS)


def _ece(bins: int) -> Callable[..., float]:
    def statistic(probabilities: Sequence[float], outcomes: Sequence[int]) -> float:
        return expected_calibration_error(probabilities, outcomes, bins=bins)

    return statistic


def _table(pairs: Sequence[tuple[float, int]], bins: int) -> list[dict[str, object]]:
    def digits(value: float | None) -> float | None:
        return None if value is None else round(value, DIGITS)

    rows = reliability([p for p, _ in pairs], [y for _, y in pairs], bins=bins)
    return [
        {
            **asdict(row),
            "low": round(row.low, DIGITS),
            "high": round(row.high, DIGITS),
            "predicted": digits(row.predicted),
            "observed": digits(row.observed),
        }
        for row in rows
    ]


def calibration_block(rows: Sequence[Row], settings: Settings) -> dict[str, object]:
    """What a `calibrate` run records: the method and settings, the calibration fitted
    on every item it uses (`params`, `n`), what was left out, and the figures before and
    after, out of fold, with the reliability tables. Refused when the split is too small
    for the folds or a fold would fit on one class."""
    points = points_of(rows)
    used = _fitted_on(settings.method, points)
    if len(used) < settings.folds:
        msg = (
            f"{len(used)} item(s) to fit on; {settings.folds} folds need at least as many "
            "items the model judged"
        )
        raise CalibrationFitError(msg)
    binary = [p for p in points if p.label in BINARY]
    if not binary:
        raise CalibrationFitError("the figures need INTERESTED or DISENGAGED items")
    final = fit(settings.method, points)
    after = out_of_fold(settings, points)
    before_pairs = [(p.score, BINARY[p.label]) for p in binary]
    after_pairs = [(after[p.id], BINARY[p.label]) for p in binary]
    ece = _ece(settings.bins)
    return {
        "method": settings.method,
        "settings": {"folds": settings.folds, "bins": settings.bins, "seed": settings.seed},
        "params": final.params(),
        # What each label is fitted as: isotonic fits UNCERTAIN as 0.5, Platt leaves it out.
        "targets": targets_of(settings.method),
        "n": len(used),
        "left_out": {
            "guard": len(rows) - len(points),
            "uncertain": len(points) - len(used),
        },
        "metrics": {
            "n": len(binary),
            # The figures score the stop-or-continue items only, whatever the method fits.
            "scored_labels": [str(label) for label in sorted(BINARY, key=lambda k: -BINARY[k])],
            "brier": {
                "before": _interval(before_pairs, brier, settings.seed),
                "after": _interval(after_pairs, brier, settings.seed),
            },
            "ece": {
                "before": _interval(before_pairs, ece, settings.seed),
                "after": _interval(after_pairs, ece, settings.seed),
            },
            "reliability": {
                "bins": settings.bins,
                "before": _table(before_pairs, settings.bins),
                "after": _table(after_pairs, settings.bins),
            },
        },
    }


def targets_of(method: str) -> dict[str, float]:
    """The number each label is fitted as."""
    if method == ISOTONIC:
        return {str(label): value for label, value in LABEL_VALUES.items()}
    return {str(label): float(value) for label, value in BINARY.items()}


def settings_of(block: object) -> Settings:
    """The settings a recorded block was computed with: what an import computes it
    again from."""
    if not isinstance(block, dict):
        raise CalibrationFitError("a calibrate run records its calibration")
    chosen = block.get("settings")
    if not isinstance(chosen, dict) or not isinstance(block.get("method"), str):
        raise CalibrationFitError("a calibrate run records its method and settings")
    try:
        return Settings(
            method=str(block["method"]),
            folds=int(chosen["folds"]),
            bins=int(chosen["bins"]),
            seed=int(chosen["seed"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise CalibrationFitError(f"a calibrate run's settings do not read ({exc})") from None

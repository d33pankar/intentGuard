"""Calibration (ADR-0031): a model version's scores mapped onto what the labels say,
applied with plain arithmetic so the worker needs nothing new.

A calibration is fitted once per model version and prompt style
(`scoring.calibration_fit`, scikit-learn, on the command line) and stored as numbers
(`modelregistry_calibration.params`):

- `isotonic`: knots `x` (strictly increasing scores) and `y` (non-decreasing values in
  [0, 1]). A score is clipped to the knots' range and interpolated linearly between the
  two knots around it, as `IsotonicRegression(out_of_bounds="clip").predict` does from
  `X_thresholds_` and `y_thresholds_`. Fitted on the label as a number (INTERESTED 1,
  UNCERTAIN 0.5, DISENGAGED 0), it gives the expected interest at that score.
- `platt`: two coefficients, `1 / (1 + exp(-(a * score + b)))`, a logistic regression
  of stop-or-continue on the score, fitted without regularization.

Only a score the model gave is calibrated: a guard's score is a rule's (ADR-0012).
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Mapping
from dataclasses import dataclass

from intentguard.domain.labels import Label

ISOTONIC = "isotonic"
PLATT = "platt"
METHODS: tuple[str, ...] = (ISOTONIC, PLATT)
# The score a policy band reads (`catalog_policy.score_kind`).
RAW = "raw"
CALIBRATED = "calibrated"
SCORE_KINDS: tuple[str, ...] = (RAW, CALIBRATED)
# The label as a number, the target an isotonic calibration is fitted on.
LABEL_VALUES: Mapping[str, float] = {
    Label.INTERESTED: 1.0,
    Label.UNCERTAIN: 0.5,
    Label.DISENGAGED: 0.0,
}
MAX_KNOTS = 10_000  # more than any fit split this project holds will give


class CalibrationError(ValueError):
    """Stored numbers that are not a calibration this module can apply."""


def _number(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CalibrationError(f"{what} is not a number")
    number = float(value)
    if not math.isfinite(number):
        raise CalibrationError(f"{what} is not a finite number")
    return number


@dataclass(frozen=True, slots=True)
class Isotonic:
    x: tuple[float, ...]
    y: tuple[float, ...]

    method = ISOTONIC

    def __post_init__(self) -> None:
        if not 1 <= len(self.x) <= MAX_KNOTS or len(self.x) != len(self.y):
            raise CalibrationError(f"an isotonic calibration has 1 to {MAX_KNOTS} knot pairs")
        if any(b <= a for a, b in zip(self.x, self.x[1:], strict=False)):
            raise CalibrationError("an isotonic calibration's x knots strictly increase")
        if any(b < a for a, b in zip(self.y, self.y[1:], strict=False)):
            raise CalibrationError("an isotonic calibration's y knots never decrease")
        if any(not 0.0 <= value <= 1.0 for value in self.y):
            raise CalibrationError("an isotonic calibration's y knots lie in [0, 1]")

    def apply(self, score: float) -> float:
        x, y = self.x, self.y
        if len(x) == 1 or score <= x[0]:
            return y[0]
        if score >= x[-1]:
            return y[-1]
        right = bisect_right(x, score)  # x[right - 1] <= score < x[right]
        x0, x1, y0, y1 = x[right - 1], x[right], y[right - 1], y[right]
        return y0 + (y1 - y0) * (score - x0) / (x1 - x0)

    def params(self) -> dict[str, object]:
        return {"x": list(self.x), "y": list(self.y)}


@dataclass(frozen=True, slots=True)
class Platt:
    a: float
    b: float

    method = PLATT

    def __post_init__(self) -> None:
        _number(self.a, "a Platt coefficient")
        _number(self.b, "a Platt intercept")

    def apply(self, score: float) -> float:
        z = self.a * score + self.b
        if z >= 0:
            return 1.0 / (1.0 + math.exp(-z))
        e = math.exp(z)  # never overflows for z < 0
        return e / (1.0 + e)

    def params(self) -> dict[str, object]:
        return {"a": self.a, "b": self.b}


type Calibration = Isotonic | Platt


def from_params(method: str, params: Mapping[str, object]) -> Calibration:
    """The calibration `method` and `params` describe, checked: refused with
    `CalibrationError` when they are not one."""
    if not isinstance(params, Mapping):
        raise CalibrationError("a calibration's params are an object")
    if method == ISOTONIC:
        if set(params) != {"x", "y"}:
            raise CalibrationError("an isotonic calibration holds x and y")
        xs, ys = params["x"], params["y"]
        if not isinstance(xs, list) or not isinstance(ys, list):
            raise CalibrationError("an isotonic calibration's knots are lists")
        return Isotonic(
            tuple(_number(v, "a knot") for v in xs), tuple(_number(v, "a knot") for v in ys)
        )
    if method == PLATT:
        if set(params) != {"a", "b"}:
            raise CalibrationError("a Platt calibration holds a and b")
        return Platt(_number(params["a"], "a"), _number(params["b"], "b"))
    raise CalibrationError(f"unknown calibration method {method!r}")


def calibrated(calibration: Calibration, score: float) -> float:
    """The calibrated value of a model's score, in [0, 1]."""
    return min(max(calibration.apply(score), 0.0), 1.0)

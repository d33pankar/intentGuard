"""Fitting a learned fusion (slice 4.9, ADR-0035), on the command line only:
scikit-learn fits, and `domain.fusion.LearnedFusion` applies what it fitted with plain
arithmetic, in the worker and in a run's figures alike.

A fit reads examples, each one case under one pattern of its channels: the scores of the
channels that count there (absent ones enter as 0.5 with presence 0, as the engine
applies them), a target and a weight. A case labelled INTERESTED is the target 1 and
DISENGAGED 0, each at weight 1; an UNCERTAIN case enters twice at half weight, once as
each, so its fused score lands near 0.5 and the band sends it to review. The model is
`LogisticRegression` with an L2 penalty (`l1_ratio` 0) and the `lbfgs` solver, which is
deterministic and draws nothing (so it takes no seed), over the score of each channel
then its presence, with an intercept. A fit that stops at its iteration cap, or whose
numbers reach past `LEARNED_BOUND`, is refused, never stored. The numbers are rounded to
`PARAM_DIGITS`; an import fits again and accepts the recorded numbers within
`IMPORT_TOLERANCE` of its own (`scoring.fusion_runs`), since another platform's BLAS may
land a last digit apart.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from intentguard.domain.fusion import LEARNED_BOUND, LearnedFusion
from intentguard.domain.labels import Label

PARAM_DIGITS = 6
# How far an import's refit may lie from the recorded numbers: the honest refit noise of
# another platform measured at most 2e-6 (the recorded numbers are rounded to 1e-6), and
# a looser bound would let a forged export move the frozen choice.
IMPORT_TOLERANCE = 3e-6
MAX_ITER = 10_000
TOLERANCE = 1e-10
HALF = 0.5
TARGETS: dict[str, tuple[tuple[int, float], ...]] = {
    Label.INTERESTED: ((1, 1.0),),
    Label.DISENGAGED: ((0, 1.0),),
    Label.UNCERTAIN: ((1, HALF), (0, HALF)),
}


class FusionFitError(ValueError):
    """No learned fusion can be fitted as asked: a class absent, a fit that did not
    converge, or numbers out of bounds. The message names no text."""


@dataclass(frozen=True, slots=True)
class Example:
    """One case under one pattern: the scores of its channels that count there, and the
    case's label."""

    scores: Mapping[str, float]
    label: str


def _rounded(value: float) -> float:
    return round(float(value), PARAM_DIGITS)


def check_classes(examples: Sequence[Example]) -> None:
    """Refuse a fit with no example labelled INTERESTED or none labelled DISENGAGED: an
    UNCERTAIN case alone cannot say which way a score points."""
    labels = {example.label for example in examples}
    missing = [label for label in (Label.INTERESTED, Label.DISENGAGED) if label not in labels]
    if missing:
        msg = f"no example to fit on is labelled {' or '.join(missing)}"
        raise FusionFitError(msg)


def fit(
    examples: Sequence[Example],
    *,
    channels: Sequence[str],
    regularization: float,
    fitted_by: str = "",
) -> LearnedFusion:
    """The learned fusion `LogisticRegression` fits on `examples` with inverse
    regularization strength `regularization` (its `C`), its numbers rounded."""
    check_classes(examples)
    # scikit-learn is imported here, on the command line, never by the worker or the API
    # process (ADR-0006).
    from sklearn.linear_model import LogisticRegression

    shape = LearnedFusion(
        channels=tuple(channels),
        intercept=0.0,
        score_coef=dict.fromkeys(channels, 0.0),
        presence_coef=dict.fromkeys(channels, 0.0),
    )
    features: list[list[float]] = []
    targets: list[int] = []
    weights: list[float] = []
    for example in examples:
        for target, weight in TARGETS[example.label]:
            features.append(shape.features(example.scores))
            targets.append(target)
            weights.append(weight)
    model = LogisticRegression(
        C=regularization,
        l1_ratio=0.0,
        solver="lbfgs",
        tol=TOLERANCE,
        max_iter=MAX_ITER,
    )
    model.fit(features, targets, sample_weight=weights)
    if int(model.n_iter_[0]) >= MAX_ITER:  # stopped, not converged: never stored
        msg = f"the fit did not converge in {MAX_ITER} iterations"
        raise FusionFitError(msg)
    coefficients = [_rounded(value) for value in model.coef_[0]]
    intercept = _rounded(model.intercept_[0])
    if any(abs(value) > LEARNED_BOUND for value in [*coefficients, intercept]):
        msg = f"a fitted number is larger than {LEARNED_BOUND:g}"
        raise FusionFitError(msg)
    count = len(channels)
    return LearnedFusion(
        channels=tuple(channels),
        intercept=intercept,
        score_coef=dict(zip(channels, coefficients[:count], strict=True)),
        presence_coef=dict(zip(channels, coefficients[count:], strict=True)),
        fitted_by=fitted_by,
    )

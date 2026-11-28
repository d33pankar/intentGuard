"""Intervals and tests for the numbers a report cites (ADR-0028). Pure Python, so the
API, the worker and the research scripts compute them the same way.

- `wilson_interval`: a proportion, such as accuracy or a rate, with its `n`.
- `bootstrap_interval`: a percentile bootstrap for any statistic of a sample (macro
  F1, a loss). Seeded, so a recorded seed repeats the interval exactly.
- `mcnemar_exact`: two models scored on the same items, from the items one got
  right and the other wrong.
- `brier` and `expected_calibration_error`: how well scores match outcomes, and
  `reliability`, the bins a reliability table shows.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import asdict, dataclass
from statistics import NormalDist

CONFIDENCE = 0.95
RESAMPLES = 2000
CALIBRATION_BINS = 10


@dataclass(frozen=True, slots=True)
class Interval:
    """An estimate with its two-sided interval at `confidence`, from `n` observations."""

    estimate: float
    low: float
    high: float
    n: int
    method: str
    confidence: float = CONFIDENCE
    seed: int | None = None  # the bootstrap's, so the interval can be computed again
    resamples: int | None = None

    def as_dict(self, digits: int | None = None) -> dict[str, object]:
        """The interval as JSON-ready values, rounded to `digits` when given."""
        values = {key: value for key, value in asdict(self).items() if value is not None}
        if digits is not None:
            for key in ("estimate", "low", "high"):
                values[key] = round(float(values[key]), digits)
        return values


@dataclass(frozen=True, slots=True)
class McNemar:
    """`b`: items the first model got right and the second wrong; `c`: the reverse."""

    b: int
    c: int
    p_value: float


def _z(confidence: float) -> float:
    if not 0.0 < confidence < 1.0:
        msg = "confidence must be between 0 and 1"
        raise ValueError(msg)
    return NormalDist().inv_cdf(0.5 + confidence / 2)


def wilson_interval(successes: int, n: int, *, confidence: float = CONFIDENCE) -> Interval:
    """The Wilson score interval for `successes` out of `n`. It stays inside [0, 1] and
    holds the observed proportion, also at 0 and at `n` successes."""
    if n <= 0:
        msg = "a proportion needs at least one observation"
        raise ValueError(msg)
    if not 0 <= successes <= n:
        msg = "successes must be between 0 and n"
        raise ValueError(msg)
    z = _z(confidence)
    p = successes / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    # Rounding error must not push a bound past the estimate or out of [0, 1].
    low = max(0.0, min(centre - half, p))
    high = min(1.0, max(centre + half, p))
    return Interval(p, low, high, n, "wilson", confidence)


def _percentile(ordered: Sequence[float], q: float) -> float:
    """The `q` quantile of sorted values, interpolating linearly between neighbours."""
    position = q * (len(ordered) - 1)
    below = math.floor(position)
    above = min(below + 1, len(ordered) - 1)
    return ordered[below] + (ordered[above] - ordered[below]) * (position - below)


def _index(rng: random.Random, size: int) -> int:
    """A uniform index below `size` from the stable `random()` stream."""
    return min(int(rng.random() * size), size - 1)


def bootstrap_draws(size: int, *, seed: int, resamples: int = RESAMPLES) -> Iterator[list[int]]:
    """The items each of `resamples` resamples draws: `size` indices with replacement
    each, from a generator seeded with `seed`. Several statistics of the same items read
    the same draws (a paired comparison does), and `bootstrap_interval` reads these."""
    if size < 1:
        msg = "a bootstrap needs at least one observation"
        raise ValueError(msg)
    if resamples < 1:
        msg = "resamples must be at least 1"
        raise ValueError(msg)
    # `random()` is the one draw Python keeps the same across versions for a seed;
    # `randrange` is not, and an import recomputes these figures exactly.
    rng = random.Random(seed)  # noqa: S311 - a reproducible statistic, not a secret
    for _ in range(resamples):
        yield [_index(rng, size) for _ in range(size)]


def percentile_interval(
    estimate: float,
    values: Iterable[float],
    *,
    n: int,
    seed: int,
    resamples: int,
    confidence: float = CONFIDENCE,
) -> Interval:
    """The percentile interval of a statistic's values over the resamples."""
    _z(confidence)  # validates the confidence level
    ordered = sorted(values)
    tail = (1 - confidence) / 2
    return Interval(
        estimate=estimate,
        low=_percentile(ordered, tail),
        high=_percentile(ordered, 1 - tail),
        n=n,
        method="percentile_bootstrap",
        confidence=confidence,
        seed=seed,
        resamples=resamples,
    )


def bootstrap_interval[T](
    sample: Sequence[T],
    statistic: Callable[[Sequence[T]], float],
    *,
    seed: int,
    resamples: int = RESAMPLES,
    confidence: float = CONFIDENCE,
) -> Interval:
    """The percentile bootstrap interval of `statistic` over `sample`: `resamples` draws
    of `len(sample)` items with replacement, from a generator seeded with `seed`."""
    if not sample:
        msg = "a bootstrap needs at least one observation"
        raise ValueError(msg)
    _z(confidence)  # validates the confidence level
    size = len(sample)
    values = [
        statistic([sample[index] for index in draw])
        for draw in bootstrap_draws(size, seed=seed, resamples=resamples)
    ]
    return percentile_interval(
        statistic(sample),
        values,
        n=size,
        seed=seed,
        resamples=resamples,
        confidence=confidence,
    )


def mcnemar_exact(b: int, c: int) -> McNemar:
    """The exact two-sided McNemar test: under the null hypothesis each of the `b + c`
    discordant items is equally likely to favour either model (binomial, p = 1/2)."""
    if b < 0 or c < 0:
        msg = "discordant counts cannot be negative"
        raise ValueError(msg)
    n = b + c
    if n == 0:
        return McNemar(b, c, 1.0)
    tail = sum(math.comb(n, i) for i in range(min(b, c) + 1))
    return McNemar(b, c, min(1.0, 2 * tail / 2**n))


def mcnemar_from_pairs(first: Sequence[bool], second: Sequence[bool]) -> McNemar:
    """The exact test from each item's correctness under two models, item by item."""
    if len(first) != len(second):
        msg = "both models must be scored on the same items"
        raise ValueError(msg)
    b = sum(1 for one, two in zip(first, second, strict=True) if one and not two)
    c = sum(1 for one, two in zip(first, second, strict=True) if two and not one)
    return mcnemar_exact(b, c)


def _checked_pairs(
    probabilities: Sequence[float], outcomes: Sequence[int | bool]
) -> list[tuple[float, int]]:
    if len(probabilities) != len(outcomes):
        msg = "every probability needs its outcome"
        raise ValueError(msg)
    if not probabilities:
        msg = "at least one prediction is needed"
        raise ValueError(msg)
    pairs = [(float(p), int(y)) for p, y in zip(probabilities, outcomes, strict=True)]
    if any(not 0.0 <= p <= 1.0 for p, _ in pairs):
        msg = "probabilities must be between 0 and 1"
        raise ValueError(msg)
    if any(y not in (0, 1) for _, y in pairs):
        msg = "outcomes must be 0 or 1"
        raise ValueError(msg)
    return pairs


def brier(probabilities: Sequence[float], outcomes: Sequence[int | bool]) -> float:
    """The mean squared difference between each probability and its 0/1 outcome."""
    pairs = _checked_pairs(probabilities, outcomes)
    return sum((p - y) ** 2 for p, y in pairs) / len(pairs)


def expected_calibration_error(
    probabilities: Sequence[float],
    outcomes: Sequence[int | bool],
    *,
    bins: int = CALIBRATION_BINS,
) -> float:
    """The weighted gap between confidence and accuracy over `bins` equal-width bins of
    [0, 1]; a probability of exactly 1 falls in the last bin."""
    if bins < 1:
        msg = "at least one bin is needed"
        raise ValueError(msg)
    pairs = _checked_pairs(probabilities, outcomes)
    grouped: dict[int, list[tuple[float, int]]] = {}
    for p, y in pairs:
        grouped.setdefault(min(int(p * bins), bins - 1), []).append((p, y))
    total = len(pairs)
    return sum(
        len(group)
        / total
        * abs(sum(y for _, y in group) / len(group) - sum(p for p, _ in group) / len(group))
        for group in grouped.values()
    )


@dataclass(frozen=True, slots=True)
class ReliabilityBin:
    """One of `bins` equal-width bins of [0, 1]: how many predictions fell in it, their
    mean, and the share of their outcomes that were 1 (both None when it is empty)."""

    low: float
    high: float
    count: int
    predicted: float | None
    observed: float | None


def reliability(
    probabilities: Sequence[float],
    outcomes: Sequence[int | bool],
    *,
    bins: int = CALIBRATION_BINS,
) -> list[ReliabilityBin]:
    """Every bin of the expected calibration error, in order, empty ones included."""
    if bins < 1:
        msg = "at least one bin is needed"
        raise ValueError(msg)
    pairs = _checked_pairs(probabilities, outcomes)
    grouped: dict[int, list[tuple[float, int]]] = {index: [] for index in range(bins)}
    for p, y in pairs:
        grouped[min(int(p * bins), bins - 1)].append((p, y))
    return [
        ReliabilityBin(
            low=index / bins,
            high=(index + 1) / bins,
            count=len(group),
            predicted=sum(p for p, _ in group) / len(group) if group else None,
            observed=sum(y for _, y in group) / len(group) if group else None,
        )
        for index, group in grouped.items()
    ]

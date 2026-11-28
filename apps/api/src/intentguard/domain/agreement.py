"""Agreement between annotators (ADR-0029), in pure Python: the API process may not
import scikit-learn, and the figures are small enough to compute exactly, with
fractions, and turn into floats at the end.

Every figure carries its `n`, the items it is computed over, and is None where it is
undefined:
- raw agreement: the share of items whose readings all give one label, over the items
  with two readings or more; undefined without such an item.
- Cohen's kappa for each pair of annotators, over the items both labelled:
  (p_o - p_e) / (1 - p_e), where p_o is the observed agreement and p_e the agreement
  expected by chance from each annotator's own label frequencies. Undefined without an
  item, and when p_e is 1: both annotators gave one and the same label to every item,
  so agreement cannot be told from chance (scikit-learn's `cohen_kappa_score` returns
  NaN there). Otherwise it equals `cohen_kappa_score`.
- Krippendorff's alpha for nominal data, over the items with two readings or more:
  1 - (n - 1) * D_o / D_e, where D_o sums the coincidences of different labels within
  items and D_e sums n_c * n_k over pairs of different labels across all pairable
  readings (n of them). Undefined without such an item, and when every reading gives
  one label: there is no variation to measure agreement against. Identical readings
  with some variation give 1.
- The confusion of labels: for each item with two readings or more, the label of its
  first reading (rows) against its second (columns), in the order they were recorded.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations

from intentguard.domain.labels import Label

LABELS: tuple[str, ...] = tuple(label.value for label in Label)


@dataclass(frozen=True, slots=True)
class Rating:
    """One reading: the item, who read it (an id, as text) and the label given."""

    item: str
    annotator: str
    label: str


@dataclass(frozen=True, slots=True)
class Figure:
    value: float | None
    n: int


@dataclass(frozen=True, slots=True)
class PairKappa:
    annotators: tuple[str, str]
    value: float | None
    n: int
    observed: float | None
    expected: float | None


@dataclass(frozen=True, slots=True)
class Confusion:
    labels: tuple[str, ...]
    matrix: tuple[tuple[int, ...], ...]  # rows: the first reading's label; columns: the second's
    n: int


@dataclass(frozen=True, slots=True)
class Agreement:
    items: int  # items with two readings or more
    annotators: int  # people who gave any reading
    raw: Figure
    kappa: tuple[PairKappa, ...]
    alpha: Figure
    confusion: Confusion


def units_of(ratings: Iterable[Rating]) -> dict[str, list[Rating]]:
    """The readings of each item, in the order given (the order they were recorded)."""
    units: dict[str, list[Rating]] = {}
    for rating in ratings:
        units.setdefault(rating.item, []).append(rating)
    return units


def _pairable(units: Mapping[str, Sequence[str]]) -> list[Sequence[str]]:
    return [labels for labels in units.values() if len(labels) >= 2]


def _float(value: Fraction | None) -> float | None:
    return None if value is None else float(value)


def raw_agreement(units: Mapping[str, Sequence[str]]) -> Figure:
    """The share of items with two readings or more whose readings all agree."""
    pairable = _pairable(units)
    if not pairable:
        return Figure(None, 0)
    agreeing = sum(1 for labels in pairable if len(set(labels)) == 1)
    return Figure(float(Fraction(agreeing, len(pairable))), len(pairable))


def cohen_kappa(
    first: Sequence[str], second: Sequence[str], *, annotators: tuple[str, str] = ("", "")
) -> PairKappa:
    """Cohen's kappa of two annotators' labels for the same items, in the same order."""
    if len(first) != len(second):
        msg = "Both annotators' labels must cover the same items"
        raise ValueError(msg)
    n = len(first)
    if n == 0:
        return PairKappa(annotators, None, 0, None, None)
    observed = Fraction(sum(1 for a, b in zip(first, second, strict=True) if a == b), n)
    counts_a, counts_b = Counter(first), Counter(second)
    expected = sum(
        (Fraction(counts_a[label] * counts_b[label], n * n) for label in counts_a), Fraction(0)
    )
    value = None if expected == 1 else (observed - expected) / (1 - expected)
    return PairKappa(annotators, _float(value), n, float(observed), float(expected))


def kappa_by_pair(units: Mapping[str, Sequence[Rating]]) -> tuple[PairKappa, ...]:
    """Cohen's kappa for every pair of annotators who labelled an item in common, over
    the items both labelled; pairs in the order of their annotators' ids."""
    labels: dict[tuple[str, str], tuple[list[str], list[str]]] = defaultdict(lambda: ([], []))
    for readings in units.values():
        for one, other in combinations(readings, 2):
            if one.annotator == other.annotator:
                continue
            low, high = sorted((one, other), key=lambda reading: reading.annotator)
            pair = labels[(low.annotator, high.annotator)]
            pair[0].append(low.label)
            pair[1].append(high.label)
    return tuple(
        cohen_kappa(first, second, annotators=pair)
        for pair, (first, second) in sorted(labels.items())
    )


def krippendorff_alpha(units: Mapping[str, Sequence[str]]) -> Figure:
    """Krippendorff's alpha for nominal labels, over the items with two readings or more."""
    pairable = _pairable(units)
    if not pairable:
        return Figure(None, 0)
    coincidences: dict[tuple[str, str], Fraction] = defaultdict(Fraction)
    for values in pairable:
        weight = Fraction(1, len(values) - 1)
        for i, c in enumerate(values):
            for j, k in enumerate(values):
                if i != j:
                    coincidences[(c, k)] += weight
    totals: dict[str, Fraction] = defaultdict(Fraction)
    for (c, _), count in coincidences.items():
        totals[c] += count
    n = sum(totals.values(), Fraction(0))
    disagreeing = sum((v for (c, k), v in coincidences.items() if c != k), Fraction(0))
    by_chance = sum((totals[c] * totals[k] for c in totals for k in totals if c != k), Fraction(0))
    if by_chance == 0:
        return Figure(None, len(pairable))
    return Figure(float(1 - (n - 1) * disagreeing / by_chance), len(pairable))


def confusion(units: Mapping[str, Sequence[str]], labels: Sequence[str] = LABELS) -> Confusion:
    """The first reading's label against the second's, for each item with two or more."""
    index = {label: position for position, label in enumerate(labels)}
    matrix = [[0] * len(labels) for _ in labels]
    pairable = _pairable(units)
    for values in pairable:
        matrix[index[values[0]]][index[values[1]]] += 1
    return Confusion(tuple(labels), tuple(tuple(row) for row in matrix), len(pairable))


def agreement(ratings: Sequence[Rating]) -> Agreement:
    """Every figure over `ratings`, given in the order they were recorded."""
    units = units_of(ratings)
    labels = {item: [r.label for r in readings] for item, readings in units.items()}
    return Agreement(
        items=len(_pairable(labels)),
        annotators=len({rating.annotator for rating in ratings}),
        raw=raw_agreement(labels),
        kappa=kappa_by_pair(units),
        alpha=krippendorff_alpha(labels),
        confusion=confusion(labels),
    )

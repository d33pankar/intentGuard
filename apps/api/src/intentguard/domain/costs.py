"""Cost-sensitive thresholds (ADR-0033), pure: what a policy's decisions cost, and the
threshold or band a set of scored items chooses.

- A false stop is a gold INTERESTED item decided stop; a false continue is a gold
  DISENGAGED item decided continue. These are the published metrics' definitions
  (`scoring.benchmark`).
- The loss of a set of decided items is `C_FS * N_FS + C_FC * N_FC + C_R * N_review`,
  divided by the number of items.
- Every item is decided by `domain.decisions.engine_decision`, as the engine decides one
  assessment: a model-judged item by the band on its score, a guard's item with the
  guard's own label (an opt-out stops, a bare reply goes to review). A guard's decision
  is therefore the same under every threshold, and the items a guard decided are
  counted apart (`Tally.guarded`).
- `select_threshold` searches the two-way policies (`review_low = threshold =
  review_high`) at 0, 1 and the midpoints between neighbouring distinct scores of the
  model-judged items (a guard's score moves nothing), for the least loss
  (`expected_loss`) or the most correct decisions (`accuracy`: INTERESTED continued,
  DISENGAGED stopped, UNCERTAIN reviewed). A tie goes to the candidate nearest 0.5, then
  to the lower one. The tie rule is fixed here, before any data is seen.
- `select_band` runs the same search over the `(review_low, review_high)` pairs of those
  candidates (`review_low <= review_high`, so the two-way policies are among them) for
  the three-way policy. `Search` sweeps them with prefix sums, O(candidates) per costs
  and objective, and refuses more than `MAX_CANDIDATES` candidates. Its threshold is
  `review_high`: an INTERESTED label is at or over `review_high`, so a threshold inside
  the band decides nothing. A tie goes to the pair
  nearest 0.5 (the sum of both distances), then to the lower `review_low`, then the
  lower `review_high`.
- `analytic_threshold` is `C_FC / (C_FS + C_FC)`: on calibrated scores, the threshold
  at which continuing and stopping cost the same. A comparison, not an engine feature.

Costs, scores and candidates are compared exactly, as `fractions.Fraction` of their
decimal digits (`repr`), so three reviews at 0.1 tie with one false continue at 0.3, as
they do on paper, and two candidates the same distance from 0.5 tie.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from itertools import pairwise

from intentguard.domain.decisions import Decision, PolicyParams, engine_decision, label_for_score
from intentguard.domain.labels import Label

HALF = Fraction(1, 2)
STOP_OR_CONTINUE: frozenset[Label] = frozenset({Label.INTERESTED, Label.DISENGAGED})


class Objective(StrEnum):
    EXPECTED_LOSS = "expected_loss"
    ACCURACY = "accuracy"


class Outcome(StrEnum):
    STOP = "stop"
    CONTINUE = "continue"
    REVIEW = "review"


# The decision each gold label calls for: what `accuracy` counts as correct.
RIGHT: dict[Label, Outcome] = {
    Label.INTERESTED: Outcome.CONTINUE,
    Label.DISENGAGED: Outcome.STOP,
    Label.UNCERTAIN: Outcome.REVIEW,
}


def exact(value: float) -> Fraction:
    """A finite number as the fraction its decimal digits say: `0.1` is 1/10."""
    if isinstance(value, bool) or not math.isfinite(value):
        msg = "expected a finite number"
        raise ValueError(msg)
    return Fraction(repr(float(value)))


@dataclass(frozen=True, slots=True)
class Costs:
    """What a false stop, a false continue and a review cost: finite, never negative."""

    false_stop: float
    false_continue: float
    review: float = 0.0

    def __post_init__(self) -> None:
        for value in (self.false_stop, self.false_continue, self.review):
            if isinstance(value, bool) or not math.isfinite(value) or value < 0:
                msg = "a cost is a finite number of 0 or more"
                raise ValueError(msg)

    def exact(self) -> tuple[Fraction, Fraction, Fraction]:
        return exact(self.false_stop), exact(self.false_continue), exact(self.review)


@dataclass(frozen=True, slots=True)
class Item:
    """One scored item: its gold label and the score the band reads. `guard_label` is the
    label a guard set (None: the model judged it); `opt_out` marks the opt-out guard."""

    gold: Label
    score: float
    guard_label: Label | None = None
    opt_out: bool = False

    def __post_init__(self) -> None:
        if not math.isfinite(self.score) or not 0.0 <= self.score <= 1.0:
            msg = "a score is a finite number in [0, 1]"
            raise ValueError(msg)
        if self.opt_out and self.guard_label is None:
            msg = "an opt-out is a guard's decision"
            raise ValueError(msg)

    @property
    def guarded(self) -> bool:
        return self.guard_label is not None


def decide(item: Item, params: PolicyParams) -> Decision:
    """The engine's decision on the item under `params` (`engine_decision`): a guard's
    label as the guard set it, a model's through the band on its score."""
    label = (
        item.guard_label if item.guard_label is not None else label_for_score(item.score, params)
    )
    return engine_decision(label, item.score, params, opt_out=item.opt_out)


def outcome_of(decision: Decision) -> Outcome:
    if decision.to_stop is None:
        return Outcome.REVIEW
    return Outcome.STOP if decision.to_stop else Outcome.CONTINUE


def two_way(threshold: float) -> PolicyParams:
    """The policy with no review band: continue at or over `threshold`, else stop."""
    return PolicyParams(threshold=threshold, review_low=threshold, review_high=threshold)


def three_way(review_low: float, review_high: float) -> PolicyParams:
    """Stop under `review_low`, review in `[review_low, review_high)`, continue at or over
    `review_high`; the threshold sits at `review_high`, where it decides nothing apart."""
    return PolicyParams(threshold=review_high, review_low=review_low, review_high=review_high)


@dataclass(frozen=True, slots=True)
class Guarded:
    """What the items a guard decided came to: the same under every threshold."""

    n: int = 0
    false_stop: int = 0
    false_continue: int = 0
    review: int = 0


@dataclass(frozen=True, slots=True)
class Tally:
    """A policy's decisions on a set of items. `forced` counts the gold-UNCERTAIN items
    it decided (stop or continue) instead of sending them to review."""

    n: int
    false_stop: int
    false_continue: int
    review: int
    correct: int
    forced: int
    guarded: Guarded

    def loss_total(self, costs: Costs) -> Fraction:
        """`C_FS * N_FS + C_FC * N_FC + C_R * N_review`, exactly."""
        fs, fc, review = costs.exact()
        return fs * self.false_stop + fc * self.false_continue + review * self.review

    def loss(self, costs: Costs) -> Fraction:
        """The normalized loss: the total over the number of items."""
        if self.n == 0:
            msg = "a loss needs at least one item"
            raise ValueError(msg)
        return self.loss_total(costs) / self.n


def _cost(gold: Label, outcome: Outcome, costs: tuple[Fraction, Fraction, Fraction]) -> Fraction:
    fs, fc, review = costs
    if outcome == Outcome.REVIEW:
        return review
    if gold == Label.INTERESTED and outcome == Outcome.STOP:
        return fs
    if gold == Label.DISENGAGED and outcome == Outcome.CONTINUE:
        return fc
    return Fraction(0)


def cost_of(gold: Label, outcome: Outcome, costs: Costs) -> Fraction:
    """What one decision `outcome` on an item of gold label `gold` costs, exactly: a
    review its review cost, a false stop or a false continue theirs, anything else 0."""
    return _cost(gold, outcome, costs.exact())


def item_costs(items: Sequence[Item], params: PolicyParams, costs: Costs) -> list[Fraction]:
    """What each item's decision costs under `params`, in the items' order: their mean is
    the loss."""
    exact_costs = costs.exact()
    return [_cost(item.gold, outcome_of(decide(item, params)), exact_costs) for item in items]


# Items that decide alike: same score, guard and opt-out. A search decides each group
# once per candidate and counts its gold labels.
type _Key = tuple[float, Label | None, bool]
type _Groups = list[tuple[Item, Counter[Label]]]


def _groups(items: Iterable[Item]) -> _Groups:
    found: dict[_Key, tuple[Item, Counter[Label]]] = {}
    for item in items:
        key = (item.score, item.guard_label, item.opt_out)
        if key not in found:
            found[key] = (item, Counter())
        found[key][1][item.gold] += 1
    return list(found.values())


def _tally(groups: _Groups, params: PolicyParams) -> Tally:
    n = fs = fc = review = correct = forced = 0
    g_n = g_fs = g_fc = g_review = 0
    for item, golds in groups:
        outcome = outcome_of(decide(item, params))
        count = sum(golds.values())
        stops_interested = golds[Label.INTERESTED] if outcome == Outcome.STOP else 0
        continues_disengaged = golds[Label.DISENGAGED] if outcome == Outcome.CONTINUE else 0
        reviewed = count if outcome == Outcome.REVIEW else 0
        n += count
        fs += stops_interested
        fc += continues_disengaged
        review += reviewed
        correct += sum(c for gold, c in golds.items() if RIGHT[gold] == outcome)
        forced += 0 if outcome == Outcome.REVIEW else golds[Label.UNCERTAIN]
        if item.guarded:
            g_n, g_fs = g_n + count, g_fs + stops_interested
            g_fc, g_review = g_fc + continues_disengaged, g_review + reviewed
    return Tally(n, fs, fc, review, correct, forced, Guarded(g_n, g_fs, g_fc, g_review))


def tally(items: Iterable[Item], params: PolicyParams) -> Tally:
    """The decisions `params` makes on `items`, counted."""
    return _tally(_groups(items), params)


def candidates(items: Iterable[Item]) -> tuple[Fraction, ...]:
    """0, 1 and the midpoints between neighbouring distinct scores of the model-judged
    items, in order, exactly."""
    scores = sorted({exact(item.score) for item in items if not item.guarded})
    midpoints = ((low + high) / 2 for low, high in pairwise(scores))
    return tuple(sorted({Fraction(0), Fraction(1), *midpoints}))


# 0, 1 and the midpoints of 10,000 distinct model-judged scores: more than any split this
# project holds; a search refuses more (`TooManyCandidatesError`) instead of running long.
MAX_CANDIDATES = 10_001


class TooManyCandidatesError(ValueError):
    """More candidate thresholds than a search takes (`MAX_CANDIDATES`)."""


@dataclass(frozen=True, slots=True)
class Choice:
    """The policy a search chose, its decisions, and how many candidates tied with it on
    the objective (itself included)."""

    params: PolicyParams
    tally: Tally
    tied: int


def _value(
    golds: Counter[Label],
    outcome: Outcome | None,
    costs: tuple[Fraction, ...],
    objective: Objective,
) -> Fraction:
    """What a group of items adds to the objective when decided `outcome` (None: a place
    the group can never take, which no candidate sums)."""
    if outcome is None:
        return Fraction(0)
    if objective == Objective.EXPECTED_LOSS:
        fs, fc, review = costs
        return sum(
            (count * _cost(gold, outcome, (fs, fc, review)) for gold, count in golds.items()),
            Fraction(0),
        )
    return Fraction(-sum(count for gold, count in golds.items() if RIGHT[gold] == outcome))


class Search:
    """The searches over one set of items, for any costs and objective.

    The model-judged items are grouped by score, in order; a candidate splits them into
    those under it and those at or over it (`bisect`). Each group's decision in each place
    a policy can put it (under `review_low`, inside the band, at or over `review_high`)
    is the engine's (`decide`, under a candidate policy that puts it there), and a
    guard's item decides the same under every policy. A band's value is then a sum of
    prefix sums, separable in its two bounds, so each search costs O(candidates) per
    costs and objective, and no list of candidate policies is kept. The value is the
    total (`Tally.loss_total`, or minus the correct decisions): the items are the same
    for every candidate. Ties are broken exactly, as the module says."""

    def __init__(self, items: Sequence[Item]) -> None:
        self.items = list(items)
        self.points = candidates(self.items)
        if len(self.points) > MAX_CANDIDATES:
            msg = (
                f"{len(self.points)} candidate thresholds: a search takes at most "
                f"{MAX_CANDIDATES} (that many distinct model-judged scores less one)"
            )
            raise TooManyCandidatesError(msg)
        groups = _groups(self.items)
        self._guards = [(item, golds) for item, golds in groups if item.guarded]
        judged = sorted(
            ((item, golds) for item, golds in groups if not item.guarded),
            key=lambda group: exact(group[0].score),
        )
        scores = [exact(item.score) for item, _ in judged]
        self._cuts = [bisect_left(scores, point) for point in self.points]
        self._judged = [(golds, self._places(item, exact(item.score))) for item, golds in judged]
        self._distance = [abs(point - HALF) for point in self.points]

    def _places(self, item: Item, score: Fraction) -> tuple[Outcome | None, ...]:
        """The engine's decision on `item` under, inside and over a band."""
        above = bisect_right(self.points, score)  # the first candidate over its score
        over = outcome_of(decide(item, two_way(0.0)))
        if above == len(self.points):  # a score of 1: never under a candidate
            return None, None, over
        high = float(self.points[above])
        under = outcome_of(decide(item, two_way(high)))
        inside = outcome_of(decide(item, three_way(0.0, high)))
        return under, inside, over

    def _bounds(self, costs: Costs, objective: Objective) -> tuple[list[Fraction], list[Fraction]]:
        """Per candidate, what it adds as `review_low` (`low`) and as `review_high`
        (`high`): a band's value is `low[i] + high[k] + constant`, the constant left out."""
        exact_costs = costs.exact()
        prefix: list[list[Fraction]] = [[Fraction(0)], [Fraction(0)], [Fraction(0)]]
        for golds, places in self._judged:
            for place, sums in zip(places, prefix, strict=True):
                sums.append(sums[-1] + _value(golds, place, exact_costs, objective))
        under, inside, over = prefix
        low = [under[cut] - inside[cut] for cut in self._cuts]
        high = [inside[cut] - over[cut] for cut in self._cuts]
        return low, high

    def _choice(self, params: PolicyParams, tied: int) -> Choice:
        return Choice(params, tally(self.items, params), tied)

    def threshold(self, costs: Costs, objective: Objective) -> Choice:
        """The two-way policy with the least value; a tie goes to the threshold nearest
        0.5, then to the lower one."""
        low, high = self._bounds(costs, Objective(objective))
        values = [a + b for a, b in zip(low, high, strict=True)]
        best = min(
            range(len(self.points)),
            key=lambda i: (values[i], self._distance[i], self.points[i]),
        )
        tied = sum(1 for value in values if value == values[best])
        return self._choice(two_way(float(self.points[best])), tied)

    def band(self, costs: Costs, objective: Objective) -> Choice:
        """The three-way policy with the least value over every `(review_low,
        review_high)` pair, `review_low <= review_high`; a tie goes to the pair with the
        least sum of distances to 0.5, then the lower `review_low`, then the lower
        `review_high`. For a fixed `review_low` that order is the order of `(high value,
        distance, review_high)`, so a sweep from the top keeps the best upper bound."""
        low, high = self._bounds(costs, Objective(objective))
        points, distance = self.points, self._distance
        best_key: tuple[Fraction, ...] | None = None
        pair = (0, 0)
        upper: tuple[Fraction, Fraction, Fraction, int] | None = None
        for i in reversed(range(len(points))):
            here = (high[i], distance[i], points[i], i)
            if upper is None or here[:3] < upper[:3]:
                upper = here
            key = (low[i] + upper[0], distance[i] + upper[1], points[i], upper[2])
            if best_key is None or key < best_key:
                best_key, pair = key, (i, upper[3])
        assert best_key is not None  # noqa: S101 - 0 and 1 are always candidates
        least = best_key[0]
        seen: Counter[Fraction] = Counter()
        tied = 0
        for i in reversed(range(len(points))):
            seen[high[i]] += 1
            tied += seen[least - low[i]]
        lower, upper_index = pair
        return self._choice(three_way(float(points[lower]), float(points[upper_index])), tied)


def select_threshold(items: Sequence[Item], costs: Costs, objective: Objective) -> Choice:
    """The two-way policy with the least loss, or the most correct decisions, on
    `items`; a tie goes to the threshold nearest 0.5, then to the lower one."""
    return Search(items).threshold(costs, objective)


def select_band(items: Sequence[Item], costs: Costs, objective: Objective) -> Choice:
    """The three-way policy with the least loss, or the most correct decisions, on
    `items`; a tie goes to the band nearest 0.5, then to the lower bounds."""
    return Search(items).band(costs, objective)


def analytic_threshold(costs: Costs) -> float:
    """`C_FC / (C_FS + C_FC)`: where continuing an item with calibrated score `p`
    (`(1 - p) * C_FC`) and stopping it (`p * C_FS`) cost the same."""
    fs, fc, _ = costs.exact()
    if fs + fc == 0:
        msg = "the analytic threshold needs a false stop or a false continue to cost something"
        raise ValueError(msg)
    return float(fc / (fs + fc))


def is_stop_or_continue(label: Label) -> bool:
    return label in STOP_OR_CONTINUE


@dataclass(frozen=True, slots=True)
class PolicyChoice:
    """A threshold or band a run chose, with the costs it was chosen for and the score it
    reads (`raw` or `calibrated`): what a policy version taken from that run carries."""

    params: PolicyParams
    costs: Costs
    score_kind: str


TOLERANCE = 1e-9  # a number read back from JSON is the number written; this is slack


def _close(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=0.0, abs_tol=TOLERANCE)


def holds(
    choices: Iterable[PolicyChoice], params: PolicyParams, costs: Costs, score_kind: str
) -> bool:
    """Whether one of `choices` is this threshold, band, costs and score kind."""
    wanted = (
        params.threshold,
        params.review_low,
        params.review_high,
        costs.false_stop,
        costs.false_continue,
        costs.review,
    )
    for choice in choices:
        have = (
            choice.params.threshold,
            choice.params.review_low,
            choice.params.review_high,
            choice.costs.false_stop,
            choice.costs.false_continue,
            choice.costs.review,
        )
        if choice.score_kind == score_kind and all(
            _close(a, b) for a, b in zip(have, wanted, strict=True)
        ):
            return True
    return False

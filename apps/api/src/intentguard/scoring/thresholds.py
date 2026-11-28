"""The threshold block of a `threshold` run (ADR-0033): from a scored split's rows, the
threshold and band each cost ratio and objective choose (on val), or what the frozen
choices do (on test), with the figures a report cites. Pure Python over
`domain.costs`, `scoring.calibration` and `scoring.stats`, so a run recorded now and the
same run imported from its export compute the same block, and an import compares them.

- The rows' scores are read as the run's model gives them: calibrated (`calibration`
  given: `scoring.calibration` applied to every model-judged score, rounded to six
  digits, so the block is the same number on every machine), or raw. A guard's score is
  a rule's and is never calibrated (ADR-0012): the guard's label decides its item under
  every policy.
- The choices are judged on the items whose gold label is INTERESTED or DISENGAGED (the
  primary analysis); `uncertain` counts the gold-UNCERTAIN items each policy forced to a
  decision. A split with no stop-or-continue item is refused.
- Per cost ratio `C_FS : C_FC` (`C_FC` = 1): the two-way policy (`two_way`, no review
  cost) and, per review cost, the three-way band (`three_way`), each chosen by every
  objective; with calibrated scores, the analytic threshold `C_FC / (C_FS + C_FC)`
  (`analytic`) is one more row, a comparison only.
- Each choice carries its figures: the normalized loss with a seeded percentile
  bootstrap, the false stops, false continues and reviews with Wilson intervals of their
  rates, what the guards decided, and the gold-UNCERTAIN items forced.
- On test, `comparisons` pairs each loss-chosen (and analytic) policy with the
  accuracy-chosen one of the same costs: the paired difference in loss (`chosen_by`
  minus `against`) with a bootstrap interval over the items, and the verdict:
  `supported` when it is below zero and the interval excludes zero, `not_supported`
  when above and the interval excludes zero, `inconclusive` otherwise, read from the
  bounds as stored (rounded to four places), so a bound stored as 0.0 is inconclusive.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from intentguard.domain.costs import (
    Choice,
    Costs,
    Item,
    Objective,
    PolicyChoice,
    Search,
    Tally,
    TooManyCandidatesError,
    analytic_threshold,
    is_stop_or_continue,
    item_costs,
    tally,
    two_way,
)
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.labels import Label
from intentguard.scoring.benchmark import Row
from intentguard.scoring.calibration import (
    CALIBRATED,
    RAW,
    CalibrationError,
    calibrated,
    from_params,
)
from intentguard.scoring.pipeline import GUARD_OPT_OUT
from intentguard.scoring.stats import (
    RESAMPLES,
    Interval,
    bootstrap_draws,
    percentile_interval,
    wilson_interval,
)

SCORE_DIGITS = 6
DIGITS = 4
SELECTION_STAGE = "selection"
TEST_STAGE = "test"
TWO_WAY = "two_way"
THREE_WAY = "three_way"
ANALYTIC = "analytic"
FALSE_CONTINUE_COST = 1.0  # a cost ratio is C_FS : C_FC with C_FC fixed at 1
MAX_COST_RATIOS = 20  # the bounds of a `[thresholds]` config, held to an export too
MAX_REVIEW_COSTS = 20
SUPPORTED = "supported"
NOT_SUPPORTED = "not_supported"
INCONCLUSIVE = "inconclusive"
# What identifies a choice: the policy it sets and the costs it was chosen for.
IDENTITY_KEYS = (
    "policy",
    "cost_ratio",
    "costs",
    "objective",
    "threshold",
    "review_low",
    "review_high",
)


class ThresholdError(ValueError):
    """Rows or recorded values a threshold block cannot be computed from."""


@dataclass(frozen=True, slots=True)
class Settings:
    """What a `threshold` config asks for (`[thresholds]`)."""

    cost_ratios: tuple[float, ...]
    review_costs: tuple[float, ...]
    objectives: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "cost_ratios": list(self.cost_ratios),
            "review_costs": list(self.review_costs),
            "objectives": list(self.objectives),
        }


def settings_of(value: object) -> Settings:
    """The settings a block or a config records, checked and bounded as the config model
    bounds them (`MAX_COST_RATIOS`, `MAX_REVIEW_COSTS`, distinct values)."""
    if not isinstance(value, Mapping) or set(value) != {
        "cost_ratios",
        "review_costs",
        "objectives",
    }:
        raise ThresholdError("the thresholds' settings are cost_ratios, review_costs, objectives")
    lists = [value["cost_ratios"], value["review_costs"], value["objectives"]]
    if (
        not all(isinstance(entries, list) for entries in lists)
        or len(lists[0]) > MAX_COST_RATIOS
        or len(lists[1]) > MAX_REVIEW_COSTS
        or len(lists[2]) > len(Objective)
        or any(len(set(map(str, entries))) != len(entries) for entries in lists)
    ):
        raise ThresholdError(
            f"the thresholds' settings are lists of distinct values: at most {MAX_COST_RATIOS} "
            f"cost ratios, {MAX_REVIEW_COSTS} review costs and {len(Objective)} objectives"
        )
    try:
        ratios = tuple(float(v) for v in value["cost_ratios"])
        reviews = tuple(float(v) for v in value["review_costs"])
        objectives = tuple(str(Objective(v)) for v in value["objectives"])
        for ratio in ratios:
            Costs(ratio, FALSE_CONTINUE_COST)
        for review in reviews:
            Costs(1.0, FALSE_CONTINUE_COST, review)
    except (TypeError, ValueError) as exc:
        raise ThresholdError(f"the thresholds' settings do not validate ({exc})") from None
    if not ratios or not objectives:
        raise ThresholdError("the thresholds name at least one cost ratio and one objective")
    return Settings(ratios, reviews, objectives)


def calibration_used(value: object) -> dict[str, Any] | None:
    """A recorded calibration (`{"method", "params"}`, or None for raw scores), checked
    with the code that applies it."""
    if value is None:
        return None
    if not isinstance(value, Mapping) or set(value) != {"method", "params"}:
        raise ThresholdError("a calibration used is its method and params")
    try:
        from_params(str(value["method"]), value["params"])
    except CalibrationError as exc:
        raise ThresholdError(f"the calibration used is not one ({exc})") from None
    return {"method": value["method"], "params": value["params"]}


def items_of(rows: Sequence[Row], calibration: Mapping[str, Any] | None) -> list[Item]:
    """Each row as an item the cost rules decide: its gold label, the score the band
    reads (calibrated when a calibration is given, a guard's never), and the guard's
    label when a guard decided it."""
    fitted = (
        None if calibration is None else from_params(calibration["method"], calibration["params"])
    )
    items = []
    for row in rows:
        score = row.score
        if row.guard is None and fitted is not None:
            score = round(calibrated(fitted, score), SCORE_DIGITS)
        items.append(
            Item(
                gold=Label(row.expected),
                score=score,
                guard_label=None if row.guard is None else Label(row.predicted),
                opt_out=row.guard == GUARD_OPT_OUT,
            )
        )
    return items


def _rate(count: int, n: int) -> dict[str, object] | None:
    return wilson_interval(count, n).as_dict(DIGITS) if n else None


def _resampled(n: int, vectors: Sequence[Sequence[Fraction]], seed: int) -> list[list[float]]:
    """Per vector of per-item values (a policy's costs, or a paired difference), its mean
    over each bootstrap resample of the `n` items, every vector over the same draws
    (`stats.bootstrap_draws`). Items whose values agree in every vector are counted
    together, so a resample costs its draws plus one sum per vector over those types."""
    types: dict[tuple[float, ...], int] = {}
    kind_of = [types.setdefault(tuple(float(v[i]) for v in vectors), len(types)) for i in range(n)]
    weights = list(types)
    means: list[list[float]] = [[] for _ in vectors]
    for draw in bootstrap_draws(n, seed=seed, resamples=RESAMPLES):
        counts = [0] * len(weights)
        for index in draw:
            counts[kind_of[index]] += 1
        drawn = [(weights[kind], count) for kind, count in enumerate(counts) if count]
        for position, sums in enumerate(means):
            sums.append(sum(count * values[position] for values, count in drawn) / n)
    return means


def _interval(estimate: Fraction, values: Sequence[float], n: int, seed: int) -> Interval:
    """An exact estimate with its percentile bootstrap interval."""
    return percentile_interval(float(estimate), values, n=n, seed=seed, resamples=RESAMPLES)


def _figures(
    judged: Sequence[Item],
    uncertain: Sequence[Item],
    params: PolicyParams,
    costs: Costs,
    loss: Interval,
) -> dict[str, object]:
    """A policy's figures over the stop-or-continue items, its loss's interval given,
    and the gold-UNCERTAIN items it forced to a decision."""
    result: Tally = tally(judged, params)
    interested = sum(1 for item in judged if item.gold == Label.INTERESTED)
    disengaged = sum(1 for item in judged if item.gold == Label.DISENGAGED)
    forced = tally(uncertain, params)
    return {
        "n": result.n,
        "loss": loss.as_dict(DIGITS),
        "false_stop": result.false_stop,
        "false_continue": result.false_continue,
        "review": result.review,
        "correct": result.correct,
        "false_stop_rate": _rate(result.false_stop, interested),
        "false_continue_rate": _rate(result.false_continue, disengaged),
        "review_rate": _rate(result.review, result.n),
        "accuracy": _rate(result.correct, result.n),
        "guard_decided": {
            "n": result.guarded.n,
            "false_stop": result.guarded.false_stop,
            "false_continue": result.guarded.false_continue,
            "review": result.guarded.review,
        },
        "uncertain": {"n": forced.n, "forced": forced.forced, "review": forced.review},
    }


def _attach(
    judged: Sequence[Item],
    uncertain: Sequence[Item],
    choices: Sequence[dict[str, Any]],
    seed: int,
    *,
    compare: bool,
) -> list[dict[str, object]]:
    """Each choice's figures, written into it, and with `compare` the paired comparisons:
    every loss interval and every paired difference from the same bootstrap draws."""
    costs = [item_costs(judged, _params(choice), _choice_costs(choice)) for choice in choices]
    pairs = _pairs(choices) if compare else []
    differences = [
        [a - b for a, b in zip(costs[mine], costs[theirs], strict=True)] for mine, theirs in pairs
    ]
    n = len(judged)
    means = _resampled(n, [*costs, *differences], seed)
    for position, choice in enumerate(choices):
        loss = _interval(sum(costs[position], Fraction(0)) / n, means[position], n, seed)
        choice["figures"] = _figures(
            judged, uncertain, _params(choice), _choice_costs(choice), loss
        )
    found: list[dict[str, object]] = []
    for offset, (mine, _) in enumerate(pairs):
        choice = choices[mine]
        stored = _interval(
            sum(differences[offset], Fraction(0)) / n, means[len(choices) + offset], n, seed
        ).as_dict(DIGITS)
        found.append(
            {
                "policy": THREE_WAY if choice["policy"] == THREE_WAY else TWO_WAY,
                "cost_ratio": choice["cost_ratio"],
                "review_cost": _choice_costs(choice).review,
                "chosen_by": ANALYTIC if choice["policy"] == ANALYTIC else choice["objective"],
                "against": Objective.ACCURACY.value,
                "difference": stored,
                "verdict": verdict(stored),
            }
        )
    return found


def _split(items: Sequence[Item]) -> tuple[list[Item], list[Item]]:
    judged = [item for item in items if is_stop_or_continue(item.gold)]
    if not judged:
        raise ThresholdError("the split holds no stop-or-continue item to choose a threshold on")
    return judged, [item for item in items if not is_stop_or_continue(item.gold)]


def _counts(items: Sequence[Item], judged: Sequence[Item]) -> dict[str, int]:
    return {
        "items": len(items),
        "stop_or_continue": len(judged),
        "interested": sum(1 for item in judged if item.gold == Label.INTERESTED),
        "disengaged": sum(1 for item in judged if item.gold == Label.DISENGAGED),
        "uncertain": len(items) - len(judged),
        "guard_decided": sum(1 for item in judged if item.guarded),
    }


def _costs(ratio: float, review: float = 0.0) -> Costs:
    return Costs(false_stop=ratio, false_continue=FALSE_CONTINUE_COST, review=review)


def _choice(
    policy: str,
    *,
    ratio: float,
    costs: Costs,
    objective: str | None,
    params: PolicyParams,
    tied: int | None,
) -> dict[str, object]:
    return {
        "policy": policy,
        "cost_ratio": ratio,
        "costs": {
            "false_stop": costs.false_stop,
            "false_continue": costs.false_continue,
            "review": costs.review,
        },
        "objective": objective,
        "threshold": params.threshold,
        "review_low": params.review_low,
        "review_high": params.review_high,
        "tied": tied,
    }


def _search(judged: Sequence[Item]) -> Search:
    try:
        return Search(judged)
    except TooManyCandidatesError as exc:
        raise ThresholdError(str(exc)) from None


def _chosen(
    settings: Settings, judged: Sequence[Item], score_kind: str
) -> tuple[list[dict[str, Any]], int]:
    """Every choice, in a fixed order: per cost ratio, the two-way policies by objective,
    then each review cost's bands by objective, then the analytic row."""
    search = _search(judged)
    found: list[dict[str, Any]] = []
    for ratio in settings.cost_ratios:
        costs = _costs(ratio)
        for objective in settings.objectives:
            picked: Choice = search.threshold(costs, Objective(objective))
            found.append(
                _choice(
                    TWO_WAY,
                    ratio=ratio,
                    costs=costs,
                    objective=objective,
                    params=picked.params,
                    tied=picked.tied,
                )
            )
        for review in settings.review_costs:
            banded = _costs(ratio, review)
            for objective in settings.objectives:
                picked = search.band(banded, Objective(objective))
                found.append(
                    _choice(
                        THREE_WAY,
                        ratio=ratio,
                        costs=banded,
                        objective=objective,
                        params=picked.params,
                        tied=picked.tied,
                    )
                )
        if score_kind == CALIBRATED:
            params = two_way(analytic_threshold(costs))
            found.append(
                _choice(
                    ANALYTIC, ratio=ratio, costs=costs, objective=None, params=params, tied=None
                )
            )
    return found, len(search.points)


def _params(choice: Mapping[str, Any]) -> PolicyParams:
    return PolicyParams(
        threshold=float(choice["threshold"]),
        review_low=float(choice["review_low"]),
        review_high=float(choice["review_high"]),
    )


def _choice_costs(choice: Mapping[str, Any]) -> Costs:
    costs = choice["costs"]
    return Costs(float(costs["false_stop"]), float(costs["false_continue"]), float(costs["review"]))


def selection_block(
    rows: Sequence[Row],
    settings: Settings,
    calibration: Mapping[str, Any] | None,
    *,
    seed: int,
) -> dict[str, object]:
    """What a selection run chooses on its (val) rows, with each choice's figures."""
    used = calibration_used(calibration)
    score_kind = RAW if used is None else CALIBRATED
    items = items_of(rows, used)
    judged, uncertain = _split(items)
    choices, points = _chosen(settings, judged, score_kind)
    _attach(judged, uncertain, choices, seed, compare=False)
    return {
        "stage": SELECTION_STAGE,
        "settings": settings.as_dict(),
        "seed": seed,
        "resamples": RESAMPLES,
        "score_kind": score_kind,
        "calibration": used,
        "counts": _counts(items, judged),
        "candidates": {"thresholds": points, "bands": points * (points + 1) // 2},
        "choices": choices,
        "comparisons": [],
    }


def identity(choice: Mapping[str, Any]) -> dict[str, Any]:
    """A choice without its figures: the policy and the costs it was chosen for."""
    return {key: choice[key] for key in IDENTITY_KEYS}


def _frozen(
    selection: Mapping[str, Any],
) -> tuple[Settings, dict[str, Any] | None, list[dict[str, Any]]]:
    if selection.get("stage") != SELECTION_STAGE:
        raise ThresholdError("a test block freezes the choices of a selection block")
    choices = selection.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ThresholdError("the selection block holds no choice")
    try:
        frozen = [identity(choice) for choice in choices]
        for choice in frozen:
            _params(choice)
            _choice_costs(choice)
    except (KeyError, TypeError, ValueError) as exc:
        raise ThresholdError(f"a choice of the selection block does not validate ({exc})") from None
    return (
        settings_of(selection.get("settings")),
        calibration_used(selection.get("calibration")),
        frozen,
    )


def verdict(difference: Mapping[str, Any]) -> str:
    """H2's verdict on a paired difference in loss, read from the figures as they are
    stored (rounded to `DIGITS`), so no block can contradict its verdict: `supported` when
    the difference is below zero and its interval's upper bound too, `not_supported` when
    the difference and the lower bound are above zero, `inconclusive` otherwise (a bound
    that rounds to zero does not exclude it)."""
    estimate, low, high = (float(difference[key]) for key in ("estimate", "low", "high"))
    if estimate < 0 and high < 0:
        return SUPPORTED
    if estimate > 0 and low > 0:
        return NOT_SUPPORTED
    return INCONCLUSIVE


def _against(
    choices: Sequence[Mapping[str, Any]], choice: Mapping[str, Any]
) -> Mapping[str, Any] | None:
    """The accuracy-chosen policy of the same kind and costs as `choice`."""
    policy = THREE_WAY if choice["policy"] == THREE_WAY else TWO_WAY
    for other in choices:
        if (
            other["policy"] == policy
            and other["objective"] == Objective.ACCURACY
            and other["costs"] == choice["costs"]
        ):
            return other
    return None


def _pairs(choices: Sequence[Mapping[str, Any]]) -> list[tuple[int, int]]:
    """Each loss-chosen (and analytic) choice with the accuracy-chosen one of the same
    kind and costs, by position."""
    found = []
    for position, choice in enumerate(choices):
        if choice["objective"] == Objective.ACCURACY:
            continue
        against = _against(choices, choice)
        if against is not None:
            found.append((position, next(i for i, c in enumerate(choices) if c is against)))
    return found


def frozen_block(
    rows: Sequence[Row], selection: Mapping[str, Any], *, seed: int
) -> dict[str, object]:
    """What the selection block's choices, frozen, do on the (test) rows: each choice's
    figures, and the paired comparisons with the accuracy-chosen policies."""
    settings, used, frozen = _frozen(selection)
    score_kind = RAW if used is None else CALIBRATED
    if selection.get("score_kind") != score_kind:
        raise ThresholdError("the selection block's score kind is not its calibration's")
    items = items_of(rows, used)
    judged, uncertain = _split(items)
    choices: list[dict[str, Any]] = [{**choice, "tied": None} for choice in frozen]
    comparisons = _attach(judged, uncertain, choices, seed, compare=True)
    return {
        "stage": TEST_STAGE,
        "settings": settings.as_dict(),
        "seed": seed,
        "resamples": RESAMPLES,
        "score_kind": score_kind,
        "calibration": used,
        "counts": _counts(items, judged),
        "candidates": None,
        "choices": choices,
        "comparisons": comparisons,
    }


def policy_choices(block: Mapping[str, Any]) -> list[PolicyChoice]:
    """The thresholds and bands a block chose, as a policy version may carry them: the
    two-way and three-way choices, never the analytic row (a comparison only)."""
    score_kind = block.get("score_kind")
    choices = block.get("choices")
    if score_kind not in (RAW, CALIBRATED) or not isinstance(choices, list):
        return []
    found = []
    for choice in choices:
        if not isinstance(choice, Mapping) or choice.get("policy") not in (TWO_WAY, THREE_WAY):
            continue
        try:
            found.append(PolicyChoice(_params(choice), _choice_costs(choice), str(score_kind)))
        except KeyError, TypeError, ValueError:
            continue
    return found

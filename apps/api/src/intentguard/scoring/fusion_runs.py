"""The block of a `fusion` run (slice 4.9, H3): from the scored texts of a multichannel
dataset version, what `average`, `weighted` and `learned` fusion decide on each case
under each pattern of its channels (`scoring.fusion_cases`), the weights and the learned
numbers a selection chooses on val (`scoring.fusion_choices`), and on test what those
frozen choices do. Pure Python over `domain.fusion` (the functions the engine calls) and
`domain.costs`, with the learned fit in `scoring.fusion_fit` (scikit-learn, lazily), so
a run recorded now and the same run imported from its export compute the same block,
and an import compares them.

- An outcome (stop, continue, review) is right when it is the action the case's label
  calls for (`domain.costs.RIGHT`): the action accuracy, over every case. The normalized
  loss is ADR-0033's, over the cases labelled INTERESTED or DISENGAGED (the primary
  analysis): UNCERTAIN cases take no part in the selection, the loss or the verdict, and
  `uncertain.forced` counts those a method stopped or continued.
- Per method and pattern: the cases, the loss, the accuracy (Wilson over the pattern's
  cases, one row each) and the counts. Over every pattern (`all`) the accuracy interval
  is a percentile bootstrap over cases, a case's patterns resampled together
  (`case_bootstrap`, the run's seed and `RESAMPLES`): the seven rows of a case are one
  case's evidence.
- On test (`test`): the frozen choices, applied; and per method the paired difference in
  loss to `average` over the stop-or-continue cases, with a percentile bootstrap over
  cases (`RESAMPLES` resamples, the config's seed) and the verdict
  (`scoring.thresholds.verdict`).
- Rows are per case, pattern and method: keys, labels, scores and outcomes, never text.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from fractions import Fraction
from typing import Any

from intentguard.domain.costs import Outcome
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.fusion import AVERAGE, LEARNED, WEIGHTED
from intentguard.domain.labels import Label
from intentguard.domain.research import SPLITS
from intentguard.scoring.calibration import CALIBRATED, RAW
from intentguard.scoring.fusion_cases import (
    DIGITS,
    EQUAL_WEIGHTS,
    PATTERN_CHANNELS,
    PATTERNS,
    REGULARIZATION,
    SCORE_DIGITS,
    WEIGHT_GRID,
    Case,
    Decided,
    FusionRunError,
    Masked,
    Settings,
    Text,
    cases_of,
    checked_calibration,
    decide,
    loss,
    masked,
    pattern_name,
    policy_of,
    rounded,
    text_of,
)
from intentguard.scoring.fusion_choices import (
    FITTED,
    NOT_RUN,
    REFUSED,
    choose_learned,
    choose_weights,
    examples_of,
    learned_numbers,
)
from intentguard.scoring.stats import bootstrap_draws, percentile_interval, wilson_interval
from intentguard.scoring.thresholds import FALSE_CONTINUE_COST, verdict

METHODS = (AVERAGE, WEIGHTED, LEARNED)
RESAMPLES = 10_000
SELECTION_STAGE = "selection"
TEST_STAGE = "test"
ALL = "all"
WILSON = "wilson"
CASE_BOOTSTRAP = "case_bootstrap"


# ---- figures, rows and comparisons --------------------------------------------------


def _case_accuracy(decided: Sequence[Decided], seed: int) -> dict[str, object]:
    """The action accuracy over every row, with a percentile bootstrap over cases: each
    resample draws cases, a case's patterns together, and its accuracy is the right rows
    over the rows drawn. Its `n` is the cases."""
    by_case: dict[str, tuple[int, int]] = {}
    for d in decided:
        right, rows = by_case.get(d.case.key, (0, 0))
        by_case[d.case.key] = (right + d.right, rows + 1)
    tallies = [by_case[key] for key in sorted(by_case)]
    means = [
        sum(tallies[i][0] for i in draw) / sum(tallies[i][1] for i in draw)
        for draw in bootstrap_draws(len(tallies), seed=seed, resamples=RESAMPLES)
    ]
    estimate = sum(right for right, _ in tallies) / sum(rows for _, rows in tallies)
    return percentile_interval(
        estimate, means, n=len(tallies), seed=seed, resamples=RESAMPLES
    ).as_dict(DIGITS)


def _figures(
    method: str, pattern: str, decided: Sequence[Decided], *, seed: int
) -> dict[str, object]:
    judged = [d for d in decided if d.case.judged]
    uncertain = [d for d in decided if not d.case.judged]
    over_all = pattern == ALL
    accuracy: dict[str, object] | None = None
    if decided:
        accuracy = (
            _case_accuracy(decided, seed)
            if over_all
            else wilson_interval(sum(1 for d in decided if d.right), len(decided)).as_dict(DIGITS)
        )
    return {
        "method": method,
        "pattern": pattern,
        "n": len(decided),
        "cases": len({d.case.key for d in decided}),
        "stop_or_continue": len(judged),
        "loss": rounded(loss(decided)) if judged else None,
        "accuracy": accuracy,
        "interval": CASE_BOOTSTRAP if over_all else WILSON,
        "false_stop": sum(
            1 for d in judged if d.case.label == Label.INTERESTED and d.outcome == Outcome.STOP
        ),
        "false_continue": sum(
            1 for d in judged if d.case.label == Label.DISENGAGED and d.outcome == Outcome.CONTINUE
        ),
        "review": sum(1 for d in decided if d.outcome == Outcome.REVIEW),
        "uncertain": {
            "n": len(uncertain),
            "forced": sum(1 for d in uncertain if d.outcome != Outcome.REVIEW),
            "review": sum(1 for d in uncertain if d.outcome == Outcome.REVIEW),
        },
    }


def figures_of(by_method: Mapping[str, Sequence[Decided]], *, seed: int) -> list[dict[str, object]]:
    """Per method, the figures over every pattern (`all`) and then pattern by pattern."""
    found = []
    for method, decided in by_method.items():
        found.append(_figures(method, ALL, decided, seed=seed))
        for pattern in PATTERNS:
            name = pattern_name(pattern)
            rows = [d for d in decided if d.pattern == name]
            found.append(_figures(method, name, rows, seed=seed))
    return found


def rows_of(by_method: Mapping[str, Sequence[Decided]]) -> list[dict[str, object]]:
    """A row per case, pattern and method: ids, labels, scores and outcomes."""
    rows: list[dict[str, object]] = []
    for method, decided in by_method.items():
        for d in decided:
            score = d.fused.score_used
            rows.append(
                {
                    "case": d.case.key,
                    "pattern": d.pattern,
                    "method": method,
                    "case_label": d.case.label.value,
                    "score": None if score is None else round(score, SCORE_DIGITS),
                    "aggregate": round(d.fused.aggregate_score, SCORE_DIGITS),
                    "rule": d.fused.rule,
                    "outcome": d.outcome.value,
                    "right": d.right,
                }
            )
    return rows


def _per_case(decided: Sequence[Decided]) -> dict[str, tuple[Fraction, int]]:
    """Each stop-or-continue case's total cost over its patterns, and its patterns."""
    found: dict[str, tuple[Fraction, int]] = {}
    for d in decided:
        if d.case.judged:
            total, count = found.get(d.case.key, (Fraction(0), 0))
            found[d.case.key] = (total + d.cost, count + 1)
    return found


def comparisons_of(
    by_method: Mapping[str, Sequence[Decided]], *, seed: int
) -> list[dict[str, object]]:
    """Per method other than `average`, the paired difference in loss to `average` (the
    method minus `average`) over the stop-or-continue cases' patterns, with a percentile
    bootstrap over cases, and its verdict."""
    base = _per_case(by_method[AVERAGE])
    keys = sorted(base)
    if not keys:
        raise FusionRunError("no case labelled INTERESTED or DISENGAGED to compare on")
    found = []
    for method, decided in by_method.items():
        if method == AVERAGE:
            continue
        mine = _per_case(decided)
        if sorted(mine) != keys:
            raise FusionRunError("two methods decided other cases")
        differences = [mine[key][0] - base[key][0] for key in keys]
        counts = [base[key][1] for key in keys]
        estimate = sum(differences, Fraction(0)) / sum(counts)
        floats = [float(value) for value in differences]
        means = [
            sum(floats[i] for i in draw) / sum(counts[i] for i in draw)
            for draw in bootstrap_draws(len(keys), seed=seed, resamples=RESAMPLES)
        ]
        interval = percentile_interval(
            float(estimate), means, n=len(keys), seed=seed, resamples=RESAMPLES
        ).as_dict(DIGITS)
        found.append(
            {
                "method": method,
                "against": AVERAGE,
                "cases": len(keys),
                "difference": interval,
                "verdict": verdict(interval),
            }
        )
    return found


def _counts(cases: Sequence[Case]) -> dict[str, object]:
    found: dict[str, object] = {}
    for split in SPLITS:
        mine = [case for case in cases if case.split == split]
        if mine:
            found[split] = {
                "cases": len(mine),
                "texts": sum(len(case.texts) for case in mine),
                "case_label": {
                    label.value: sum(1 for case in mine if case.label == label)
                    for label in Label
                    if any(case.label == label for case in mine)
                },
            }
    return found


def _head(
    stage: str,
    *,
    settings: Settings,
    calibration: Mapping[str, Any] | None,
    seed: int,
    texts: Sequence[Text],
    cases: Sequence[Case],
) -> dict[str, object]:
    return {
        "stage": stage,
        "settings": settings.as_dict(),
        "costs": {
            "false_stop": settings.cost_ratio,
            "false_continue": FALSE_CONTINUE_COST,
            "review": settings.review_cost,
        },
        "seed": seed,
        "resamples": RESAMPLES,
        "score_kind": RAW if calibration is None else CALIBRATED,
        "calibration": checked_calibration(calibration),
        "counts": _counts(cases),
        "texts": [text.as_dict() for text in sorted(texts, key=lambda t: t.key)],
    }


def selection_block(
    texts: Sequence[Text],
    settings: Settings,
    calibration: Mapping[str, Any] | None,
    *,
    seed: int,
    run_id: str,
    recorded: Mapping[str, Any] | None = None,
) -> dict[str, object]:
    """What a selection run chooses: the train texts fit `learned`, the val texts choose
    `weighted`'s weights and `learned`'s strength and give the figures and rows. A test
    text is refused: a selection never reads one. With `recorded` (an import's block),
    the learned numbers are its own once a refit agrees with them
    (`fusion_choices.agrees`)."""
    if any(text.split not in ("train", "val") for text in texts):
        raise FusionRunError("a selection reads train and val texts only, never test")
    cases = cases_of(texts)
    train = [case for case in cases if case.split == "train"]
    val = [case for case in cases if case.split == "val"]
    if not val:
        raise FusionRunError("a selection needs val cases to choose on")
    inputs = masked(cases, calibration)
    weighted = choose_weights(val, inputs, settings)
    learned = choose_learned(
        train, val, inputs, settings, run_id=run_id, recorded=_recorded_learned(recorded)
    )
    by_method = _applied(val, inputs, settings, weighted, learned)
    return {
        **_head(
            SELECTION_STAGE,
            settings=settings,
            calibration=calibration,
            seed=seed,
            texts=texts,
            cases=cases,
        ),
        "choices": {"average": {}, "weighted": weighted, "learned": learned},
        "figures": figures_of(by_method, seed=seed),
        "rows": rows_of(by_method),
        "comparisons": [],
        "selection_run_id": None,
    }


def _recorded_learned(recorded: Mapping[str, Any] | None) -> object:
    if recorded is None:
        return None
    choices = recorded.get("choices")
    learned = choices.get("learned") if isinstance(choices, Mapping) else None
    if not isinstance(learned, Mapping):
        raise FusionRunError("the recorded block holds no learned choice")
    return learned


def _applied(
    cases: Sequence[Case],
    inputs: Masked,
    settings: Settings,
    weighted: Mapping[str, Any],
    learned: Mapping[str, Any],
) -> dict[str, list[Decided]]:
    """What each method decides with the chosen numbers (`learned` only when fitted)."""
    weights = weighted["weights"]
    found = {
        AVERAGE: decide(cases, inputs, policy_of(AVERAGE, settings.params), settings),
        WEIGHTED: decide(
            cases, inputs, policy_of(WEIGHTED, settings.params, weights=weights), settings
        ),
    }
    numbers = learned_numbers(learned)
    if numbers is not None:
        found[LEARNED] = decide(
            cases, inputs, policy_of(LEARNED, settings.params, learned=numbers), settings
        )
    return found


def frozen_choices(selection: Mapping[str, Any]) -> dict[str, Any]:
    """The choices a selection block froze, checked: the weights a policy may carry, and
    the learned numbers (or `not_run`)."""
    if selection.get("stage") != SELECTION_STAGE:
        raise FusionRunError("a test block applies a selection block's choices")
    choices = selection.get("choices")
    if not isinstance(choices, Mapping):
        raise FusionRunError("the selection block holds no choices")
    weighted, learned = choices.get("weighted"), choices.get("learned")
    if not isinstance(weighted, Mapping) or not isinstance(learned, Mapping):
        raise FusionRunError("the selection block holds no weighted or learned choice")
    weights = weighted.get("weights")
    if not isinstance(weights, Mapping) or set(weights) != set(PATTERN_CHANNELS):
        raise FusionRunError("the selection's weights name call, email and form")
    if any(type(v) not in (int, float) or v not in WEIGHT_GRID for v in weights.values()):
        raise FusionRunError("the selection's weights are points of the grid")
    try:
        policy_of(WEIGHTED, PolicyParams(), weights={k: float(v) for k, v in weights.items()})
    except (TypeError, ValueError, OverflowError) as exc:
        raise FusionRunError(f"the selection's weights do not validate ({exc})") from None
    learned_numbers(learned)
    return {"average": {}, "weighted": dict(weighted), "learned": dict(learned)}


def frozen_block(
    texts: Sequence[Text],
    settings: Settings,
    calibration: Mapping[str, Any] | None,
    selection: Mapping[str, Any],
    *,
    seed: int,
    selection_run_id: str,
) -> dict[str, object]:
    """What the selection's frozen choices do on the test texts: the figures per method
    and pattern, the rows, and the paired comparisons with `average`."""
    if any(text.split != "test" for text in texts):
        raise FusionRunError("a test block reads test texts only")
    choices = frozen_choices(selection)
    cases = cases_of(texts)
    inputs = masked(cases, calibration)
    by_method = _applied(cases, inputs, settings, choices["weighted"], choices["learned"])
    return {
        **_head(
            TEST_STAGE,
            settings=settings,
            calibration=calibration,
            seed=seed,
            texts=texts,
            cases=cases,
        ),
        "choices": choices,
        "figures": figures_of(by_method, seed=seed),
        "rows": rows_of(by_method),
        "comparisons": comparisons_of(by_method, seed=seed),
        "selection_run_id": selection_run_id,
    }


__all__ = [
    "ALL",
    "CASE_BOOTSTRAP",
    "EQUAL_WEIGHTS",
    "FITTED",
    "METHODS",
    "NOT_RUN",
    "PATTERNS",
    "PATTERN_CHANNELS",
    "REFUSED",
    "REGULARIZATION",
    "RESAMPLES",
    "SCORE_DIGITS",
    "WEIGHT_GRID",
    "WILSON",
    "Case",
    "Decided",
    "FusionRunError",
    "Masked",
    "Settings",
    "Text",
    "cases_of",
    "decide",
    "examples_of",
    "figures_of",
    "frozen_block",
    "frozen_choices",
    "loss",
    "masked",
    "pattern_name",
    "policy_of",
    "rows_of",
    "selection_block",
    "text_of",
]

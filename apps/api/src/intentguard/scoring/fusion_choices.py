"""What a `fusion` run's selection chooses on val (slice 4.9, H3): `weighted`'s weights
from the grid, and `learned`'s numbers, fitted on train for each regularization value.

- `weighted`: the point of `WEIGHT_GRID`^3, not all 0, with the least val loss over every
  pattern of the val cases; a tie goes to the equal weights, then to the
  lexicographically smallest point (call, email, form).
- `learned` is fitted (`scoring.fusion_fit`) on the train rows the learned function
  decides: a case under a pattern where no opt-out stops it, at least one input counts
  and no conflict sends it to review (rule 4). The rows rules 1 to 3 decide are left out
  of the fit, and counted by label in `fit_rows`; the loss still counts every row, as the
  engine decides them. The value of C with the least val loss is kept (a tie to the
  smaller C, the stronger penalty). With a label absent from those rows, or no fit that
  converged within bounds, the rung is `not_run` with its reason.
- Every candidate's numbers are recorded. An import fits every C again and accepts the
  recorded numbers when each lies within `IMPORT_TOLERANCE` of its refit; everything
  after (each candidate's decisions and loss, the C chosen, the figures) follows from the
  recorded numbers, so the choice is the same on every platform. A recording computes it
  from the rounded numbers it fitted, the same way.
"""

from __future__ import annotations

import itertools
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from intentguard.domain.decisions import PolicyParams
from intentguard.domain.fusion import (
    AVERAGE,
    LEARNED,
    PRESENT,
    RULE_CALIBRATION_MISSING,
    RULE_CONFLICT,
    RULE_NO_VALID_INPUT,
    RULE_OPT_OUT,
    WEIGHTED,
    LearnedFusion,
    channel_scores,
    fuse,
    learned_from_config,
)
from intentguard.domain.labels import Label
from intentguard.scoring.fusion_cases import (
    EQUAL_WEIGHTS,
    PATTERN_CHANNELS,
    PATTERNS,
    REGULARIZATION,
    WEIGHT_GRID,
    Case,
    FusionRunError,
    Masked,
    Settings,
    decide,
    loss,
    pattern_name,
    policy_of,
    rounded,
)
from intentguard.scoring.fusion_fit import (
    IMPORT_TOLERANCE,
    Example,
    FusionFitError,
    check_classes,
    fit,
)

FITTED = "fitted"
NOT_RUN = "not_run"
REFUSED = "refused"
CHOSEN_BY = "expected_loss"
NO_FIT = "no fit converged within bounds"
# The rules that decide a row before, or instead of, the learned function: rules 1 to 3,
# and an input whose band could not read its score (no calibration: a review).
_BEFORE_THE_BAND = frozenset(
    {RULE_OPT_OUT, RULE_NO_VALID_INPUT, RULE_CONFLICT, RULE_CALIBRATION_MISSING}
)
REASON_MAX_LENGTH = 200  # a refused candidate's reason, as a fit words it


def _grid() -> list[tuple[float, ...]]:
    points = itertools.product(WEIGHT_GRID, repeat=len(PATTERN_CHANNELS))
    return [point for point in points if any(weight > 0 for weight in point)]


def choose_weights(val: Sequence[Case], inputs: Masked, settings: Settings) -> dict[str, object]:
    """`weighted`'s weights: the grid point with the least val loss; a tie goes to the
    equal weights, then to the lexicographically smallest point (call, email, form)."""
    losses = {}
    for point in _grid():
        weights = dict(zip(PATTERN_CHANNELS, point, strict=True))
        policy = policy_of(WEIGHTED, settings.params, weights=weights)
        losses[point] = loss(decide(val, inputs, policy, settings))
    least = min(losses.values())
    tied = sorted(point for point, value in losses.items() if value == least)
    best = EQUAL_WEIGHTS if EQUAL_WEIGHTS in tied else tied[0]
    return {
        "weights": dict(zip(PATTERN_CHANNELS, best, strict=True)),
        "loss": rounded(least),
        "tied": len(tied),
        "candidates": len(losses),
        "selected_by": CHOSEN_BY,
    }


def examples_of(train: Sequence[Case], inputs: Masked, params: PolicyParams) -> list[Example]:
    """The fit's examples: each train case under each pattern that reaches rule 4 (no
    opt-out, an input that counts, no conflict, no missing calibration), its counted
    channels' scores as the learned fusion reads them (a bare reply's channel is absent).
    The other rules decide the rest whatever the learned numbers say, so they shape no
    fit."""
    average = policy_of(AVERAGE, params)
    found = []
    for case in train:
        for pattern in PATTERNS:
            candidates = inputs.get((case.key, pattern_name(pattern)))
            if candidates is None:
                continue
            fused = fuse(candidates, average)
            if fused.rule in _BEFORE_THE_BAND:
                continue
            counted = [used for used in fused.inputs if used.availability == PRESENT]
            found.append(Example(channel_scores(counted), case.label.value))
    return found


@dataclass(frozen=True, slots=True)
class Candidate:
    """One value of C: the numbers fitted with it, or why no fit was kept."""

    strength: float
    learned: LearnedFusion | None
    reason: str = ""


def fit_candidates(examples: Sequence[Example], *, run_id: str) -> list[Candidate]:
    """A fit per value of C, its numbers rounded, in `REGULARIZATION`'s order."""
    found = []
    for strength in REGULARIZATION:
        try:
            learned = fit(
                examples, channels=PATTERN_CHANNELS, regularization=strength, fitted_by=run_id
            )
        except FusionFitError as exc:
            found.append(Candidate(strength, None, str(exc)))
            continue
        found.append(Candidate(strength, learned))
    return found


def recorded_candidates(choice: object) -> list[Candidate]:
    """The candidates a recorded `learned` choice lists, checked: one per value of C, in
    order, each fitted with numbers that validate or refused with its reason."""
    raw = choice.get("candidates") if isinstance(choice, Mapping) else None
    if not isinstance(raw, list) or len(raw) != len(REGULARIZATION):
        raise FusionRunError("the learned choice lists a candidate per value of C")
    found = []
    for strength, entry in zip(REGULARIZATION, raw, strict=True):
        if not isinstance(entry, Mapping) or entry.get("C") != strength:
            raise FusionRunError("the learned choice's candidates are its values of C in order")
        if entry.get("status") == FITTED:
            learned = learned_from_config(entry.get("learned"))
            if learned is None:
                raise FusionRunError(f"the numbers fitted with C={strength:g} do not validate")
            found.append(Candidate(strength, learned))
        elif (
            entry.get("status") == REFUSED
            and isinstance(entry.get("reason"), str)
            and len(entry["reason"]) <= REASON_MAX_LENGTH
        ):
            found.append(Candidate(strength, None, str(entry["reason"])))
        else:
            raise FusionRunError("a learned candidate is fitted or refused")
    return found


def _numbers(learned: LearnedFusion) -> list[float]:
    return [
        learned.intercept,
        *(learned.score_coef[c] for c in learned.channels),
        *(learned.presence_coef[c] for c in learned.channels),
    ]


def agrees(recorded: Sequence[Candidate], refit: Sequence[Candidate]) -> bool:
    """Whether recorded candidates are what a refit gives here: the same values of C,
    fitted or refused alike (a refusal for the same reason), the same channels and run,
    every number within `IMPORT_TOLERANCE` of the refit's."""
    if [c.strength for c in recorded] != [c.strength for c in refit]:
        return False
    for mine, theirs in zip(recorded, refit, strict=True):
        if (mine.learned is None) != (theirs.learned is None) or mine.reason != theirs.reason:
            return False
        if mine.learned is None or theirs.learned is None:
            continue
        if (mine.learned.channels, mine.learned.fitted_by) != (
            theirs.learned.channels,
            theirs.learned.fitted_by,
        ):
            return False
        pairs = zip(_numbers(mine.learned), _numbers(theirs.learned), strict=True)
        if not all(math.isclose(a, b, rel_tol=0.0, abs_tol=IMPORT_TOLERANCE) for a, b in pairs):
            return False
    return True


def _candidate_entry(candidate: Candidate, value: Fraction | None) -> dict[str, object]:
    if candidate.learned is None:
        return {"C": candidate.strength, "status": REFUSED, "reason": candidate.reason}
    return {
        "C": candidate.strength,
        "status": FITTED,
        "learned": candidate.learned.as_config(),
        "loss": None if value is None else rounded(value),
    }


def choose_learned(
    train: Sequence[Case],
    val: Sequence[Case],
    inputs: Masked,
    settings: Settings,
    *,
    run_id: str,
    recorded: object = None,
) -> dict[str, object]:
    """`learned`'s choice: a fit per value of C on the train rows that reach rule 4, the
    one with the least val loss kept (a tie to the smaller C). With `recorded` (an
    import's learned choice), its candidates are used once a refit agrees with them
    (`agrees`), and refused otherwise."""
    examples = examples_of(train, inputs, settings.params)
    fit_rows = {
        label.value: n for label in Label if (n := Counter(e.label for e in examples)[label])
    }
    try:
        check_classes(examples)
    except FusionFitError as exc:
        return {"status": NOT_RUN, "reason": str(exc), "fit_rows": fit_rows, "candidates": []}
    candidates = fit_candidates(examples, run_id=run_id)
    if recorded is not None:
        found = recorded_candidates(recorded)
        if not agrees(found, candidates):
            msg = f"its learned numbers are not what a fit gives (within {IMPORT_TOLERANCE:g})"
            raise FusionRunError(msg)
        candidates = found
    entries: list[dict[str, object]] = []
    best: tuple[Fraction, Candidate] | None = None
    for candidate in candidates:
        value = None
        if candidate.learned is not None:
            policy = policy_of(LEARNED, settings.params, learned=candidate.learned)
            value = loss(decide(val, inputs, policy, settings))
            if best is None or value < best[0]:
                best = (value, candidate)
        entries.append(_candidate_entry(candidate, value))
    if best is None:
        return {"status": NOT_RUN, "reason": NO_FIT, "fit_rows": fit_rows, "candidates": entries}
    value, chosen = best
    assert chosen.learned is not None  # noqa: S101 - only fitted candidates are kept
    return {
        "status": FITTED,
        "C": chosen.strength,
        "learned": chosen.learned.as_config(),
        "loss": rounded(value),
        "fit_rows": fit_rows,
        "candidates": entries,
        "selected_by": CHOSEN_BY,
    }


def learned_numbers(choice: Mapping[str, Any]) -> LearnedFusion | None:
    """The numbers a `learned` choice froze, or None when it was not run."""
    if choice.get("status") != FITTED:
        return None
    numbers = learned_from_config(choice.get("learned"))
    if numbers is None:
        raise FusionRunError("the selection's learned numbers do not validate")
    return numbers


# `fit` is the name the choice calls: a test that stands in another platform's refit
# patches it here.
__all__ = [
    "CHOSEN_BY",
    "FITTED",
    "NOT_RUN",
    "REFUSED",
    "Candidate",
    "agrees",
    "choose_learned",
    "choose_weights",
    "examples_of",
    "fit",
    "fit_candidates",
    "learned_numbers",
    "recorded_candidates",
]

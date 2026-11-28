"""The cases of a `fusion` run (slice 4.9, H3), pure: its scored texts, grouped into
cases, masked to the patterns of their channels, and decided by `domain.fusion.fuse`,
the function the engine calls, with what each decision costs.

- A case is one customer and campaign in one window; its texts are scored once. A
  pattern is a non-empty subset of `PATTERN_CHANNELS` (seven over call, email and form):
  the case's texts on the pattern's channels are the window's candidates, the others
  masked. A case takes part in a pattern when it holds a text on each of its channels;
  the case's label is the truth under every pattern. A text on another channel is
  refused: the fit and the grid are over these three.
- Each text enters as the engine reads an assessment: its score the band reads (the
  model's raw score, or calibrated when the run reads calibrated scores, rounded to six
  digits; a guard's never), an opt-out, a bare reply (no signal), and its order as its
  time (`latest`, the run's rule within a channel).
- Every decision is `fuse`'s under the config's band, `latest` and `review_on_conflict`
  (the defaults a policy filled from the run must carry), so rules 1 to 3 (opt-out, no
  input, conflict) come first for every method. The loss is ADR-0033's, over the cases
  labelled INTERESTED or DISENGAGED.

Every reader of a recorded value here is total: a value it cannot read is a
`FusionRunError`, never another exception.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from typing import Any

from intentguard.domain.costs import RIGHT, Costs, Outcome, cost_of, is_stop_or_continue, outcome_of
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.fusion import (
    CHANNELS,
    LATEST,
    LEARNED_CHANNELS,
    Fused,
    FusionInput,
    FusionPolicy,
    LearnedFusion,
    fuse,
)
from intentguard.domain.labels import Label
from intentguard.domain.research import SPLITS
from intentguard.scoring.calibration import CALIBRATED, RAW, calibrated, from_params
from intentguard.scoring.pipeline import GUARD_BARE_REPLY, GUARD_OPT_OUT
from intentguard.scoring.thresholds import FALSE_CONTINUE_COST, ThresholdError, calibration_used

PATTERN_CHANNELS = LEARNED_CHANNELS
PATTERNS: tuple[tuple[str, ...], ...] = tuple(
    combination
    for size in range(1, len(PATTERN_CHANNELS) + 1)
    for combination in itertools.combinations(PATTERN_CHANNELS, size)
)
WEIGHT_GRID = (0.0, 0.5, 1.0, 2.0)
EQUAL_WEIGHTS = (1.0, 1.0, 1.0)
REGULARIZATION = (0.01, 0.1, 1.0, 10.0, 100.0)
# The rules a run decides by, which a policy version filled from it carries (slice 4.9).
RUN_WITHIN_CHANNEL = LATEST
RUN_REVIEW_ON_CONFLICT = True
DIGITS = 4
SCORE_DIGITS = 6
GUARDS = (None, GUARD_OPT_OUT, GUARD_BARE_REPLY)
ORDER_MAX = 1000  # a case's texts in time order (`scoring.dataset_files.ORDER_MAX`)
# A case's texts in time order: each one's order, in seconds after this instant.
_EPOCH = datetime(2000, 1, 1, tzinfo=UTC)
_KEY_MAX = 100
_LABELS = frozenset(label.value for label in Label)


class FusionRunError(ValueError):
    """Texts or recorded values a fusion block cannot be computed from. The message names
    a key, a case or a field, never a text."""


@dataclass(frozen=True, slots=True)
class Settings:
    """What a `fusion` config asks for: the costs its choices are judged by (`C_FS :
    C_FC` with `C_FC` 1, and a review's cost) and the band every method decides with."""

    cost_ratio: float
    review_cost: float
    params: PolicyParams

    def __post_init__(self) -> None:
        Costs(self.cost_ratio, FALSE_CONTINUE_COST, self.review_cost)  # finite, never negative
        if self.cost_ratio <= 0:
            msg = "the cost ratio is over 0"
            raise FusionRunError(msg)

    @property
    def costs(self) -> Costs:
        return Costs(self.cost_ratio, FALSE_CONTINUE_COST, self.review_cost)

    def as_dict(self) -> dict[str, object]:
        return {
            "cost_ratio": self.cost_ratio,
            "review_cost": self.review_cost,
            "band": asdict(self.params),
            "within_channel": RUN_WITHIN_CHANNEL,
            "review_on_conflict": RUN_REVIEW_ON_CONFLICT,
            "channels": list(PATTERN_CHANNELS),
            "patterns": [pattern_name(pattern) for pattern in PATTERNS],
            "weight_grid": list(WEIGHT_GRID),
            "regularization": list(REGULARIZATION),
        }


@dataclass(frozen=True, slots=True)
class Text:
    """One scored text of a case: its key, case, split, channel, order and labels, the
    model's raw score (as a run row stores it) and the guard that decided it, if any."""

    key: str
    case: str
    split: str
    channel: str
    order: int
    label: str
    case_label: str
    score: float
    guard: str | None

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def pattern_name(pattern: Sequence[str]) -> str:
    return "+".join(pattern)


def _string(value: Mapping[str, Any], name: str, *, limit: int = _KEY_MAX) -> str:
    raw = value.get(name)
    if not isinstance(raw, str) or len(raw) > limit:
        raise FusionRunError(f"a text's {name} is not a string of at most {limit} characters")
    return raw


def _whole(value: object, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


def text_of(value: object) -> Text:
    """A recorded text, checked: what an import computes the block again from. Total:
    anything it cannot read is a `FusionRunError`."""
    fields = Text.__dataclass_fields__
    if (
        not isinstance(value, Mapping)
        or any(not isinstance(key, str) for key in value)
        or set(value) != set(fields)
    ):
        raise FusionRunError("a text is " + ", ".join(fields))
    score, order, guard = value["score"], value["order"], value["guard"]
    # The bounds first: an int past float range compares exactly, `float` would raise.
    if isinstance(score, bool) or not isinstance(score, int | float) or not 0 <= score <= 1:
        raise FusionRunError("a text's score is a number from 0 to 1")
    if not _whole(order, 1, ORDER_MAX):
        raise FusionRunError(f"a text's order is a whole number from 1 to {ORDER_MAX}")
    if not (guard is None or (isinstance(guard, str) and guard in GUARDS)):
        raise FusionRunError("a text's guard is the opt-out, the bare reply or none")
    text = Text(
        key=_string(value, "key"),
        case=_string(value, "case"),
        split=_string(value, "split"),
        channel=_string(value, "channel"),
        order=order,
        label=_string(value, "label"),
        case_label=_string(value, "case_label"),
        score=float(score),
        guard=guard,
    )
    if (
        text.split not in SPLITS
        or text.channel not in CHANNELS
        or text.case_label not in _LABELS
        or text.label not in {"", *_LABELS}
        or not math.isfinite(text.score)
    ):
        raise FusionRunError(f"text {text.key}: its split, channel, labels or score do not read")
    return text


@dataclass(frozen=True, slots=True)
class Case:
    key: str
    split: str
    label: Label
    texts: tuple[Text, ...]

    @property
    def judged(self) -> bool:
        """Labelled INTERESTED or DISENGAGED: counted in the loss."""
        return is_stop_or_continue(self.label)


def cases_of(texts: Sequence[Text]) -> list[Case]:
    """The texts grouped into cases, by case key: refused when a key repeats, a case
    straddles two splits or names two labels, or a text is on a channel the patterns do
    not hold."""
    if len({text.key for text in texts}) != len(texts):
        raise FusionRunError("a text appears once")
    grouped: dict[str, list[Text]] = {}
    for text in texts:
        if text.channel not in PATTERN_CHANNELS:
            msg = f"text {text.key}: a fusion run reads {', '.join(PATTERN_CHANNELS)} texts"
            raise FusionRunError(msg)
        grouped.setdefault(text.case, []).append(text)
    cases = []
    for key, members in sorted(grouped.items()):
        if len({(t.split, t.case_label) for t in members}) != 1:
            raise FusionRunError(f"case {key}: its texts name two splits or two case labels")
        first = members[0]
        ordered = tuple(sorted(members, key=lambda t: (t.order, t.key)))
        cases.append(Case(key, first.split, Label(first.case_label), ordered))
    return cases


def checked_calibration(calibration: object) -> dict[str, Any] | None:
    """A recorded calibration (`{"method", "params"}`, or None), checked with the code
    that applies it."""
    try:
        return calibration_used(calibration)
    except (ThresholdError, TypeError, KeyError) as exc:
        raise FusionRunError(f"the calibration it read does not validate ({exc})") from None


def _input(text: Text, fitted: Any) -> FusionInput:
    """A text as the engine reads an assessment of it (`decisions.services.fusing`)."""
    score_used, kind = text.score, RAW
    if text.guard is None and fitted is not None:
        score_used, kind = round(calibrated(fitted, text.score), SCORE_DIGITS), CALIBRATED
    return FusionInput(
        key=text.key,
        channel=text.channel,
        event_time=_EPOCH + timedelta(seconds=text.order),
        score=text.score,
        score_used=score_used,
        score_kind=kind,
        opt_out=text.guard == GUARD_OPT_OUT,
        no_signal=text.guard == GUARD_BARE_REPLY,
    )


type Masked = dict[tuple[str, str], list[FusionInput]]


def masked(cases: Sequence[Case], calibration: object) -> Masked:
    """Each case's candidates under each pattern it holds, by (case, pattern name)."""
    used = checked_calibration(calibration)
    fitted = None if used is None else from_params(used["method"], used["params"])
    found: Masked = {}
    for case in cases:
        held = {text.channel for text in case.texts}
        for pattern in PATTERNS:
            if set(pattern) <= held:
                found[(case.key, pattern_name(pattern))] = [
                    _input(text, fitted) for text in case.texts if text.channel in pattern
                ]
    return found


@dataclass(frozen=True, slots=True)
class Decided:
    case: Case
    pattern: str
    method: str
    fused: Fused
    outcome: Outcome
    cost: Fraction

    @property
    def right(self) -> bool:
        return self.outcome == RIGHT[self.case.label]


def policy_of(
    method: str,
    params: PolicyParams,
    *,
    weights: Mapping[str, float] | None = None,
    learned: LearnedFusion | None = None,
) -> FusionPolicy:
    """The policy a run decides `method` with: the band, `latest`, `review_on_conflict`."""
    return FusionPolicy(
        params=params,
        method=method,
        weights=dict(weights or {}),
        learned=learned,
        within_channel=RUN_WITHIN_CHANNEL,
        review_on_conflict=RUN_REVIEW_ON_CONFLICT,
    )


def decide(
    cases: Sequence[Case], inputs: Masked, policy: FusionPolicy, settings: Settings
) -> list[Decided]:
    """What `policy` decides on every case under every pattern it holds."""
    found = []
    for case in cases:
        for pattern in PATTERNS:
            candidates = inputs.get((case.key, pattern_name(pattern)))
            if candidates is None:
                continue
            fused = fuse(candidates, policy)
            outcome = outcome_of(fused.decision)
            found.append(
                Decided(
                    case,
                    pattern_name(pattern),
                    policy.method,
                    fused,
                    outcome,
                    cost_of(case.label, outcome, settings.costs),
                )
            )
    return found


def loss(decided: Sequence[Decided]) -> Fraction:
    """The normalized loss over the stop-or-continue cases' patterns, exactly."""
    judged = [d.cost for d in decided if d.case.judged]
    if not judged:
        raise FusionRunError("no case labelled INTERESTED or DISENGAGED to judge a loss on")
    return sum(judged, Fraction(0)) / len(judged)


def rounded(value: Fraction | float) -> float:
    return round(float(value), DIGITS)

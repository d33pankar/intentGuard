"""The fused decision over a window's channels (ADR-0035) as pure rules.

A windowed campaign decides a customer once per window over every channel it heard
from there. The candidates are the window's scored assessments across the customer's
merge group; each carries its own score, the score its band reads (`score_used`: raw,
or calibrated where the policy reads calibrated scores and that assessment's version
had a calibration for its style) and, when it had none, ADR-0031's review code.

Within a channel the newest scored communication with a signal is the channel's
(`latest`; a bare reply represents its channel only when the channel has nothing
else), or the mean of its newest `MEAN_INPUTS_PER_CHANNEL` with a signal (`mean`).
`average` is the mean over the channels present; `weighted` the mean weighted by the
policy's channel weights (a channel it does not name weighs 1; each 0, or from
`WEIGHT_MIN` to `WEIGHT_MAX`),
renormalized over the channels present. An absent channel adds nothing: it is never a
zero. The rules, in order:

1. Opt-out. Any opt-out among the candidates decides stop, whatever the scores: the
   opt-out holds inside its window, so the newest one that is not its channel's
   representative is kept as an input (its witness, `opt_out`). An opt-out received in
   the window but sent before it (`witness_only`, ADR-0035: effective on receipt) is
   only ever a witness.
2. No valid input. No channel left with a usable score (a bare reply has none, a score
   whose model version is no longer active counts for nothing, ADR-0030, and a channel
   the policy weighs 0 counts for nothing): a review, with `to_stop` null and the
   no-signal score 0.5.
3. Conflict. With `review_on_conflict`, an INTERESTED and a DISENGAGED channel (each
   channel's score through the band) is a review, whatever the fused score. A channel
   whose band could not read its score (no calibration) takes no side.
4. Otherwise the fused score goes through the band and the threshold exactly as one
   score does: `domain.decisions.engine_decision`, which also sends a decision to
   review when one of its inputs had no calibration (ADR-0031).

The aggregate a decision stores stays on the raw scale (ADR-0031): the same weights
applied to each input's raw score. One channel fuses to its own score, so a window
that hears one channel decides as a per-communication campaign would on that
channel's newest communication, unless an earlier opt-out in the window stops it.

`learned` (slice 4.9) is a logistic regression over the channels its numbers name
(`LearnedFusion`; `call`, `email` and `form` when a fusion run fits it): each named
channel adds its score times a score coefficient and its presence (1) times a presence
coefficient, and an absent channel enters as the score 0.5 with presence 0, so it adds
its 0.5 times the score coefficient. A channel's score is its counted inputs' mean (one,
under `latest`), and a channel the numbers do not name (`chat`) takes no part: its
inputs are `unweighted`, as under a weight of 0. The fused score is the sigmoid of the
sum, computed without overflow. Rules 1 to 3 come first, unchanged; the band then reads
the learned score through `engine_decision`. Its inputs' weights are `average`'s, which
say how each channel's score is formed, not how the channels combine; and its aggregate
is the learned function applied to the channels' raw scores.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import Final

from intentguard.domain.decisions import (
    REVIEW,
    Decision,
    PolicyParams,
    engine_decision,
    label_for_score,
)
from intentguard.domain.labels import DecisionStatus, EngineResolution, Label

# The channels a communication arrives on (`communications.models.Channel`; a test
# holds the two together).
CHANNELS: Final = ("call", "email", "chat", "form")

AVERAGE: Final = "average"
WEIGHTED: Final = "weighted"
LEARNED: Final = "learned"
FUSION_METHODS: Final = (AVERAGE, WEIGHTED, LEARNED)
LATEST: Final = "latest"
MEAN: Final = "mean"
WITHIN_CHANNEL: Final = (LATEST, MEAN)
DEFAULT_WEIGHT: Final = 1.0
WEIGHT_MAX: Final = 1e6  # a policy's largest channel weight
WEIGHT_MIN: Final = 1e-6  # its smallest above 0: no ratio of two weights underflows
# How many of a channel's newest scored communications `mean` reads: a window's inputs,
# and so its versions' input rows, stay bounded however many arrive.
MEAN_INPUTS_PER_CHANNEL: Final = 20

RAW: Final = "raw"
CALIBRATED: Final = "calibrated"
# ADR-0031's codes: a calibrated policy met an assessment whose version had no
# calibration for its style; `_for_style` when that version is the policy's own model.
CALIBRATION_MISSING: Final = "calibration_missing"
CALIBRATION_MISSING_FOR_STYLE: Final = "calibration_missing_for_style"
# A windowed version in review because a person decided the window and evidence that
# arrived since fuses to another outcome: it goes back to a person (ADR-0035). Set by
# the engine on the inputs the verdict had not read, never by the fusion.
VERDICT_CONTESTED: Final = "verdict_contested"
# Every code a decision input may carry (`ck_decisioninput_review_reason`).
REVIEW_REASONS: Final = ("", CALIBRATION_MISSING, CALIBRATION_MISSING_FOR_STYLE, VERDICT_CONTESTED)
# The pipeline's no-signal value (a bare reply's score): what a window with no valid
# input stores as its score (open question 14).
NO_SIGNAL_SCORE: Final = 0.5
# A windowed version decided at its cutoff (slice 4.8) with no assessment at all: every
# communication of the window failed or was skipped. A review with no inputs and the
# no-signal score; the code is the version's own (`decisions_decision.review_reason`),
# as it has no input to carry one.
NO_VALID_INPUT: Final = "no_valid_input"
# Every code a version may carry (`ck_decision_review_reason`).
DECISION_REVIEW_REASONS: Final = ("", NO_VALID_INPUT)

# What an input was to the fused score (`decisions_decisioninput.availability`).
PRESENT: Final = "present"  # its score counts, with `weight` > 0
NO_SIGNAL: Final = "no_signal"  # a bare reply: read, nothing to fuse
UNWEIGHTED: Final = "unweighted"  # its channel weighs 0 in the policy
MODEL_INACTIVE: Final = "model_inactive"  # its model version is no longer active
OPT_OUT: Final = "opt_out"  # the window's opt-out witness, kept because it decides
AVAILABILITIES: Final = (PRESENT, NO_SIGNAL, UNWEIGHTED, MODEL_INACTIVE, OPT_OUT)

# Which rule decided.
RULE_OPT_OUT: Final = "opt_out"
RULE_NO_VALID_INPUT: Final = "no_valid_input"
RULE_CONFLICT: Final = "conflict"
RULE_CALIBRATION_MISSING: Final = "calibration_missing"
RULE_BAND: Final = "band"

STOP_DECISION: Final = Decision(DecisionStatus.DECIDED, EngineResolution.NOT_INTERESTED, True)


@dataclass(frozen=True, slots=True)
class FusionInput:
    """One scored assessment of the window. `key` is its id: identity, and the last
    tie-break between two communications of one channel at the same event time."""

    key: str
    channel: str
    event_time: datetime
    score: float  # the model's raw score (a guard's is the rule's)
    score_used: float  # what the band reads
    score_kind: str = RAW
    opt_out: bool = False
    no_signal: bool = False  # a bare reply
    review_reason: str = ""
    # An opt-out the window holds by its receipt, its event time outside the window: a
    # witness of rule 1, never its channel's representative.
    witness_only: bool = False
    # The model version that judged it is no longer active (ADR-0030): its score counts
    # for nothing. Never a guard's: an opt-out or a bare reply needs no model.
    model_inactive: bool = False

    def __post_init__(self) -> None:
        if self.witness_only and not self.opt_out:
            msg = "only an opt-out is a window's witness by its receipt"
            raise ValueError(msg)
        if self.model_inactive and (self.opt_out or self.no_signal):
            msg = "a guard's input needs no model"
            raise ValueError(msg)
        if self.channel not in CHANNELS:
            msg = f"unknown channel {self.channel!r}"
            raise ValueError(msg)
        if self.score_kind not in (RAW, CALIBRATED):
            msg = f"unknown score kind {self.score_kind!r}"
            raise ValueError(msg)
        if not (math.isfinite(self.score) and math.isfinite(self.score_used)):
            msg = "an input's scores are finite numbers"
            raise ValueError(msg)
        if self.review_reason not in ("", CALIBRATION_MISSING, CALIBRATION_MISSING_FOR_STYLE):
            msg = f"unknown review reason {self.review_reason!r}"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class FusionPolicy:
    """What a policy version says about fusing (with its band and threshold)."""

    params: PolicyParams = field(default_factory=PolicyParams)
    method: str = AVERAGE
    weights: Mapping[str, float] = field(default_factory=dict)
    expected_channels: tuple[str, ...] = ()
    within_channel: str = LATEST
    review_on_conflict: bool = True
    # `learned`'s numbers (slice 4.9); a policy that fuses otherwise ignores them.
    learned: LearnedFusion | None = None

    def __post_init__(self) -> None:
        if self.method not in FUSION_METHODS:
            msg = f"unknown fusion {self.method!r}"
            raise ValueError(msg)
        if self.method == LEARNED and self.learned is None:
            msg = "a learned fusion needs its numbers"
            raise ValueError(msg)
        if self.within_channel not in WITHIN_CHANNEL:
            msg = f"unknown within-channel rule {self.within_channel!r}"
            raise ValueError(msg)
        if problem := weights_problem(self.weights):
            raise ValueError(problem)
        if problem := expected_channels_problem(self.expected_channels):
            raise ValueError(problem)

    def weight_of(self, channel: str) -> float:
        if self.method == AVERAGE:
            return DEFAULT_WEIGHT
        if self.learned is not None and self.method == LEARNED:
            return DEFAULT_WEIGHT if channel in self.learned.channels else 0.0
        return float(self.weights.get(channel, DEFAULT_WEIGHT))


@dataclass(frozen=True, slots=True)
class UsedInput:
    """An input as the decision used it: its renormalized weight (the weights of the
    inputs that count sum to 1, and the fused score is their weighted sum) and what it
    was to the fused score."""

    input: FusionInput
    weight: float
    availability: str


@dataclass(frozen=True, slots=True)
class Fused:
    decision: Decision
    rule: str
    # The fused score the band read; None when no input counted.
    score_used: float | None
    # The same weights over the raw scores: what the decision stores (ADR-0031).
    aggregate_score: float
    inputs: tuple[UsedInput, ...]
    missing_channels: tuple[str, ...]
    conflict: bool


# What a refusal says of a name that is no channel: never the name, which the caller wrote.
_UNKNOWN_CHANNEL: Final = f"names a channel other than {', '.join(CHANNELS)}"


def weights_problem(weights: Mapping[str, float]) -> str:
    """Why these channel weights cannot be a policy's, or "": known channels, numbers
    each 0 or from `WEIGHT_MIN` to `WEIGHT_MAX`, and not every channel at 0 (an unnamed
    one weighs 1)."""
    for channel, weight in weights.items():
        if channel not in CHANNELS:
            return _UNKNOWN_CHANNEL
        if isinstance(weight, bool) or not isinstance(weight, int | float):
            return f"the weight of {channel} is not a number"
        # The bounds first: an int past float range compares exactly, and `isfinite`
        # would raise on it.
        if not (weight == 0 or WEIGHT_MIN <= weight <= WEIGHT_MAX) or not math.isfinite(weight):
            return (
                f"the weight of {channel} must be 0 or a number from {WEIGHT_MIN:g} "
                f"to {WEIGHT_MAX:g}"
            )
    if all(weights.get(channel, DEFAULT_WEIGHT) == 0 for channel in CHANNELS):
        return "the weights cannot all be 0"
    return ""


def expected_channels_problem(channels: Sequence[str]) -> str:
    """Why these cannot be a policy's expected channels, or "": known, each once."""
    for channel in channels:
        if channel not in CHANNELS:
            return _UNKNOWN_CHANNEL
    if len(set(channels)) != len(channels):
        return "a channel is expected once"
    return ""


def input_score(
    *,
    score: float,
    calibrated_score: float | None,
    guarded: bool,
    score_kind: str,
    policy_model: bool,
) -> tuple[float, str, str]:
    """The score a policy's band reads from one assessment, which score it is, and
    ADR-0031's review code when it could not read the one it names: a guard's score and
    a raw policy read the raw score; a calibrated policy reads the calibrated one, or
    keeps the raw one with `calibration_missing` (`_for_style` when the assessment's
    version is the policy's own model, which has a calibration for its own style)."""
    if score_kind not in (RAW, CALIBRATED):
        msg = f"unknown score kind {score_kind!r}"
        raise ValueError(msg)
    if guarded or score_kind == RAW:
        return score, RAW, ""
    if calibrated_score is not None:
        return calibrated_score, CALIBRATED, ""
    return score, RAW, CALIBRATION_MISSING_FOR_STYLE if policy_model else CALIBRATION_MISSING


def fuse(candidates: Sequence[FusionInput], policy: FusionPolicy) -> Fused:
    """The window's decision from its candidates under the policy (the rules above)."""
    if len({c.key for c in candidates}) != len(candidates):
        msg = "a candidate appears once"
        raise ValueError(msg)
    by_channel = _by_channel([c for c in candidates if not c.witness_only])
    speakers = {
        channel: representatives(found, policy.within_channel)
        for channel, found in by_channel.items()
    }
    weighted = _weights(speakers, policy)
    chosen = {c.key for found in speakers.values() for c in found}
    others = [c for c in _newest_first(candidates) if c.opt_out and c.key not in chosen]
    witness = [UsedInput(others[0], 0.0, OPT_OUT)] if others else []
    inputs = _ordered([*weighted, *witness])
    channels = {used.input.channel for used in inputs}
    missing = tuple(c for c in policy.expected_channels if c not in channels)
    counted = [used for used in inputs if used.availability == PRESENT]
    aggregate, fused = _fused_scores(counted, policy)

    def result(decision: Decision, rule: str, *, conflict: bool = False) -> Fused:
        return Fused(
            decision=decision,
            rule=rule,
            score_used=fused,
            aggregate_score=aggregate,
            inputs=inputs,
            missing_channels=missing,
            conflict=conflict,
        )

    if any(c.opt_out for c in candidates):
        return result(STOP_DECISION, RULE_OPT_OUT)
    if fused is None:
        return result(REVIEW, RULE_NO_VALID_INPUT)
    conflict = _conflicting(counted, policy.params)
    if conflict and policy.review_on_conflict:
        return result(REVIEW, RULE_CONFLICT, conflict=True)
    calibration_missing = any(used.input.review_reason for used in counted)
    decision = engine_decision(
        label_for_score(fused, policy.params),
        fused,
        policy.params,
        calibration_missing=calibration_missing,
    )
    rule = RULE_CALIBRATION_MISSING if calibration_missing else RULE_BAND
    return result(decision, rule, conflict=conflict)


def _fused_scores(counted: Sequence[UsedInput], policy: FusionPolicy) -> tuple[float, float | None]:
    """The aggregate (raw scale) and the fused score the band reads (None: no input
    counts): the weighted sums, or under `learned` its function of the channels' scores."""
    if not counted:
        return NO_SIGNAL_SCORE, None
    learned = policy.learned if policy.method == LEARNED else None
    if learned is not None:
        raw, used = channel_scores(counted, raw=True), channel_scores(counted, raw=False)
        return learned.score(raw), learned.score(used)
    return _clamped(counted, raw=True), _clamped(counted, raw=False)


def _newest_first(candidates: Sequence[FusionInput]) -> list[FusionInput]:
    """Newest event first; at one event time, the later key (assessment ids are
    time-ordered) first."""
    return sorted(candidates, key=lambda c: (c.event_time, c.key), reverse=True)


def _by_channel(candidates: Sequence[FusionInput]) -> dict[str, list[FusionInput]]:
    found: dict[str, list[FusionInput]] = {}
    for candidate in _newest_first(candidates):
        found.setdefault(candidate.channel, []).append(candidate)
    return found


def representatives(found: Sequence[FusionInput], within_channel: str) -> list[FusionInput]:
    """A channel's representatives, from its candidates newest first (the specification
    of `communications.selectors.window_assessments`'s per-channel rank): its newest with a
    usable score (`latest`) or its newest `MEAN_INPUTS_PER_CHANNEL` with one (`mean`);
    its newest candidate when it has none (a bare reply, or a score of a model no longer
    active), so the channel is present without a score."""
    speaking = [c for c in found if usable(c)]
    if not speaking:
        return list(found[:1])
    return speaking[:1] if within_channel == LATEST else speaking[:MEAN_INPUTS_PER_CHANNEL]


def usable(candidate: FusionInput) -> bool:
    """A signal, and a guard's or an active model version's score. The specification of
    its SQL twin, `communications.selectors.window_assessments`'s `unusable`; a property
    test holds the two equal (`tests/integration/test_window_candidates.py`)."""
    return not (candidate.no_signal or candidate.model_inactive)


def _weights(
    speakers: Mapping[str, Sequence[FusionInput]], policy: FusionPolicy
) -> list[UsedInput]:
    """Each representative with its renormalized weight: a channel's weight over the
    weights of the channels with a usable score, split evenly among the channel's
    usable inputs (one, under `latest`). The weights are first divided by the largest,
    so no total can overflow (each is at most 1, and there are four channels)."""
    live_by_channel = {
        channel: [c for c in found if usable(c)]
        for channel, found in speakers.items()
        if policy.weight_of(channel) > 0
    }
    largest = max((policy.weight_of(channel) for channel in live_by_channel), default=1.0)
    total = math.fsum(
        policy.weight_of(channel) / largest for channel, found in live_by_channel.items() if found
    )
    used: list[UsedInput] = []
    for channel, found in speakers.items():
        share = policy.weight_of(channel) / largest
        live = live_by_channel.get(channel, [])
        for candidate in found:
            if candidate.no_signal:
                used.append(UsedInput(candidate, 0.0, NO_SIGNAL))
            elif candidate.model_inactive:
                used.append(UsedInput(candidate, 0.0, MODEL_INACTIVE))
            else:
                weight = share / total / len(live) if share > 0 and total > 0 and live else 0.0
                # A weight that rounds to 0 counts for nothing, as a channel weighing 0.
                used.append(UsedInput(candidate, weight, PRESENT if weight > 0 else UNWEIGHTED))
    return used


def _ordered(used: Sequence[UsedInput]) -> tuple[UsedInput, ...]:
    """Inputs by channel, newest first within one."""
    newest = {c.key: i for i, c in enumerate(_newest_first([u.input for u in used]))}
    return tuple(sorted(used, key=lambda u: (u.input.channel, newest[u.input.key])))


def _clamped(counted: Sequence[UsedInput], *, raw: bool) -> float:
    """The weighted sum of the counted inputs' scores, held between their smallest and
    largest (the sum's rounding can step a hair outside); the no-signal score when
    none counts."""
    if not counted:
        return NO_SIGNAL_SCORE
    scores = [used.input.score if raw else used.input.score_used for used in counted]
    total = math.fsum(used.weight * s for used, s in zip(counted, scores, strict=True))
    return min(max(total, min(scores)), max(scores))


def channel_scores(counted: Sequence[UsedInput], *, raw: bool = False) -> dict[str, float]:
    """Each counted channel's score: its counted inputs' mean (the inputs of one channel
    always weigh the same), so a channel heard once is exactly its one input's score;
    held between their smallest and largest; the raw scores with `raw`, else the scores
    the band reads."""
    by_channel: dict[str, list[float]] = {}
    for given in counted:
        if given.weight > 0:
            score = given.input.score if raw else given.input.score_used
            by_channel.setdefault(given.input.channel, []).append(score)
    found: dict[str, float] = {}
    for channel, scores in by_channel.items():
        mean = scores[0] if len(scores) == 1 else math.fsum(scores) / len(scores)
        found[channel] = min(max(mean, min(scores)), max(scores))
    return found


def _conflicting(counted: Sequence[UsedInput], params: PolicyParams) -> bool:
    """An INTERESTED and a DISENGAGED channel among those whose band could read them,
    each channel's score its representative's (or its inputs' mean under `mean`), never
    rebuilt from the weights, so a score on a band's edge keeps its side."""
    readable = [used for used in counted if not used.input.review_reason]
    labels = {label_for_score(score, params) for score in channel_scores(readable).values()}
    return Label.INTERESTED in labels and Label.DISENGAGED in labels


# ---- learned fusion (slice 4.9) -------------------------------------------------------

LEARNED_SCHEMA: Final = 1
# The channels a fusion run fits over (H3): a policy's numbers may name any known channels.
LEARNED_CHANNELS: Final = ("call", "email", "form")
LEARNED_BOUND: Final = 1e3  # each number's largest size
ABSENT_SCORE: Final = 0.5  # what an absent channel's score enters as, its presence 0
LEARNED_KEYS: Final = frozenset(
    {"schema", "channels", "intercept", "score", "presence", "fitted_by"}
)


def sigmoid(z: float) -> float:
    """`1 / (1 + e^-z)`, computed without overflow for any finite `z`: the exponent is
    never positive."""
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    e = math.exp(z)
    return e / (1.0 + e)


@dataclass(frozen=True, slots=True)
class LearnedFusion:
    """A learned fusion's numbers: per named channel a score and a presence coefficient,
    and the intercept (`2 * len(channels) + 1` numbers; seven over three channels), and
    the run that fitted them (`fitted_by`, a run id, or "" when stated by hand). Immutable:
    the coefficients are read-only mappings."""

    channels: tuple[str, ...]
    intercept: float
    score_coef: Mapping[str, float]
    presence_coef: Mapping[str, float]
    fitted_by: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "channels", tuple(self.channels))
        object.__setattr__(self, "score_coef", MappingProxyType(dict(self.score_coef)))
        object.__setattr__(self, "presence_coef", MappingProxyType(dict(self.presence_coef)))
        if problem := learned_problem(self.as_config()):
            raise ValueError(problem)

    def as_config(self) -> dict[str, object]:
        """The block a policy version stores under `config["learned"]`."""
        return {
            "schema": LEARNED_SCHEMA,
            "channels": list(self.channels),
            "intercept": self.intercept,
            "score": {channel: self.score_coef[channel] for channel in self.score_coef},
            "presence": {channel: self.presence_coef[channel] for channel in self.presence_coef},
            "fitted_by": self.fitted_by,
        }

    def features(self, scores: Mapping[str, float]) -> list[float]:
        """The regression's inputs from the named channels' scores (a channel absent
        from `scores` is absent): each channel's score in the channels' order, then each
        one's presence."""
        return [
            *(float(scores.get(channel, ABSENT_SCORE)) for channel in self.channels),
            *(1.0 if channel in scores else 0.0 for channel in self.channels),
        ]

    def logit(self, scores: Mapping[str, float]) -> float:
        terms = [self.intercept]
        for channel in self.channels:
            present = channel in scores
            terms.append(self.score_coef[channel] * float(scores.get(channel, ABSENT_SCORE)))
            terms.append(self.presence_coef[channel] * (1.0 if present else 0.0))
        return math.fsum(terms)

    def score(self, scores: Mapping[str, float]) -> float:
        """The fused score: the sigmoid of the intercept plus each named channel's score
        and presence terms. A channel the numbers do not name is ignored."""
        return sigmoid(self.logit(scores))


def _number_problem(value: object, what: str) -> str:
    """Why `value` is not a learned number, or "". The bound is compared first: an int
    past float range compares exactly, where `isfinite` would raise on it."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return f"{what} is not a number"
    if not -LEARNED_BOUND <= value <= LEARNED_BOUND or not math.isfinite(value):
        return f"{what} must be a finite number from {-LEARNED_BOUND:g} to {LEARNED_BOUND:g}"
    return ""


def _run_id_problem(value: object) -> str:
    if not isinstance(value, str):
        return "fitted_by is not a string"
    if value == "":
        return ""
    try:
        if str(uuid.UUID(value)) == value:
            return ""
    except ValueError:
        pass
    return "fitted_by is a run id or blank"


def learned_problem(value: object) -> str:
    """Why `value` cannot be a policy's learned numbers, or "": an object of exactly
    `schema` (1), `channels` (known channels, each once, at least one), `intercept`,
    `score` and `presence` (an object each, naming exactly those channels) and
    `fitted_by` (a run id, or blank), every number finite and at most 1e3 in size. A
    refusal never quotes what the caller wrote."""
    if not isinstance(value, Mapping):
        return "the learned numbers are an object"
    if any(not isinstance(key, str) for key in value) or set(value) != LEARNED_KEYS:
        return "the learned numbers are exactly " + ", ".join(sorted(LEARNED_KEYS))
    if type(value["schema"]) is not int or value["schema"] != LEARNED_SCHEMA:
        return f"the learned numbers' schema is {LEARNED_SCHEMA}"
    channels = value["channels"]
    return (
        _channels_problem(channels)
        or _number_problem(value["intercept"], "the intercept")
        or _coefficients_problem(value, channels)
        or _run_id_problem(value["fitted_by"])
    )


def _channels_problem(channels: object) -> str:
    if not isinstance(channels, list) or not channels:
        return "the learned channels are a list of at least one channel"
    if any(not isinstance(channel, str) or channel not in CHANNELS for channel in channels):
        return _UNKNOWN_CHANNEL
    if len(set(channels)) != len(channels):
        return "a learned channel is named once"
    return ""


def _coefficients_problem(value: Mapping[str, object], channels: object) -> str:
    assert isinstance(channels, list)  # noqa: S101 - _channels_problem checked it
    for part in ("score", "presence"):
        coefficients = value[part]
        if (
            not isinstance(coefficients, Mapping)
            or any(not isinstance(key, str) for key in coefficients)
            or set(coefficients) != set(channels)
        ):
            return f"{part} names exactly the learned channels"
        for channel in channels:
            if problem := _number_problem(coefficients[channel], f"the {part} of {channel}"):
                return problem
    return ""


def learned_from_config(value: object) -> LearnedFusion | None:
    """The learned numbers a policy's `config["learned"]` holds, or None when it holds
    none that `learned_problem` accepts. Total: whatever JSON (or Python) value it is
    given, it answers, and never raises."""
    if learned_problem(value):
        return None
    assert isinstance(value, Mapping)  # noqa: S101 - learned_problem checked it
    channels = tuple(str(channel) for channel in value["channels"])
    return LearnedFusion(
        channels=channels,
        intercept=float(value["intercept"]),
        score_coef={channel: float(value["score"][channel]) for channel in channels},
        presence_coef={channel: float(value["presence"][channel]) for channel in channels},
        fitted_by=str(value["fitted_by"]),
    )


def same_learned(a: LearnedFusion, b: LearnedFusion, *, tolerance: float = 1e-9) -> bool:
    """Whether two learned fusions are the same numbers over the same channels, read
    back from JSON (each number within `tolerance`), fitted by the same run."""
    if (a.channels, a.fitted_by) != (b.channels, b.fitted_by):
        return False
    pairs = [(a.intercept, b.intercept)]
    for channel in a.channels:
        pairs.append((a.score_coef[channel], b.score_coef[channel]))
        pairs.append((a.presence_coef[channel], b.presence_coef[channel]))
    return all(math.isclose(x, y, rel_tol=0.0, abs_tol=tolerance) for x, y in pairs)

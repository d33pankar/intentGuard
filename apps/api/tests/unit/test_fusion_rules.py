"""The fused decision over a window's channels (ADR-0035, `domain/fusion.py`): the spec's
ten decision-engine cases (section 13), one test each, and the properties the rules
hold over random windows."""

from __future__ import annotations

import dataclasses
import itertools
import math
import random
from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from intentguard.communications.models import Channel
from intentguard.domain.decisions import REVIEW, PolicyParams, engine_decision, label_for_score
from intentguard.domain.fusion import (
    AVERAGE,
    CALIBRATED,
    CALIBRATION_MISSING,
    CALIBRATION_MISSING_FOR_STYLE,
    CHANNELS,
    MEAN,
    MEAN_INPUTS_PER_CHANNEL,
    MODEL_INACTIVE,
    NO_SIGNAL,
    NO_SIGNAL_SCORE,
    OPT_OUT,
    PRESENT,
    RAW,
    RULE_BAND,
    RULE_CALIBRATION_MISSING,
    RULE_CONFLICT,
    RULE_NO_VALID_INPUT,
    RULE_OPT_OUT,
    STOP_DECISION,
    UNWEIGHTED,
    WEIGHT_MAX,
    WEIGHT_MIN,
    WEIGHTED,
    Fused,
    FusionInput,
    FusionPolicy,
    expected_channels_problem,
    fuse,
    input_score,
    weights_problem,
)
from intentguard.domain.labels import DecisionStatus, EngineResolution, Label
from intentguard.scoring.pipeline import BARE_REPLY_SCORE

T0 = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
CONTINUE = (DecisionStatus.DECIDED, EngineResolution.INTERESTED, False)
STOP = (DecisionStatus.DECIDED, EngineResolution.NOT_INTERESTED, True)
IN_REVIEW = (DecisionStatus.REQUIRES_REVIEW, None, None)
_keys = itertools.count()


def given_(
    channel: str,
    score: float,
    *,
    hours: int = 0,
    used: float | None = None,
    opt_out: bool = False,
    no_signal: bool = False,
    review_reason: str = "",
    witness_only: bool = False,
) -> FusionInput:
    return FusionInput(
        key=f"a{next(_keys):06d}",
        channel=channel,
        event_time=T0 + timedelta(hours=hours),
        score=score,
        score_used=score if used is None else used,
        score_kind=CALIBRATED if used is not None else RAW,
        opt_out=opt_out,
        no_signal=no_signal,
        review_reason=review_reason,
        witness_only=witness_only,
    )


def outcome(fused: Fused) -> tuple[object, object, object]:
    d = fused.decision
    return (d.status, d.engine_resolution, d.to_stop)


# ---- the ten cases ----------------------------------------------------------------------


def test_single_call() -> None:
    call = given_("call", 0.8)

    fused = fuse([call], FusionPolicy())

    assert outcome(fused) == CONTINUE and fused.rule == RULE_BAND
    assert fused.score_used == fused.aggregate_score == 0.8
    assert [(u.input, u.weight, u.availability) for u in fused.inputs] == [(call, 1.0, PRESENT)]


def test_call_plus_email() -> None:
    fused = fuse([given_("call", 0.8), given_("email", 0.7, hours=1)], FusionPolicy())

    assert outcome(fused) == CONTINUE
    assert fused.score_used == pytest.approx(0.75)
    assert [(u.input.channel, u.weight) for u in fused.inputs] == [("call", 0.5), ("email", 0.5)]


def test_all_three_channels() -> None:
    inputs = [given_("call", 0.9), given_("email", 0.7, hours=1), given_("form", 0.8, hours=2)]

    fused = fuse(inputs, FusionPolicy())

    assert fused.score_used == pytest.approx(0.8) and outcome(fused) == CONTINUE
    assert sorted(u.input.channel for u in fused.inputs) == ["call", "email", "form"]
    assert [u.weight for u in fused.inputs] == pytest.approx([1 / 3] * 3)


def test_missing_email_and_feedback() -> None:
    """The absent channels are reported and left out, never counted as zero."""
    policy = FusionPolicy(expected_channels=("call", "email", "form"))

    fused = fuse([given_("call", 0.8)], policy)

    assert fused.missing_channels == ("email", "form")
    assert fused.score_used == 0.8 and outcome(fused) == CONTINUE


def test_no_valid_channels() -> None:
    empty = fuse([], FusionPolicy())
    bare = fuse([given_("call", BARE_REPLY_SCORE, no_signal=True)], FusionPolicy())

    for fused in (empty, bare):
        assert outcome(fused) == IN_REVIEW and fused.rule == RULE_NO_VALID_INPUT
        assert fused.score_used is None and fused.aggregate_score == NO_SIGNAL_SCORE
    assert [(u.weight, u.availability) for u in bare.inputs] == [(0.0, NO_SIGNAL)]
    assert NO_SIGNAL_SCORE == BARE_REPLY_SCORE  # the pipeline's no-signal value


def test_conflicting_channels() -> None:
    """An INTERESTED and a DISENGAGED channel is a review, whatever the fused score
    (0.65 would continue)."""
    inputs = [given_("call", 0.95), given_("email", 0.35, hours=1)]

    fused = fuse(inputs, FusionPolicy())
    allowed = fuse(inputs, FusionPolicy(review_on_conflict=False))

    assert fused.score_used == pytest.approx(0.65)
    assert outcome(fused) == IN_REVIEW and fused.rule == RULE_CONFLICT and fused.conflict
    assert outcome(allowed) == CONTINUE and allowed.conflict and allowed.rule == RULE_BAND


def test_threshold_boundary() -> None:
    """A fused score on the threshold continues; just under it, a review."""
    params = PolicyParams(threshold=0.625, review_low=0.4, review_high=0.625)
    on = fuse([given_("call", 0.5), given_("email", 0.75, hours=1)], FusionPolicy(params=params))
    under = fuse(
        [given_("call", 0.5), given_("email", 0.74, hours=1)],
        FusionPolicy(params=params),
    )

    assert on.score_used == 0.625 and outcome(on) == CONTINUE
    assert under.score_used == pytest.approx(0.62) and outcome(under) == IN_REVIEW


def test_review_band() -> None:
    fused = fuse([given_("call", 0.45), given_("email", 0.55, hours=1)], FusionPolicy())

    assert fused.score_used == pytest.approx(0.5) and outcome(fused) == IN_REVIEW
    assert fused.rule == RULE_BAND and not fused.conflict


def test_late_arrival_changes_the_inputs() -> None:
    """An email that arrives after the call joins the window: new inputs, a new score
    and here a new outcome; the call alone continued."""
    call = given_("call", 0.7)
    before = fuse([call], FusionPolicy())
    late = given_("email", 0.2, hours=-3)  # sent before the call, scored after it

    after = fuse([call, late], FusionPolicy())

    assert outcome(before) == CONTINUE
    assert {u.input.key for u in after.inputs} == {call.key, late.key}
    assert after.score_used == pytest.approx(0.45) and outcome(after) == IN_REVIEW


def test_opt_out_is_a_separate_rule() -> None:
    """An opt-out stops whatever the scores, before the conflict rule; an older one in
    the window holds although its channel's newest communication is interested."""
    email = given_("email", 0.95, hours=1)
    opt_out = given_("call", 0.1, opt_out=True)
    newer_call = given_("call", 0.9, hours=2)

    fused = fuse([email, opt_out, newer_call], FusionPolicy())

    assert outcome(fused) == STOP and fused.rule == RULE_OPT_OUT and not fused.conflict
    by_key = {u.input.key: u for u in fused.inputs}
    assert by_key[opt_out.key].availability == OPT_OUT and by_key[opt_out.key].weight == 0
    assert by_key[newer_call.key].availability == PRESENT
    assert fused.score_used == pytest.approx(0.925)  # the opt-out is no score: it is a rule


def test_an_opt_out_stops_before_the_conflict_rule() -> None:
    """The newest call opted out (DISENGAGED), the email is interested: a conflict too,
    but the opt-out decides first."""
    fused = fuse(
        [given_("call", 0.1, hours=2, opt_out=True), given_("email", 0.95, hours=1)],
        FusionPolicy(),
    )

    assert outcome(fused) == STOP and fused.rule == RULE_OPT_OUT


# ---- the other rules ----------------------------------------------------------------------


def test_within_a_channel_the_newest_communication_counts() -> None:
    older, newer = given_("call", 0.9), given_("call", 0.2, hours=5)

    latest = fuse([older, newer], FusionPolicy())
    mean = fuse([older, newer], FusionPolicy(within_channel=MEAN))

    assert [u.input.key for u in latest.inputs] == [newer.key] and latest.score_used == 0.2
    assert {u.input.key for u in mean.inputs} == {older.key, newer.key}
    assert mean.score_used == pytest.approx(0.55)
    assert [u.weight for u in mean.inputs] == [0.5, 0.5]


def test_a_newer_bare_reply_does_not_erase_its_channels_signal() -> None:
    """`latest` reads the channel's newest scored communication with a signal: the bare
    reply after the call says nothing, so the call still speaks for its channel."""
    call = given_("call", 0.9)
    inputs = [call, given_("call", 0.5, hours=3, no_signal=True), given_("email", 0.7, hours=1)]

    fused = fuse(inputs, FusionPolicy())
    mean = fuse(inputs, FusionPolicy(within_channel=MEAN))

    assert fused.score_used == pytest.approx(0.8) and outcome(fused) == CONTINUE
    assert (fused.inputs[0].input.key, fused.inputs[0].availability) == (call.key, PRESENT)
    assert [u.input.channel for u in fused.inputs] == ["call", "email"]
    assert mean.inputs == fused.inputs  # the bare reply is not a mean's input either


def test_a_bare_reply_represents_its_channel_only_when_it_has_nothing_else() -> None:
    bare = given_("call", 0.5, no_signal=True)

    fused = fuse([bare, given_("email", 0.7, hours=1)], FusionPolicy())

    assert (fused.inputs[0].input.key, fused.inputs[0].availability) == (bare.key, NO_SIGNAL)
    assert fused.score_used == 0.7


def test_a_score_whose_model_is_no_longer_active_counts_for_nothing() -> None:
    """ADR-0030: an inactive version never decides. The older active call speaks for the
    channel; alone, the inactive one leaves no valid input. A guard's input needs no
    model, so it is never inactive."""
    active = given_("call", 0.9)
    inactive = dataclasses.replace(given_("call", 0.1, hours=2), model_inactive=True)

    both = fuse([active, inactive], FusionPolicy())
    alone = fuse([inactive], FusionPolicy())

    assert [u.input.key for u in both.inputs] == [active.key] and outcome(both) == CONTINUE
    assert alone.rule == RULE_NO_VALID_INPUT
    assert [(u.weight, u.availability) for u in alone.inputs] == [(0.0, MODEL_INACTIVE)]
    with pytest.raises(ValueError, match="guard"):
        dataclasses.replace(given_("call", 0.1, opt_out=True), model_inactive=True)


def test_mean_reads_at_most_its_cap_per_channel() -> None:
    calls = [given_("call", 0.9, hours=h) for h in range(MEAN_INPUTS_PER_CHANNEL + 5)]

    fused = fuse(calls, FusionPolicy(within_channel=MEAN))

    assert len(fused.inputs) == MEAN_INPUTS_PER_CHANNEL
    newest = sorted(calls, key=lambda c: c.event_time)[-MEAN_INPUTS_PER_CHANNEL:]
    assert {u.input.key for u in fused.inputs} == {c.key for c in newest}


def test_one_opt_out_witness_stands_for_the_window() -> None:
    """However many opt-outs a window holds, one is kept beside the representatives:
    the newest by event time. One received in the window but sent before it is only
    ever a witness, never its channel's representative."""
    newest_call = given_("call", 0.9, hours=50)
    opt_outs = [given_("call", 0.1, hours=h, opt_out=True) for h in range(10)]
    by_receipt = given_("email", 0.1, hours=-500, opt_out=True, witness_only=True)

    fused = fuse([newest_call, *opt_outs, by_receipt], FusionPolicy())
    alone = fuse([given_("call", 0.9), by_receipt], FusionPolicy())

    assert outcome(fused) == STOP
    assert [(u.input.key, u.availability) for u in fused.inputs] == [
        (newest_call.key, PRESENT),
        (opt_outs[-1].key, OPT_OUT),
    ]
    assert outcome(alone) == STOP and alone.missing_channels == ()
    assert [(u.input.channel, u.availability) for u in alone.inputs] == [
        ("call", PRESENT),
        ("email", OPT_OUT),
    ]
    with pytest.raises(ValueError, match="opt-out"):
        given_("call", 0.9, witness_only=True)


def test_weighted_renormalizes_over_the_channels_present() -> None:
    policy = FusionPolicy(method=WEIGHTED, weights={"call": 3.0, "email": 1.0, "form": 0.0})
    inputs = [given_("call", 0.8), given_("email", 0.4, hours=1), given_("form", 0.0, hours=2)]

    fused = fuse(inputs, policy)
    call_alone = fuse([given_("call", 0.8), given_("form", 0.0, hours=2)], policy)

    assert fused.score_used == pytest.approx(0.7)
    assert {u.input.channel: (u.weight, u.availability) for u in fused.inputs} == {
        "call": (0.75, PRESENT),
        "email": (0.25, PRESENT),
        "form": (0.0, UNWEIGHTED),
    }
    assert call_alone.score_used == 0.8
    # `average` reads no weights.
    assert fuse(inputs, FusionPolicy(weights=policy.weights)).score_used == pytest.approx(0.4)


def test_a_window_whose_channels_all_weigh_zero_has_no_valid_input() -> None:
    policy = FusionPolicy(method=WEIGHTED, weights={"call": 0.0})

    fused = fuse([given_("call", 0.9)], policy)

    assert outcome(fused) == IN_REVIEW and fused.rule == RULE_NO_VALID_INPUT


def test_a_missing_calibration_sends_the_window_to_review_and_takes_no_side() -> None:
    calibrated = given_("call", 0.4, used=0.9)
    missing = given_("email", 0.1, hours=1, review_reason=CALIBRATION_MISSING)

    fused = fuse([calibrated, missing], FusionPolicy())

    assert outcome(fused) == IN_REVIEW and fused.rule == RULE_CALIBRATION_MISSING
    assert not fused.conflict  # the email's raw score is not read against the band
    assert fused.aggregate_score == pytest.approx(0.25)  # the raw scale: (0.4 + 0.1) / 2
    assert fused.score_used == pytest.approx(0.5)


def test_input_score_reads_what_the_policy_names() -> None:
    def read(**fields: object) -> tuple[float, str, str]:
        base: dict[str, object] = {
            "score": 0.4,
            "calibrated_score": 0.7,
            "guarded": False,
            "score_kind": CALIBRATED,
            "policy_model": True,
        }
        return input_score(**{**base, **fields})  # type: ignore[arg-type]

    assert read() == (0.7, CALIBRATED, "")
    assert read(score_kind=RAW) == (0.4, RAW, "")
    assert read(guarded=True) == (0.4, RAW, "")
    assert read(calibrated_score=None) == (0.4, RAW, CALIBRATION_MISSING_FOR_STYLE)
    assert read(calibrated_score=None, policy_model=False) == (0.4, RAW, CALIBRATION_MISSING)
    with pytest.raises(ValueError, match="score kind"):
        read(score_kind="sigmoid")


def test_the_policy_refuses_what_cannot_fuse() -> None:
    assert weights_problem({}) == ""
    assert weights_problem({"call": 0.0}) == ""  # the others weigh 1
    assert "all be 0" in weights_problem(dict.fromkeys(CHANNELS, 0.0))
    assert weights_problem({"sms": 1.0}) == "names a channel other than call, email, chat, form"
    for bad in (-1.0, math.inf, WEIGHT_MAX * 2, WEIGHT_MIN / 2, 5e-324):
        assert "0 or a number from 1e-06 to 1e+06" in weights_problem({"call": bad})
    assert weights_problem({"call": WEIGHT_MAX, "email": WEIGHT_MIN, "form": 0.0}) == ""
    assert "not a number" in weights_problem({"call": True})
    assert expected_channels_problem(["call", "email"]) == ""
    assert "once" in expected_channels_problem(["call", "call"])
    assert expected_channels_problem(["fax"]).startswith("names a channel other than")
    with pytest.raises(ValueError, match="fusion"):
        FusionPolicy(method="learned")
    with pytest.raises(ValueError, match="within-channel"):
        FusionPolicy(within_channel="max")


def test_the_channels_are_the_ingest_channels() -> None:
    assert set(CHANNELS) == set(Channel.values)


# ---- properties ---------------------------------------------------------------------------

# Thousandths: no subnormal score makes "strictly lower" a matter of rounding.
scores = st.integers(min_value=0, max_value=1000).map(lambda i: i / 1000)
weights_drawn = st.just(0.0) | st.integers(min_value=1, max_value=1000).map(lambda i: i / 100)


@st.composite
def bands(draw: st.DrawFn) -> PolicyParams:
    low, threshold, high = sorted(draw(st.lists(scores, min_size=3, max_size=3)))
    return PolicyParams(threshold=threshold, review_low=low, review_high=high)


@st.composite
def candidates(draw: st.DrawFn, *, opt_outs: bool = False) -> list[FusionInput]:
    found = []
    for i in range(draw(st.integers(min_value=0, max_value=6))):
        score = draw(scores)
        found.append(
            FusionInput(
                key=f"k{i:03d}",
                channel=draw(st.sampled_from(CHANNELS)),
                event_time=T0 + timedelta(minutes=draw(st.integers(0, 50_000))),
                score=score,
                score_used=draw(scores),
                opt_out=opt_outs and draw(st.booleans()),
                no_signal=draw(st.booleans()) and draw(st.booleans()),
            )
        )
    return found


@st.composite
def policies(draw: st.DrawFn) -> FusionPolicy:
    weights = draw(st.dictionaries(st.sampled_from(CHANNELS), weights_drawn, max_size=4))
    if weights_problem(weights):
        weights = {}
    return FusionPolicy(
        params=draw(bands()),
        method=draw(st.sampled_from([AVERAGE, WEIGHTED])),
        weights=weights,
        within_channel=draw(st.sampled_from(["latest", MEAN])),
        review_on_conflict=draw(st.booleans()),
    )


def _counted(fused: Fused) -> list[FusionInput]:
    return [u.input for u in fused.inputs if u.availability == PRESENT]


@given(found=candidates(opt_outs=True), policy=policies())
def test_the_fused_score_lies_between_the_smallest_and_largest_input(
    found: list[FusionInput], policy: FusionPolicy
) -> None:
    fused = fuse(found, policy)
    counted = _counted(fused)

    if fused.score_used is None:
        assert not counted and fused.aggregate_score == NO_SIGNAL_SCORE
        return
    assert min(c.score_used for c in counted) <= fused.score_used
    assert fused.score_used <= max(c.score_used for c in counted)
    assert min(c.score for c in counted) <= fused.aggregate_score <= max(c.score for c in counted)
    assert math.fsum(u.weight for u in fused.inputs) == pytest.approx(1.0)


@given(found=candidates(opt_outs=True), policy=policies(), seed=st.randoms())
def test_order_does_not_matter(
    found: list[FusionInput], policy: FusionPolicy, seed: random.Random
) -> None:
    shuffled = list(found)
    seed.shuffle(shuffled)

    assert fuse(shuffled, policy) == fuse(found, policy)


@given(found=candidates(), policy=policies(), channel=st.sampled_from(CHANNELS))
def test_removing_a_channel_never_equals_adding_a_zero(
    found: list[FusionInput], policy: FusionPolicy, channel: str
) -> None:
    """A channel that is absent adds nothing; one that scored 0 pulls the score down."""
    without = fuse([c for c in found if c.channel != channel], policy)
    zero = given_(channel, 0.0, hours=1_000)  # the channel's newest
    with_zero = fuse([*[c for c in found if c.channel != channel], zero], policy)

    if without.score_used is None or without.score_used == 0 or policy.weight_of(channel) == 0:
        return
    assert with_zero.score_used is not None and with_zero.score_used < without.score_used


@given(found=candidates(), policy=policies(), k=st.integers(min_value=1, max_value=1000))
def test_weights_renormalize(found: list[FusionInput], policy: FusionPolicy, k: int) -> None:
    """Scaling every channel's weight by one factor changes nothing but rounding: the
    weights the inputs get are proportions, summing to 1 over those that count."""

    def weighted(scale: float) -> FusionPolicy:
        return FusionPolicy(
            params=policy.params,
            method=WEIGHTED,
            weights={c: policy.weights.get(c, 1.0) * scale for c in CHANNELS},
            within_channel=policy.within_channel,
        )

    plain, scaled = fuse(found, weighted(1.0)), fuse(found, weighted(k / 10))

    assert [u.input.key for u in plain.inputs] == [u.input.key for u in scaled.inputs]
    assert [u.weight for u in plain.inputs] == pytest.approx([u.weight for u in scaled.inputs])
    if plain.score_used is None:
        assert scaled.score_used is None
    else:
        assert scaled.score_used == pytest.approx(plain.score_used)
        assert math.fsum(u.weight for u in plain.inputs) == pytest.approx(1.0)


@given(
    score=scores,
    used=scores,
    params=bands(),
    opt_out=st.booleans(),
    no_signal=st.booleans(),
    missing=st.booleans(),
    policy_bits=st.tuples(st.sampled_from([AVERAGE, WEIGHTED]), st.sampled_from(["latest", MEAN])),
)
def test_one_channel_fuses_to_itself(  # noqa: PLR0917 - hypothesis's draws
    score: float,
    used: float,
    params: PolicyParams,
    opt_out: bool,
    no_signal: bool,
    missing: bool,
    policy_bits: tuple[str, str],
) -> None:
    """One assessment decides as a per-communication campaign decides it
    (`engine_decision` on the assessment's label, as the pipeline gives it)."""
    if opt_out:
        no_signal, missing = False, False  # a guard is never calibrated
    if no_signal:
        missing, score, used = False, BARE_REPLY_SCORE, BARE_REPLY_SCORE
    alone = FusionInput(
        key="only",
        channel="call",
        event_time=T0,
        score=score,
        score_used=score if missing or opt_out or no_signal else used,
        opt_out=opt_out,
        no_signal=no_signal,
        review_reason=CALIBRATION_MISSING if missing else "",
    )
    method, within = policy_bits
    fused = fuse([alone], FusionPolicy(params=params, method=method, within_channel=within))

    # The label the pipeline stores: an opt-out's DISENGAGED, a bare reply's UNCERTAIN,
    # else the band's reading of the score it read (the raw one when it had no calibration).
    label = (
        Label.DISENGAGED
        if opt_out
        else Label.UNCERTAIN
        if no_signal
        else label_for_score(alone.score_used, params)
    )
    single = engine_decision(
        label, alone.score_used, params, opt_out=opt_out, calibration_missing=missing
    )
    assert fused.decision == single
    assert fused.aggregate_score == score
    if not no_signal:
        assert fused.score_used == alone.score_used


@settings(max_examples=400)
@given(found=candidates(opt_outs=True), policy=policies())
def test_an_opt_out_always_stops(found: list[FusionInput], policy: FusionPolicy) -> None:
    fused = fuse(found, policy)

    if any(c.opt_out for c in found):
        assert fused.decision == STOP_DECISION and fused.rule == RULE_OPT_OUT
        # The lock reads the inputs: one opt-out at least is among them.
        assert any(u.input.opt_out for u in fused.inputs)
    else:
        assert fused.rule != RULE_OPT_OUT


@given(found=candidates(), params=bands())
def test_a_windowed_campaign_that_hears_only_calls_decides_on_the_newest_call(
    found: list[FusionInput], params: PolicyParams
) -> None:
    """With `latest`, calls alone decide as a per-communication campaign would on the
    newest one with a signal, or as a bare reply does when none has one (no opt-out
    among them)."""
    calls = [
        FusionInput(c.key, "call", c.event_time, c.score, c.score_used, no_signal=c.no_signal)
        for c in found
    ]
    if not calls:
        return
    by_age = sorted(calls, key=lambda c: (c.event_time, c.key))
    speaking = [c for c in by_age if not c.no_signal]
    newest = speaking[-1] if speaking else by_age[-1]

    fused = fuse(calls, FusionPolicy(params=params))

    label = Label.UNCERTAIN if newest.no_signal else label_for_score(newest.score_used, params)
    assert fused.decision == engine_decision(label, newest.score_used, params)
    assert [u.input.key for u in fused.inputs] == [newest.key]


def test_review_is_the_engines_review() -> None:
    assert fuse([], FusionPolicy()).decision is REVIEW


@pytest.mark.parametrize(
    "weights",
    [{"call": WEIGHT_MAX, "email": WEIGHT_MAX}, {"call": WEIGHT_MAX, "email": WEIGHT_MIN}],
)
def test_extreme_weights_neither_overflow_nor_divide_by_zero(weights: dict[str, float]) -> None:
    """The weights are divided by the largest before they are summed."""
    fused = fuse(
        [given_("call", 0.9), given_("email", 0.1, hours=1)],
        FusionPolicy(method=WEIGHTED, weights=weights, review_on_conflict=False),
    )

    assert fused.score_used is not None and 0.1 <= fused.score_used <= 0.9
    assert math.fsum(u.weight for u in fused.inputs) == pytest.approx(1.0)
    with pytest.raises(ValueError, match="from 1e-06 to"):
        FusionPolicy(method=WEIGHTED, weights={"call": 1.7e308, "email": 1.7e308})


def test_a_weight_that_rounds_to_nothing_counts_for_nothing() -> None:
    """Every division is guarded: a share that rounds to 0 (only a policy that skipped
    the bounds could hold one) leaves its input unweighted, never a division by 0."""
    policy = FusionPolicy(method=WEIGHTED, within_channel=MEAN)
    object.__setattr__(policy, "weights", {"call": 5e-324, "email": 1.0})
    calls = [given_("call", 0.9), given_("call", 0.1, hours=2)]

    fused = fuse([*calls, given_("email", 0.9, hours=1)], policy)
    alone = fuse(calls, policy)

    assert {u.input.channel: u.availability for u in fused.inputs} == {
        "call": UNWEIGHTED,
        "email": PRESENT,
    }
    assert fused.score_used == 0.9
    # Alone, the call channel is the largest present: renormalized, it weighs all.
    assert [u.weight for u in alone.inputs] == [0.5, 0.5] and alone.rule == RULE_BAND

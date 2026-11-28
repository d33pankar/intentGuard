import json
import math
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from intentguard.domain.decisions import PolicyParams
from intentguard.domain.labels import Label
from intentguard.domain.speakers import Scope
from intentguard.scoring.benchmark import Record, evaluate
from intentguard.scoring.pipeline import (
    BARE_REPLY_SCORE,
    GUARD_BARE_REPLY,
    GUARD_OPT_OUT,
    OPT_OUT_SCORE_CAP,
    assess,
    decided_by_guard,
    needs_model,
    prepare,
)
from intentguard.scoring.protocol import (
    NonFiniteScoreError,
    ScorerError,
    ScoreResult,
    ScorerUnavailableError,
)


class FixedScorer:
    name = "fixed"
    version = "fixed-1"
    kind = "test"
    prompt_style: str | None = "direct"
    remote = False

    def __init__(self, score: float) -> None:
        self._score = score
        self.calls: list[str] = []

    def load(self) -> None:
        return None

    def score(self, text: str) -> ScoreResult:
        self.calls.append(text)
        return ScoreResult(score=self._score, verdict=f"fixed {self._score}", prompt=("h1", "h2"))


PARAMS = PolicyParams(threshold=0.5, review_low=0.4, review_high=0.6)
HEADER = "Customer Name: Asha\nDate of Call: 2026-10-17\n---\n"


def test_prepare_strips_header_and_scopes_to_customer() -> None:
    p = prepare(HEADER + "Agent: Hello Asha!\nCustomer: Yes, send me the details please.")
    assert "Customer Name" not in p.body
    assert p.scope == Scope.CUSTOMER
    assert p.scoped == "Customer: Yes, send me the details please."
    assert [t.speaker for t in p.turns] == ["agent", "customer"]
    assert p.has_content


def test_header_only_transcript_has_no_content() -> None:
    assert not prepare(HEADER).has_content


def test_model_path_uses_the_policy_band() -> None:
    scorer = FixedScorer(0.72)
    r = assess(prepare("Customer: tell me more about the pricing"), scorer, PARAMS)
    assert r.label == Label.INTERESTED and r.score == 0.72 and r.guard is None
    assert r.evidence.prompt == ["h1", "h2"] and r.evidence.verdict == "fixed 0.72"
    assert r.model_version == "fixed-1" and r.prompt_style == "direct"
    assert r.scope == Scope.CUSTOMER and r.latency_ms >= 0
    narrow = PolicyParams(threshold=0.8, review_low=0.75, review_high=0.8)
    assert assess(prepare("Customer: tell me more"), scorer, narrow).label == Label.DISENGAGED


def test_opt_out_beats_the_model_and_the_bare_guard() -> None:
    scorer = FixedScorer(0.95)
    r = assess(prepare("Customer: Unsubscribe me."), scorer, PARAMS)
    assert r.label == Label.DISENGAGED and r.opt_out_detected and r.guard == GUARD_OPT_OUT
    assert r.score <= OPT_OUT_SCORE_CAP
    assert r.evidence.guard == GUARD_OPT_OUT and "opt-out" in r.evidence.verdict


def test_bare_reply_abstains_without_calling_the_model() -> None:
    scorer = FixedScorer(0.95)
    r = assess(prepare("Agent: Can you hear me? Customer: Yes."), scorer, PARAMS)
    assert r.label == Label.UNCERTAIN and r.insufficient_signal and r.guard == GUARD_BARE_REPLY
    assert r.score == BARE_REPLY_SCORE and scorer.calls == []


def test_unlabelled_transcript_is_scored_whole() -> None:
    r = assess(prepare("Thanks, but not right now, I'm quite busy."), FixedScorer(0.5), PARAMS)
    assert r.scope == Scope.WHOLE and r.label == Label.UNCERTAIN
    assert "busy" in [c.cue for c in r.evidence.cues]


class UnavailableScorer:
    """A model that cannot be loaded: its bundle is gone, or its version was demoted."""

    name = "gone"
    version = "gone-1"
    kind = "test"
    prompt_style: str | None = None
    remote = False

    def __init__(self) -> None:
        self.calls = 0

    def load(self) -> None:
        raise ScorerUnavailableError("the bundle could not be fetched")

    def score(self, text: str) -> ScoreResult:
        self.calls += 1
        self.load()
        raise AssertionError("unreachable")


OPT_OUT = "Customer: Stop calling me. Do not contact me again."
BARE = "Agent: Can you hear me? Customer: Yes."
JUDGED = "Customer: tell me more about the pricing"


def test_the_guards_decide_without_a_model_that_cannot_be_loaded() -> None:
    """ADR-0012: an opt-out decides with the cap for its score, a bare reply as always;
    only text the model must judge fails, with the scorer's own error."""
    scorer = UnavailableScorer()
    opt_out = assess(prepare(OPT_OUT), scorer, PARAMS)
    assert (opt_out.guard, opt_out.label, opt_out.score) == (
        GUARD_OPT_OUT,
        Label.DISENGAGED,
        OPT_OUT_SCORE_CAP,
    )
    bare = assess(prepare(BARE), scorer, PARAMS)
    assert (bare.guard, bare.score) == (GUARD_BARE_REPLY, BARE_REPLY_SCORE)
    with pytest.raises(ScorerUnavailableError):
        assess(prepare(JUDGED), scorer, PARAMS)


class FailingScorer(FixedScorer):
    """A loaded model whose inference fails: no guard hides it."""

    def score(self, text: str) -> ScoreResult:
        raise ScorerError("inference failed")


def test_a_model_that_fails_fails_an_opt_out_too() -> None:
    """Only a model that may not score now gives an opt-out the cap: a failing one fails
    the assessment, so a research run on it fails instead of recording opt-out rows."""
    with pytest.raises(ScorerError):
        assess(prepare(OPT_OUT), FailingScorer(0.9), PARAMS)
    records = [Record(id="r1", scenario="opt_out", expected="DISENGAGED", text=OPT_OUT)]
    with pytest.raises(ScorerError):
        evaluate(records, FailingScorer(0.9))
    unavailable = evaluate(records, UnavailableScorer())  # the worker's lazy scorer
    assert [(row.predicted, row.score) for row in unavailable] == [
        (Label.DISENGAGED, OPT_OUT_SCORE_CAP)
    ]


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_a_score_that_is_not_a_finite_number_never_decides(bad: float) -> None:
    """An opt-out takes the cap; text the model must judge fails with a typed error, so
    a NaN is never a review or a decision."""
    opt_out = assess(prepare(OPT_OUT), FixedScorer(bad), PARAMS)
    assert (opt_out.guard, opt_out.label, opt_out.score) == (
        GUARD_OPT_OUT,
        Label.DISENGAGED,
        OPT_OUT_SCORE_CAP,
    )
    with pytest.raises(NonFiniteScoreError) as failed:
        assess(prepare(JUDGED), FixedScorer(bad), PARAMS)
    assert failed.value.title == "The model gave a score that is not a number"


def test_a_low_opt_out_score_is_kept_below_the_cap() -> None:
    result = assess(prepare(OPT_OUT), FixedScorer(0.02), PARAMS)
    assert result.score == 0.02


class RemoteScorer(FixedScorer):
    """A scorer that sends the text elsewhere (an LLM, ADR-0036): the pipeline never
    calls it once a guard has decided."""

    remote = True


def test_a_remote_scorer_is_called_under_neither_guard() -> None:
    scorer = RemoteScorer(0.95)

    opt_out = assess(prepare("Customer: Unsubscribe me."), scorer, PARAMS)
    bare = assess(prepare("Agent: Can you hear me? Customer: Yes."), scorer, PARAMS)

    assert scorer.calls == []
    assert opt_out.score == OPT_OUT_SCORE_CAP and opt_out.label == Label.DISENGAGED
    assert opt_out.guard == GUARD_OPT_OUT and bare.guard == GUARD_BARE_REPLY


def test_a_remote_scorer_judges_what_no_guard_decided() -> None:
    scorer = RemoteScorer(0.72)

    r = assess(prepare("Customer: tell me more about the pricing"), scorer, PARAMS)

    assert scorer.calls == ["Customer: tell me more about the pricing"]
    assert r.label == Label.INTERESTED and r.score == 0.72 and r.guard is None


def test_a_local_scorer_still_scores_an_opt_out_under_the_cap() -> None:
    """ADR-0012's `min(model score, 0.15)` for every local scorer, as the published
    numbers were computed."""
    low, high = FixedScorer(0.05), FixedScorer(0.95)

    assert assess(prepare("Customer: Unsubscribe me."), low, PARAMS).score == 0.05
    assert assess(prepare("Customer: Unsubscribe me."), high, PARAMS).score == OPT_OUT_SCORE_CAP
    assert low.calls and high.calls


# ---- the routing rule is the pipeline's own (ADR-0036, fix round 2) -------------------------
# A remote version's job goes to the worker that may call a provider only when the model must
# judge the text: `decided_by_guard` is what `assess` applies, and `needs_model` what routes.

FROZEN = Path(__file__).resolve().parents[4] / "datasets" / "synthetic" / "wts_benchmark.jsonl"
GUARD_FRAGMENTS = (
    "Customer: Stop calling me. Do not contact me again.",
    "Customer: Unsubscribe me.",
    "Agent: Can you hear me? Customer: Yes.",
    "Customer: tell me more about the pricing",
    "Customer: Yes",
    "Customer: remove me from your list",
    "Agent: Interested? Customer: no",
)


def _agrees(text: str) -> None:
    """`assess` with a scorer that records its calls, and the routing rule, on `text`."""
    scorer = RemoteScorer(0.6)
    prepared = prepare(text)

    result = assess(prepared, scorer, PARAMS)

    assert decided_by_guard(prepared) == result.guard
    assert needs_model(text) is (result.guard is None) is bool(scorer.calls)


@pytest.mark.parametrize(
    ("text", "guard"),
    [
        (OPT_OUT, GUARD_OPT_OUT),
        ("Customer: Unsubscribe me.", GUARD_OPT_OUT),
        (BARE, GUARD_BARE_REPLY),
        (JUDGED, None),
        # the opt-out guard comes first: a bare reply that is also an opt-out is a stop
        ("Customer: stop calling me", GUARD_OPT_OUT),
    ],
)
def test_the_guard_that_decides_a_text_is_the_one_assess_applies(
    text: str, guard: str | None
) -> None:
    assert decided_by_guard(prepare(text)) == guard
    assert needs_model(text) is (guard is None)
    _agrees(text)


def test_a_purged_text_needs_no_model() -> None:
    assert needs_model(None) is False


def test_the_frozen_benchmark_is_routed_as_it_is_scored() -> None:
    texts = [json.loads(line)["text"] for line in FROZEN.read_text().splitlines() if line.strip()]
    assert len(texts) == 62
    decided = 0
    for text in texts:
        _agrees(text)
        decided += not needs_model(text)
    assert 0 < decided < len(texts)  # both kinds are in it: the check is not vacuous


@settings(max_examples=300, deadline=None)
@given(
    parts=st.lists(
        st.one_of(st.sampled_from(GUARD_FRAGMENTS), st.text(max_size=60)), min_size=1, max_size=4
    ),
    glue=st.sampled_from(["", " ", "\n"]),
)
def test_no_text_is_routed_differently_than_it_is_scored(parts: list[str], glue: str) -> None:
    text = glue.join(parts)
    if not text.strip():
        return
    _agrees(text)

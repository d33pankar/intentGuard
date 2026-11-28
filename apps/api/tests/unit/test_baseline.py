import pytest

from intentguard.domain.decisions import PolicyParams, decide, label_for_score
from intentguard.domain.labels import DecisionStatus, EngineResolution, Label
from intentguard.scoring.baseline import CLEAR_CORPUS, PROBE_CORPUS, BaselineScorer
from intentguard.scoring.registry import (
    DEFAULT_SCORER,
    InvalidPromptStyleError,
    UnknownScorerError,
    get_scorer,
    spec_for,
)

PARAMS = PolicyParams()


@pytest.fixture(scope="module")
def scorer() -> BaselineScorer:
    s = BaselineScorer()
    s.load()
    return s


def test_interested_transcript_scores_high(scorer: BaselineScorer) -> None:
    result = scorer.score("Yes, I'm very interested! Please sign me up today.")
    assert result.score >= 0.6
    assert label_for_score(result.score, PARAMS) == Label.INTERESTED
    assert "logistic regression" in result.verdict


def test_disengaged_transcript_scores_low(scorer: BaselineScorer) -> None:
    result = scorer.score("No thanks, I'm not interested. Stop calling me.")
    assert label_for_score(result.score, PARAMS) == Label.DISENGAGED
    assert decide(Label.DISENGAGED, result.score, PARAMS).engine_resolution == (
        EngineResolution.NOT_INTERESTED
    )


def test_clear_corpus_fully_separated(scorer: BaselineScorer) -> None:
    """Every unambiguous seed example classifies correctly (frozen check)."""
    for text, expected in CLEAR_CORPUS:
        want = Label.INTERESTED if expected == 1 else Label.DISENGAGED
        assert label_for_score(scorer.score(text).score, PARAMS) == want, text


def test_probes_are_bounded_and_never_claim_not_contacted(scorer: BaselineScorer) -> None:
    for text in PROBE_CORPUS:
        score = scorer.score(text).score
        assert 0.0 <= score <= 1.0
        decision = decide(label_for_score(score, PARAMS), score, PARAMS)
        assert decision.engine_resolution != EngineResolution.NOT_CONTACTED
        if decision.status == DecisionStatus.REQUIRES_REVIEW:
            assert decision.engine_resolution is None and decision.to_stop is None


def test_registry_builds_and_caches_the_default(scorer: BaselineScorer) -> None:
    first = get_scorer(DEFAULT_SCORER)
    assert first is get_scorer("baseline")
    assert spec_for("baseline").prompt_styles == ()
    with pytest.raises(UnknownScorerError):
        spec_for("nope")
    with pytest.raises(InvalidPromptStyleError):
        get_scorer("baseline", "direct")

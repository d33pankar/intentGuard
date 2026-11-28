import os
from collections.abc import Sequence
from pathlib import Path

import pytest

from intentguard.scoring.protocol import ScorerError
from intentguard.scoring.zeroshot import (
    ARTIFACT,
    DEFAULT_PROMPT_STYLE,
    MAX_CHARS,
    PROMPT_STYLES,
    ZeroShotScorer,
    softmax,
)


class FakeSession:
    def __init__(self, logits: Sequence[float]) -> None:
        self.logits = list(logits)
        self.calls: list[tuple[str, list[str]]] = []

    def entailment_logits(self, premise: str, hypotheses: Sequence[str]) -> list[float]:
        self.calls.append((premise, list(hypotheses)))
        return self.logits


def test_prompt_styles_are_the_prototype_configurations() -> None:
    assert set(PROMPT_STYLES) == {"direct", "literal", "role"} and DEFAULT_PROMPT_STYLE == "direct"
    direct = PROMPT_STYLES["direct"].hypotheses()
    assert direct[0].startswith("This customer is actively moving things forward")
    assert direct[1] == (
        "This customer is ending the conversation and leaving all follow-up to "
        "themselves with no firm commitment."
    )
    role = PROMPT_STYLES["role"].hypotheses()
    assert role[0].startswith("As an expert sales-conversation analyst")
    assert PROMPT_STYLES["literal"].hypotheses()[1].startswith("This customer is saying no")


def test_score_is_the_softmax_of_entailment_logits() -> None:
    session = FakeSession([2.0, 0.0])
    scorer = ZeroShotScorer("direct", session_factory=lambda: session)
    result = scorer.score("Customer:   yes, send me   the forms")
    expected = softmax([2.0, 0.0])
    assert result.score == pytest.approx(expected[0])
    assert result.details["p_disengaged"] == pytest.approx(expected[1])
    assert result.prompt == PROMPT_STYLES["direct"].hypotheses()
    assert "P(interested)=0.88" in result.verdict
    assert session.calls[0][0] == "Customer: yes, send me the forms"  # whitespace collapsed
    assert scorer.prompt_style == "direct" and scorer.kind == "onnx"


def test_long_text_is_cut_and_errors_become_scorer_errors() -> None:
    session = FakeSession([0.0, 0.0])
    scorer = ZeroShotScorer("literal", session_factory=lambda: session)
    scorer.score("x " * 3000)
    assert len(session.calls[0][0]) == MAX_CHARS

    class Broken:
        def entailment_logits(self, premise: str, hypotheses: Sequence[str]) -> list[float]:
            raise RuntimeError("boom")

    with pytest.raises(ScorerError, match="RuntimeError"):
        ZeroShotScorer(session_factory=Broken).score("hello there")
    with pytest.raises(ValueError, match="Unknown prompt style"):
        ZeroShotScorer("mystic")


def test_session_is_built_once() -> None:
    builds = 0

    def factory() -> FakeSession:
        nonlocal builds
        builds += 1
        return FakeSession([1.0, 1.0])

    scorer = ZeroShotScorer(session_factory=factory)
    scorer.load()
    scorer.load()
    scorer.score("a b c")
    assert builds == 1


@pytest.mark.skipif(
    not os.environ.get("IG_TEST_REAL_MODELS"),
    reason="set IG_TEST_REAL_MODELS=1 to run the ONNX model",
)
def test_real_model_separates_the_probes() -> None:
    from intentguard.scoring import artifacts

    cache = os.environ.get(artifacts.ENV_CACHE_DIR)
    if cache and not Path(cache).exists():
        pytest.skip("model cache directory missing")
    scorer = ZeroShotScorer("direct")
    scorer.load()
    assert ARTIFACT.files == ("config.json", "tokenizer.json", "onnx/model.onnx")
    yes = scorer.score(
        "Customer: Yes, that sounds exactly like what I need. Please sign me up today."
    )
    brush_off = scorer.score(
        "Customer: Thank you for the information. I will contact you if I decide to proceed."
    )
    assert yes.score > 0.9 and brush_off.score < 0.3

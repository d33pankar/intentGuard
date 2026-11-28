"""Grounding and evidence schema 3 (ADR-0036): a quote the LLM gives stays only when it
occurs word for word in the text sent, an invented one is dropped and counted, and a
rationale with no surviving quote is not grounded. The score comes from the
probabilities, never from the model's label; the rationale and the quotes are text, kept
beside the communication where the purge removes them, while schema 2 still reads."""

from __future__ import annotations

import json

import pytest

from intentguard.domain.signals import (
    EVIDENCE_SCHEMA_VERSION,
    LLM_EVIDENCE_SCHEMA_VERSION,
    Evidence,
    join_evidence,
    split_evidence,
)
from intentguard.scoring.llm.grounding import ground
from intentguard.scoring.llm.schema import LlmAnswer
from intentguard.scoring.llm.scorer import LlmScorer, LlmVerdict, evidence_of

SENT = "Yes, send me the details. I will look at them on Sunday."


def test_a_verbatim_quote_stays() -> None:
    grounding = ground(["send me the details", "on Sunday."], SENT)

    assert grounding.quotes == ("send me the details", "on Sunday.")
    assert grounding.dropped == 0 and grounding.grounded


def test_an_invented_quote_is_dropped_and_counted() -> None:
    grounding = ground(["send me the details", "I want the platinum card"], SENT)

    assert grounding.quotes == ("send me the details",) and grounding.dropped == 1


@pytest.mark.parametrize(
    "quote",
    ["Send me the details", "send  me the details", "send me the detail s", "", "   "],
)
def test_word_for_word_means_word_for_word(quote: str) -> None:
    grounding = ground([quote], SENT)

    assert not grounding.grounded and grounding.dropped == 1


def test_no_surviving_quote_is_not_grounded_and_repeats_count_once() -> None:
    assert not ground([], SENT).grounded
    assert ground(["on Sunday", "on Sunday"], SENT).quotes == ("on Sunday",)


def _answer(label: str = "DISENGAGED") -> LlmAnswer:
    return LlmAnswer(
        label=label,  # type: ignore[arg-type]
        p_interested=0.6,
        p_uncertain=0.3,
        p_disengaged=0.1,
        rationale="Asked for details and named a day.",
        quotes=["send me the details", "invented"],
    )


def _verdict(answer: LlmAnswer | None = None) -> LlmVerdict:
    chosen = answer or _answer()
    return LlmVerdict(
        answer=chosen,
        grounding=ground(chosen.quotes, SENT),
        truncated=True,
        provider="openai_compatible",
        provider_model="gpt-test",
        prompt_version="wts-llm-1",
    )


def test_the_score_is_the_probabilities_not_the_label() -> None:
    scorer = LlmScorer(name="acme-llm", version="v1", call=lambda text: _verdict())

    result = scorer.score("Customer: send me the details.")

    assert scorer.remote is True
    assert result.score == pytest.approx(0.6 + 0.5 * 0.3)  # a DISENGAGED label, 0.75
    assert result.llm is not None and result.llm.label == "DISENGAGED"
    assert result.llm.quotes == ["send me the details"] and result.llm.dropped_quotes == 1


def test_schema_3_keeps_the_structure_on_the_row_and_the_words_beside_it() -> None:
    evidence = Evidence(verdict="LLM answered", llm=evidence_of(_verdict()))

    structure, text = split_evidence(evidence)

    assert structure["schema_version"] == LLM_EVIDENCE_SCHEMA_VERSION == 3
    stored = json.dumps(structure)
    assert "Asked for details" not in stored and "send me the details" not in stored
    assert structure["llm"] == {
        "provider": "openai_compatible",
        "provider_model": "gpt-test",
        "prompt_version": "wts-llm-1",
        "label": "DISENGAGED",
        "p_interested": 0.6,
        "p_uncertain": 0.3,
        "p_disengaged": 0.1,
        "grounded": True,
        "quote_count": 1,
        "dropped_quotes": 1,
        "truncated": True,
        "renormalised": False,
    }
    assert text["llm"] == {
        "rationale": "Asked for details and named a day.",
        "quotes": ["send me the details"],
    }
    assert join_evidence(structure, text) == evidence.model_copy(update={"schema_version": 3})


def test_a_purged_schema_3_row_keeps_its_structure_and_loses_its_words() -> None:
    structure, _ = split_evidence(Evidence(verdict="LLM answered", llm=evidence_of(_verdict())))

    redacted = join_evidence(structure, None)

    assert redacted.redacted and redacted.llm is not None
    assert redacted.llm.rationale == "" and redacted.llm.quotes == []
    assert redacted.llm.grounded and redacted.llm.provider_model == "gpt-test"


def test_schema_2_still_reads_and_carries_no_llm_part() -> None:
    structure, text = split_evidence(Evidence(verdict="Interested", excerpt="hello"))

    assert structure["schema_version"] == EVIDENCE_SCHEMA_VERSION == 2 and "llm" not in structure
    assert join_evidence(structure, text).llm is None

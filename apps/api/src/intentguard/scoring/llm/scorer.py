"""The LLM scorer the pipeline runs (ADR-0036): `remote`, so no guard's text ever
reaches it, and a thin wrapper around the call it is given. The call (the one way out,
`communications.services.llm.call`) checks, masks, sends, validates and grounds; the
scorer turns its answer into a `ScoreResult` whose score comes from the probabilities,
never from the model's label, with the evidence's LLM part (schema 3)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from intentguard.domain.signals import LlmEvidence
from intentguard.scoring.llm.grounding import Grounding
from intentguard.scoring.llm.schema import LlmAnswer
from intentguard.scoring.protocol import ScoreResult

KIND = "llm"
FAMILY = "llm"


@dataclass(frozen=True, slots=True)
class LlmVerdict:
    """What a successful call gives the scorer."""

    answer: LlmAnswer
    grounding: Grounding
    truncated: bool
    provider: str
    provider_model: str
    prompt_version: str


def evidence_of(verdict: LlmVerdict) -> LlmEvidence:
    answer = verdict.answer
    return LlmEvidence(
        provider=verdict.provider,
        provider_model=verdict.provider_model,
        prompt_version=verdict.prompt_version,
        label=answer.label,
        p_interested=answer.p_interested,
        p_uncertain=answer.p_uncertain,
        p_disengaged=answer.p_disengaged,
        grounded=verdict.grounding.grounded,
        quote_count=len(verdict.grounding.quotes),
        dropped_quotes=verdict.grounding.dropped,
        truncated=verdict.truncated,
        renormalised=answer.renormalised,
        rationale=answer.rationale,
        quotes=list(verdict.grounding.quotes),
    )


class LlmScorer:
    """A model version of family `llm`. Loading loads nothing: the model is elsewhere."""

    kind = KIND
    remote = True
    prompt_style: str | None = None

    def __init__(self, *, name: str, version: str, call: Callable[[str], LlmVerdict]) -> None:
        self.name = name
        self.version = version
        self._call = call

    def load(self) -> None:
        return None

    def score(self, text: str) -> ScoreResult:
        """The call's answer for `text` (the scoped transcript); its errors go up as
        they are (`scoring.llm.errors`), each with its fixed code."""
        verdict = self._call(text)
        grounded = "grounded" if verdict.grounding.grounded else "not grounded"
        return ScoreResult(
            score=verdict.answer.score,
            verdict=f"LLM answered {verdict.answer.label} ({grounded}).",
            llm=evidence_of(verdict),
        )

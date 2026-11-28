"""The LLM's answer (ADR-0036): a JSON schema sent with each request, and the Pydantic
models every answer is validated with, whatever the provider says it enforced
(`parse_answer`):

- `label`, one of the three; `p_interested`, `p_uncertain`, `p_disengaged`, finite
  numbers in [0, 1] summing to 1. A sum within `RENORMALISE_TOLERANCE` of 1 (a model's
  rounding) is renormalised and says so (`renormalised`); a wider gap is refused;
- `rationale`, at most `RATIONALE_MAX` characters; `quotes`, at most `QUOTES_MAX`, each
  at most `QUOTE_MAX` characters; control, format and surrogate characters (NUL, ESC,
  bidi overrides; Unicode categories Cc, Cf, Cs) are stripped from both, but for `\n`
  and `\t`, before anything grounds or stores them;
- nothing else (`extra="forbid"`).

The score is the probabilities', `p_interested + 0.5 * p_uncertain`, the mapping every
three-label model uses; the campaign's band makes the label from it, and the model's own
`label` is kept in the evidence for comparison, never decided on.
"""

from __future__ import annotations

import math
import unicodedata
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

RATIONALE_MAX: Final = 300
QUOTES_MAX: Final = 3
QUOTE_MAX: Final = 300
PROBABILITY_TOLERANCE: Final = 1e-6
RENORMALISE_TOLERANCE: Final = 0.02
_KEPT_CONTROLS: Final = frozenset({"\n", "\t"})
_STRIPPED_CATEGORIES: Final = frozenset({"Cc", "Cf", "Cs"})
UNCERTAIN_WEIGHT: Final = 0.5
LABELS: Final = ("INTERESTED", "UNCERTAIN", "DISENGAGED")
SCHEMA_NAME: Final = "wts_assessment"


class _WireAnswer(BaseModel):
    """The answer as the provider sent it: every field checked, the sum within the
    renormalisation's tolerance."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    label: Literal["INTERESTED", "UNCERTAIN", "DISENGAGED"]
    p_interested: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    p_uncertain: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    p_disengaged: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    rationale: str = Field(max_length=RATIONALE_MAX)
    quotes: list[str] = Field(max_length=QUOTES_MAX)

    @model_validator(mode="after")
    def _close_to_one(self) -> _WireAnswer:
        total = math.fsum((self.p_interested, self.p_uncertain, self.p_disengaged))
        if abs(total - 1.0) > RENORMALISE_TOLERANCE:
            msg = "the probabilities must sum to 1"
            raise ValueError(msg)
        if any(len(quote) > QUOTE_MAX for quote in self.quotes):
            msg = f"a quote is at most {QUOTE_MAX} characters"
            raise ValueError(msg)
        return self


def clean_text(value: str) -> str:
    """`value` without control, format or surrogate characters, but for newline and tab."""
    return "".join(
        char
        for char in value
        if char in _KEPT_CONTROLS or unicodedata.category(char) not in _STRIPPED_CATEGORIES
    )


def parse_answer(content: str) -> LlmAnswer:
    """The provider's answer validated, its words cleaned and its probabilities
    renormalised when their sum was off by at most `RENORMALISE_TOLERANCE`; a
    `ValueError` (pydantic's `ValidationError`) for anything else."""
    wire = _WireAnswer.model_validate_json(content)
    total = math.fsum((wire.p_interested, wire.p_uncertain, wire.p_disengaged))
    renormalised = abs(total - 1.0) > PROBABILITY_TOLERANCE
    scale = 1.0 / total if renormalised else 1.0
    return LlmAnswer(
        label=wire.label,
        p_interested=wire.p_interested * scale,
        p_uncertain=wire.p_uncertain * scale,
        p_disengaged=wire.p_disengaged * scale,
        rationale=clean_text(wire.rationale),
        quotes=[clean_text(quote) for quote in wire.quotes],
        renormalised=renormalised,
    )


class LlmAnswer(BaseModel):
    """A validated answer: its probabilities sum to 1, and its words are clean."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    label: Literal["INTERESTED", "UNCERTAIN", "DISENGAGED"]
    p_interested: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    p_uncertain: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    p_disengaged: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    rationale: str = Field(max_length=RATIONALE_MAX)
    quotes: list[str] = Field(max_length=QUOTES_MAX)
    renormalised: bool = False  # the sum was off by at most 0.02, and was renormalised

    @model_validator(mode="after")
    def _checked(self) -> LlmAnswer:
        total = math.fsum((self.p_interested, self.p_uncertain, self.p_disengaged))
        if abs(total - 1.0) > PROBABILITY_TOLERANCE:
            msg = "the probabilities must sum to 1"
            raise ValueError(msg)
        if any(len(quote) > QUOTE_MAX for quote in self.quotes):
            msg = f"a quote is at most {QUOTE_MAX} characters"
            raise ValueError(msg)
        return self

    @property
    def score(self) -> float:
        """Expected interest in [0, 1], from the probabilities alone."""
        return min(max(self.p_interested + UNCERTAIN_WEIGHT * self.p_uncertain, 0.0), 1.0)


def _probability() -> dict[str, object]:
    return {"type": "number", "minimum": 0, "maximum": 1}


# What the request's `response_format` carries. Strict structured output accepts no
# length keywords on strings, so lengths are the Pydantic model's to hold.
JSON_SCHEMA: Final[dict[str, object]] = {
    "type": "object",
    "properties": {
        "label": {"type": "string", "enum": list(LABELS)},
        "p_interested": _probability(),
        "p_uncertain": _probability(),
        "p_disengaged": _probability(),
        "rationale": {"type": "string"},
        "quotes": {"type": "array", "items": {"type": "string"}, "maxItems": QUOTES_MAX},
    },
    "required": ["label", "p_interested", "p_uncertain", "p_disengaged", "rationale", "quotes"],
    "additionalProperties": False,
}
RESPONSE_FORMAT: Final[dict[str, object]] = {
    "type": "json_schema",
    "json_schema": {"name": SCHEMA_NAME, "strict": True, "schema": JSON_SCHEMA},
}
# Anthropic's structured outputs take `additionalProperties: false` on every object and no
# numeric bound (`minimum`, `maximum`) nor array bound (`maxItems`): the same schema without
# them. The answer is validated here whatever the provider says it enforced
# (`parse_answer`), so the bounds are held all the same. A test holds this to the schema the
# SDK's own `transform_schema` makes of `JSON_SCHEMA`, so a drift shows.
ANTHROPIC_SCHEMA: Final[dict[str, object]] = {
    "type": "object",
    "properties": {
        "label": {"type": "string", "enum": list(LABELS)},
        "p_interested": {"type": "number"},
        "p_uncertain": {"type": "number"},
        "p_disengaged": {"type": "number"},
        "rationale": {"type": "string"},
        "quotes": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["label", "p_interested", "p_uncertain", "p_disengaged", "rationale", "quotes"],
    "additionalProperties": False,
}

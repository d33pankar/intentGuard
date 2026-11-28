"""Grounding (ADR-0036): a quote the LLM gives is kept only when it occurs word for
word in the text that was sent (masked, cut and escaped, exactly as the provider read
it). One that does not is dropped and counted; a rationale with no surviving quote is
shown as "not grounded". Repeats are kept once."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Grounding:
    quotes: tuple[str, ...]  # the quotes that occur verbatim in the sent text
    dropped: int  # quotes that did not, or were empty

    @property
    def grounded(self) -> bool:
        return bool(self.quotes)


def ground(quotes: Iterable[str], sent: str) -> Grounding:
    kept: list[str] = []
    dropped = 0
    for quote in quotes:
        candidate = quote.strip()
        if not candidate or candidate not in sent:
            dropped += 1
        elif candidate not in kept:
            kept.append(candidate)
    return Grounding(quotes=tuple(kept), dropped=dropped)

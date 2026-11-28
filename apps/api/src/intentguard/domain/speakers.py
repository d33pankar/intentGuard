"""Speaker-turn splitting so scoring hears the customer, not the agent.

Agent utterances ("Excellent! Perfect! This amazing deal…") are full of
positive words that inflate interest scores. When the transcript labels its
turns (`Agent:` / `Customer:`, case-insensitive, inline or per line) scoring
runs on the customer's utterances only; otherwise the whole conversation is
scored. The scope used is always reported.

Runs on text AFTER header stripping: a header line such as `Customer Name: …`
would otherwise look like a customer turn.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from intentguard.domain.text import collapse_whitespace

_AGENT_LABELS = frozenset({"agent", "rep", "sales rep", "representative"})
_CUSTOMER_LABELS = frozenset({"customer", "caller", "client", "prospect"})
# Deliberately narrow: generic prefixes ("name", "phone", "contact") never fork turns.
TURN_RE = re.compile(
    r"\b(agent|rep|representative|customer|caller|client|prospect|sales\s+rep)\s*:",
    re.IGNORECASE,
)


# A turn label with every colon and space up to its last colon (`without_turn_labels`),
# wherever it occurs: also inside a word ("43210agent:"), since masking the number before
# it would give `TURN_RE` the word boundary it needs ("[phone]agent:").
_LABEL_RUN = re.compile(
    r"(agent|rep|representative|customer|caller|client|prospect|sales\s+rep)([\s:]*:)",
    re.IGNORECASE,
)
# What a label's colon becomes: RATIO, which looks like one, survives NFKC and is no `:`.
LABEL_COLON = "\u2236"


def without_turn_labels(text: str) -> str:
    """`text` with no turn label left in it: a label's colons become `LABEL_COLON` ("the
    agent: rude" -> "the agent\u2236 rude"), so a value written into a turn of its own (a
    form's answer) or a text that is all one person's (an email) can never open another
    turn. Character for character: no line is joined, emptied or made a marker. Pass text
    already normalized (`domain.text.normalize_text`), since NFKC folds a full-width colon
    into the one `TURN_RE` reads."""
    return _LABEL_RUN.sub(
        lambda match: match.group(1) + match.group(2).replace(":", LABEL_COLON), text
    )


class Speaker(StrEnum):
    AGENT = "agent"
    CUSTOMER = "customer"


class Scope(StrEnum):
    """Which text was scored: the customer's turns, or everything."""

    CUSTOMER = "customer"
    WHOLE = "whole"


@dataclass(frozen=True, slots=True)
class Turn:
    speaker: Speaker
    text: str


def speaker_of(label: str) -> Speaker:
    """The speaker a turn label names (any label that is not an agent's is the customer)."""
    norm = " ".join(label.strip().lower().split())
    return Speaker.AGENT if norm in _AGENT_LABELS else Speaker.CUSTOMER


def split_turns(conversation: str) -> list[Turn]:
    """Dialogue as speaker turns. Unlabelled text attaches to the current speaker,
    text before the first label is prepended to the first turn, and consecutive
    turns of one speaker are merged."""
    matches = list(TURN_RE.finditer(conversation))
    if not matches:
        return []
    turns: list[Turn] = []
    preamble = conversation[: matches[0].start()].strip()
    for i, m in enumerate(matches):
        speaker = speaker_of(m.group(1))
        end = matches[i + 1].start() if i + 1 < len(matches) else len(conversation)
        chunk = conversation[m.end() : end]
        if i == 0 and preamble:
            chunk = f"{preamble} {chunk}"
        text = collapse_whitespace(chunk)
        if not text:
            continue
        if turns and turns[-1].speaker == speaker:
            turns[-1] = Turn(speaker, f"{turns[-1].text} {text}")
        else:
            turns.append(Turn(speaker, text))
    return turns


def customer_text(conversation: str) -> str:
    """Customer utterances, each prefixed `Customer:`, or "" without customer turns.

    The prefix grounds NLI premises and keeps evidence quotes attributed after
    the agent turns are gone; the TF-IDF baseline ignores the token.
    """
    return "\n".join(
        f"Customer: {t.text}" for t in split_turns(conversation) if t.speaker == Speaker.CUSTOMER
    )


def scoped_text(body: str) -> tuple[Scope, str]:
    """The text to score and which scope it is."""
    customer = customer_text(body)
    if customer:
        return Scope.CUSTOMER, customer
    return Scope.WHOLE, collapse_whitespace(body)

"""Versioned guard sets (ADR-0037): which rules decide a text before any model.

A guard set is chosen by name. `v1` is the rules the project started with, English only,
exactly as `domain.signals` holds them: its definition and its hash are the ones every run
key since slice 4.0 records. `v2` is `v1` plus the Hindi rules (romanized and Devanagari
opt-outs, Hindi bare replies, words counted as letters of any script).

    GUARD_SET (environment)   what live scoring uses (default v1)
    guards = "v2" (config)    what an experiment scores with (default v1)

A set's `rules_sha256` is the hash a run key carries (`scoring.pipeline.parameters`), and a
live assessment records the set's name (`communications_assessment.guard_set`). v2 is not the
default until a Hindi speaker has reviewed its lists (the plan's question 21): turning it on is
the product owner's decision.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from intentguard.domain import guards_hindi, hindi_words, signals
from intentguard.domain.research import canonical_json, sha256_hex
from intentguard.domain.speakers import TURN_RE
from intentguard.domain.text import collapse_whitespace, normalize_text
from intentguard.domain.words import word_pattern, words_of


class UnknownGuardSetError(ValueError):
    """A guard set that does not exist."""


@dataclass(frozen=True, slots=True)
class GuardSet:
    """What decides the two guards of the pipeline: the opt-out rule and the bare-reply
    rule, the definition of both (what a run key hashes), and whether the evidence card
    shows no English cue list for a Hindi or code-mixed call."""

    name: str
    opt_out: Callable[[str], bool]
    bare_reply: Callable[[str], bool]
    definition: Callable[[], dict[str, object]]
    hindi_evidence: bool = False

    def rules_sha256(self) -> str:
        """The hash of the definition: it moves with any pattern or word the rules hold."""
        return sha256_hex(canonical_json(self.definition()))

    def skips_cues(self, text: str) -> bool:
        """Whether the evidence of `text` carries no cue list: the cues are English words,
        and this set reads the call as Hindi or code-mixed (`ADR-0037`)."""
        return self.hindi_evidence and guards_hindi.looks_hindi(text)


# The functions read `signals`' patterns when they run, so a test that patches them moves v1
# as it moves `signals`.
V1 = GuardSet(
    name="v1",
    opt_out=signals.opt_out_detected,
    bare_reply=signals.bare_response_detected,
    definition=signals.guard_definition,
)


def _opt_out_v2(text: str) -> bool:
    """The v1 patterns, then the Hindi rules, over the text as the guards read it."""
    if signals.opt_out_detected(text):
        return True
    return guards_hindi.hindi_opt_out(collapse_whitespace(normalize_text(text)).lower())


BARE_TOKENS_V2 = signals.BARE_TOKENS | hindi_words.BARE_TOKENS


def _substantive_words(spoken: Sequence[str], bare: frozenset[str]) -> int:
    """The words of a reply that say something: those that are no bare token. A "hai" straight
    after a bare token is bare too ("theek hai"); a "nahi" before a word that says something is
    part of it ("mujhe nahi chahiye" keeps its three words), and is bare only before a bare
    one ("nahi ji")."""
    count = 0
    for i, word in enumerate(spoken):
        if word in bare:
            following = spoken[i + 1] if i + 1 < len(spoken) else ""
            if (
                word in hindi_words.BARE_NEGATORS
                and following
                and following not in bare
                and following not in hindi_words.COPULA
            ):
                count += 1
        elif word in hindi_words.COPULA and i and spoken[i - 1] in bare:
            continue
        else:
            count += 1
    return count


_MA_AM = re.compile(r"\bma['\u2019]am\b")


def _is_hindi_reply(speech: str, spoken: Sequence[str]) -> bool:
    """Devanagari, a Hindi marker word, or a Hindi bare token that is no English word."""
    return guards_hindi.looks_hindi(speech, markers=1) or any(
        word in hindi_words.BARE_HINDI_DETECTORS for word in spoken
    )


def _bare_reply_v2(text: str) -> bool:
    """`signals.bare_response_detected` over words of any script, with the Hindi tokens: a
    letter and its combining marks are one word, so a Devanagari sentence has its words. A
    Hindi reply (Devanagari, or a Hindi word) is short by a word, since Hindi has no articles and
    ends its sentence with the verb: it needs two substantive words, not three, and it may
    address the agent ("nahi sir", "haan madam boliye": `BARE_ADDRESS`, English words that are
    bare only there, so an English reply keeps its count)."""
    speech = TURN_RE.sub(" ", normalize_text(text)).lower()
    spoken = words_of(speech)
    if not _is_hindi_reply(speech, spoken):
        return _substantive_words(spoken, BARE_TOKENS_V2) < signals.MIN_SUBSTANTIVE_WORDS
    # "ma'am" is two words to a splitter ("ma", "am"): one address, in a Hindi reply.
    spoken = words_of(_MA_AM.sub("madam", speech))
    bare = BARE_TOKENS_V2 | hindi_words.BARE_ADDRESS
    return _substantive_words(spoken, bare) < hindi_words.HINDI_MIN_SUBSTANTIVE_WORDS


def _definition_v2() -> dict[str, object]:
    """v1's patterns, then everything v2 adds. A key of v1's definition is kept only when
    v2 reads it the same way: the word pattern is another, so its key says so."""
    return {
        "guard_set": "v2",
        "opt_out_patterns": signals.guard_definition()["opt_out_patterns"],
        "hindi_opt_out": guards_hindi.definition(),
        "turn_pattern": TURN_RE.pattern,
        "word_rule": word_pattern(),
        "bare_tokens": sorted(BARE_TOKENS_V2),
        "bare_copula_after_a_bare_token": sorted(hindi_words.COPULA),
        "bare_address_in_a_hindi_reply": sorted(hindi_words.BARE_ADDRESS),
        "bare_hindi_detectors": sorted(hindi_words.BARE_HINDI_DETECTORS),
        "bare_negators_kept_before_a_word": sorted(hindi_words.BARE_NEGATORS),
        "min_substantive_words": signals.MIN_SUBSTANTIVE_WORDS,
        "min_substantive_words_hindi": hindi_words.HINDI_MIN_SUBSTANTIVE_WORDS,
        "hindi_reply_markers": 1,
        "hindi_evidence": True,
        "hindi_markers": sorted(hindi_words.HINDI_MARKERS),
    }


V2 = GuardSet(
    name="v2",
    opt_out=_opt_out_v2,
    bare_reply=_bare_reply_v2,
    definition=_definition_v2,
    hindi_evidence=True,
)

GUARD_SETS: dict[str, GuardSet] = {guards.name: guards for guards in (V1, V2)}
DEFAULT_GUARD_SET = V1.name


def guard_set(name: str) -> GuardSet:
    """The guard set called `name`; `UnknownGuardSetError` for any other."""
    try:
        return GUARD_SETS[name]
    except KeyError:
        known = ", ".join(sorted(GUARD_SETS))
        msg = f"unknown guard set {name!r}: one of {known}"
        raise UnknownGuardSetError(msg) from None

"""Near-duplicate texts (ADR-0029): the token-overlap rule that
`tests/unit/test_benchmark.py` applies to the frozen benchmark, for dataset versions.

A text's tokens are its words as a set: lower-cased, split on whitespace, with
punctuation stripped from both ends of each word and speaker labels ("Customer:",
"Agent:", the labels `domain.speakers` reads) left out, so "No thanks, not
interested." and "no thanks not interested" have the same tokens. A text `covers`
another when 80% or more of its tokens are among the other's.

Two relations come of it, found in one pass (`overlaps`):
- near-duplicates: two texts that cover each other (`near_duplicates`). They are one
  reading in two places: the splitter keeps them in one split, and the leakage check
  refuses them across splits;
- containment: a text of at least `MIN_CONTAINED_TOKENS` tokens covered by another that
  does not cover it ("call me tomorrow" inside a long call). It joins nothing (a
  templated phrase inside many calls would chain them into one component and one
  split); the leakage report lists the contained pairs that straddle splits.

A text copies a baseline line (`copies_a_line`) when it has at least
`MIN_CORPUS_TOKENS` tokens and covers the line, the benchmark test's rule: below that, a
short reply ("not right now", "send the details") would match lines of both corpora.

`overlaps` finds every pair without comparing all of them: tokens are ordered rarest
first, and a text covered by another shares one of its first few tokens with it (prefix
filtering), so each text is compared only with the texts that hold one of those tokens.
Thresholds are exact: integers, never floats.
"""

from __future__ import annotations

import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from intentguard.domain.speakers import TURN_RE

# The overlap a near-duplicate needs: 4/5 of a text's tokens.
OVERLAP = (4, 5)
# The fewest tokens a text needs before its containment in another is reported.
MIN_CONTAINED_TOKENS = 3
# The fewest tokens a text needs before it can copy a line of the baseline's corpora.
MIN_CORPUS_TOKENS = 5


def _strip_punctuation(word: str) -> str:
    start, end = 0, len(word)
    while start < end and unicodedata.category(word[start]).startswith("P"):
        start += 1
    while end > start and unicodedata.category(word[end - 1]).startswith("P"):
        end -= 1
    return word[start:end]


def tokens(text: str) -> frozenset[str]:
    """The text's words: lower-cased, speaker labels left out, punctuation stripped
    from the ends of each word."""
    words = (_strip_punctuation(word) for word in TURN_RE.sub(" ", text).lower().split())
    return frozenset(word for word in words if word)


def covers(part: frozenset[str], whole: frozenset[str]) -> bool:
    """Whether 80% or more of `part`'s tokens are among `whole`'s. An empty text
    covers nothing."""
    numerator, denominator = OVERLAP
    return bool(part) and denominator * len(part & whole) >= numerator * len(part)


def near_duplicates(a: frozenset[str], b: frozenset[str]) -> bool:
    """Whether two texts cover each other."""
    return covers(a, b) and covers(b, a)


def contained(part: frozenset[str], whole: frozenset[str]) -> bool:
    """Whether `part`, long enough to count, is covered by `whole` without covering it."""
    return len(part) >= MIN_CONTAINED_TOKENS and covers(part, whole) and not covers(whole, part)


def copies_a_line(text: frozenset[str], lines: Iterable[frozenset[str]]) -> bool:
    """Whether the text, of at least `MIN_CORPUS_TOKENS` tokens, covers any of `lines`,
    as a benchmark test item may not cover a line the baseline trains on."""
    return len(text) >= MIN_CORPUS_TOKENS and any(covers(text, line) for line in lines)


def _required(size: int) -> int:
    """The fewest shared tokens a text of `size` tokens needs to be covered: the
    ceiling of 4/5 of its size."""
    numerator, denominator = OVERLAP
    return -(-numerator * size // denominator)


@dataclass(frozen=True, slots=True)
class Overlaps:
    near: tuple[tuple[str, str], ...]  # near-duplicate pairs, the smaller key first
    contained: tuple[tuple[str, str], ...]  # (part, whole): part covered, whole not


def overlaps(token_sets: Mapping[str, frozenset[str]]) -> Overlaps:
    """Every near-duplicate pair and every containment, each sorted.

    A text of `size` tokens covered by another shares `_required(size)` of them with it,
    so at most `size - _required(size)` of its tokens are missing from the other: among
    its first `size - _required(size) + 1` tokens in the global order (rarest first,
    then the token itself), one is the other's. Both relations have a covered side, so
    probing each text's first tokens against every text that holds them finds every
    pair."""
    keys = sorted(key for key, words in token_sets.items() if words)
    frequency = Counter(token for key in keys for token in token_sets[key])
    holders: dict[str, list[str]] = defaultdict(list)
    for key in keys:
        for token in token_sets[key]:
            holders[token].append(key)
    near: set[tuple[str, str]] = set()
    inside: set[tuple[str, str]] = set()
    for key in keys:
        words = token_sets[key]
        ordered = sorted(words, key=lambda token: (frequency[token], token))
        candidates = {
            other
            for token in ordered[: len(ordered) - _required(len(ordered)) + 1]
            for other in holders[token]
            if other != key
        }
        for other in candidates:
            if not covers(words, token_sets[other]):
                continue
            if covers(token_sets[other], words):
                near.add((min(key, other), max(key, other)))
            elif len(words) >= MIN_CONTAINED_TOKENS:
                inside.add((key, other))
    return Overlaps(near=tuple(sorted(near)), contained=tuple(sorted(inside)))

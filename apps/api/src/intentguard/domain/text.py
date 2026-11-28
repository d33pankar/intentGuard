"""Text normalization applied before extraction, guards and scoring.

Typographic punctuation is folded to ASCII so a rule such as "don't call me"
also fires on "don’t call me"; Unicode is NFKC-normalized; control characters
other than newline and tab are dropped. Case is never changed here: matchers
lower-case internally and the stored transcript keeps the author's casing.

Controls go before NFKC runs (NFKC neither makes nor changes one), so the result is
normalized and a second pass changes nothing; they go through one regular expression,
never a character at a time. NFKC can expand a text up to 18 times (U+FDFA): a caller
reading outsiders' text bounds what the expansion may reach (`max_chars`).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from functools import cache

# A transcript's limits, the same for every organization and every way in (06): an
# uploaded `.txt` or a zip member is at most 200 KiB, and any transcript at most
# 200,000 characters.
MAX_TRANSCRIPT_CHARS = 200_000
MAX_TRANSCRIPT_BYTES = 200 * 1024
# Postgres keeps no NUL in text, varchar or jsonb: input holding one is refused.
NUL = "\x00"


def contains_nul(value: object) -> bool:
    """A NUL in a string, or in a key or a string anywhere inside lists and dicts.
    Iterative: a deeply nested value is walked, never a recursion error."""
    return any(NUL in text for text in _strings(value))


def contains_surrogate(value: object) -> bool:
    """An unpaired surrogate (U+D800 to U+DFFF), which JSON's `\\ud800` escapes can carry
    and no UTF-8 text holds, anywhere inside `value`: Postgres refuses it as it refuses
    a NUL."""
    return any(_SURROGATE.search(text) for text in _strings(value))


_SURROGATE = re.compile("[\ud800-\udfff]")


def _strings(value: object) -> Iterator[str]:
    """Every string in `value`, keys included, walked iteratively."""
    pending: list[object] = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            yield item
        elif isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, list | tuple):
            pending.extend(item)


_PUNCTUATION = str.maketrans(
    {
        "‘": "'",
        "’": "'",
        "‚": "'",
        "‛": "'",
        "′": "'",
        "“": '"',
        "”": '"',
        "„": '"',
        "″": '"',
        " ": " ",
        "–": "-",
        "—": "-",
        "−": "-",
    }
)
_KEEP_CONTROLS = frozenset("\n\t")
_WHITESPACE = re.compile(r"\s+")


class TextTooLongError(ValueError):
    """NFKC expanded a text past the length its caller allows."""

    def __init__(self, max_chars: int) -> None:
        super().__init__(f"The text is longer than {max_chars:,} characters once normalized")
        self.max_chars = max_chars


def normalize_text(text: str, *, max_chars: int | None = None) -> str:
    """NFKC form with ASCII quotes and dashes, LF line endings, no stray controls.
    Idempotent. With `max_chars`, a text NFKC expands past it is refused
    (`TextTooLongError`) before anything else is done with the expansion."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n")
    folded = unicodedata.normalize("NFKC", _controls().sub("", lines))
    if max_chars is not None and len(folded) > max_chars:
        raise TextTooLongError(max_chars)
    return folded.translate(_PUNCTUATION)


@cache
def _controls() -> re.Pattern[str]:
    """Every control, format, surrogate, private-use and unassigned character (Unicode
    category C) but newline and tab, as one character class, built once."""
    ranges: list[str] = []
    start: int | None = None
    for point in range(0x110001):
        inside = (
            point <= 0x10FFFF
            and chr(point) not in _KEEP_CONTROLS
            and unicodedata.category(chr(point))[0] == "C"
        )
        if inside and start is None:
            start = point
        elif not inside and start is not None:
            ranges.append(f"{re.escape(chr(start))}-{re.escape(chr(point - 1))}")
            start = None
    return re.compile("[" + "".join(ranges) + "]")


def collapse_whitespace(text: str) -> str:
    """Runs of whitespace (including newlines) become one space; ends are trimmed."""
    return _WHITESPACE.sub(" ", text).strip()

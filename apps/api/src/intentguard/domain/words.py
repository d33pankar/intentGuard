"""Words as a reader of any script counts them: a letter and the marks that follow it.

`[a-z]+` sees no word in a Devanagari reply, and `\\w+` breaks one at every vowel sign:
a Devanagari syllable's matra (ि, ा), anusvara (ं), chandrabindu (ँ), nukta (़) and virama
(्) are combining marks (categories Mn and Mc), which `\\w` does not hold, so "नहीं" would
be a letter, a lone mark and another letter. A word here is a run of letters (any script)
and marks, digits and the underscore apart, so "नहीं", "हाँ", "ठीक" and "फ़ोन" are one word
each and "ठीक है" is two. A text read through `normalize_text` has its nukta letters
decomposed (NFKC): the nukta is a mark and stays in its word.

Built once, from the Unicode database of the running Python, the first time a text is read.
"""

from __future__ import annotations

import re
import unicodedata
from functools import cache

# Marks live in the basic and supplementary multilingual planes and in the variation
# selectors' supplement: nothing else needs a look.
_MARK_PLANES = (range(0x20000), range(0xE0000, 0xE0200))


@cache
def _word_re() -> re.Pattern[str]:
    ranges: list[str] = []
    start: int | None = None
    previous = -2
    for plane in _MARK_PLANES:
        for point in plane:
            if unicodedata.category(chr(point))[0] != "M":
                continue
            if start is None:
                start = previous = point
            elif point == previous + 1:
                previous = point
            else:
                ranges.append(f"{re.escape(chr(start))}-{re.escape(chr(previous))}")
                start = previous = point
    if start is not None:
        ranges.append(f"{re.escape(chr(start))}-{re.escape(chr(previous))}")
    marks = "".join(ranges)
    # A letter, then any run of letters and marks: a mark with no letter before it is no word.
    return re.compile(rf"[^\W\d_](?:[^\W\d_]|[{marks}])*")


def words_of(text: str) -> list[str]:
    """The words of `text`, in order, as they are written (no case folding)."""
    return _word_re().findall(text)


def word_pattern() -> str:
    """The word rule in words, for a guard set's definition (what its hash covers)."""
    return "a letter of any script, then letters and combining marks (Unicode categories L* and M*)"

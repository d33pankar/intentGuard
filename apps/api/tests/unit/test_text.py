import unicodedata

import pytest
from hypothesis import given
from hypothesis import strategies as st

from intentguard.domain.text import TextTooLongError, collapse_whitespace, normalize_text


def test_typographic_punctuation_is_folded() -> None:
    assert normalize_text("Don’t “call” me – ever") == 'Don\'t "call" me - ever'
    assert normalize_text("a\r\nb\rc") == "a\nb\nc"
    assert normalize_text("x\x00y\x07z\tw") == "xyz\tw"


def test_collapse_whitespace() -> None:
    assert collapse_whitespace("  a \n\n b\t c  ") == "a b c"


@given(st.text())
def test_normalize_is_idempotent(raw: str) -> None:
    once = normalize_text(raw)
    assert normalize_text(once) == once
    assert "\r" not in once


# Bases, combining marks and the controls and format characters that may sit between them:
# a control dropped after NFKC would leave a pair NFKC composes on a second pass.
_COMPOSING = st.lists(
    st.sampled_from(
        [
            "e",
            "a",
            "n",
            "A",
            "́",
            "̈",
            "̃",
            "̧",
            "\u200b",
            "‍",
            "\x07",
            "\x00",
            "­",
            "﻿",
            "\r",
            "\n",
            "\t",
            "ᄀ",
            "ᅡ",
            "ᆨ",
            "ﷺ",
            "’",
            " ",
            "\ud800",
            "\U000e0041",
        ]
    ),
    max_size=12,
).map("".join)


@given(_COMPOSING)
def test_normalize_is_idempotent_across_dropped_controls(raw: str) -> None:
    once = normalize_text(raw)
    assert normalize_text(once) == once
    assert unicodedata.is_normalized("NFKC", once)


def test_a_control_between_a_letter_and_its_mark_does_not_leave_them_apart() -> None:
    raw = "e" + chr(0x200B) + chr(0x0301)
    assert normalize_text(raw) == chr(0xE9) == normalize_text(normalize_text(raw))


def test_an_expansion_past_its_cap_is_refused_before_it_is_used() -> None:
    # U+FDFA is one character that NFKC writes as eighteen.
    assert len(normalize_text("ﷺ")) == 18
    assert len(normalize_text("ﷺ" * 10, max_chars=180)) == 180
    with pytest.raises(TextTooLongError):
        normalize_text("ﷺ" * 10, max_chars=179)

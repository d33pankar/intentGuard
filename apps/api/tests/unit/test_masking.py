"""`domain/masking.py`, the stored profile (ADR-0024, ADR-0036): what stays stored under
`mask_pii`, and what review notes and reasons become. Phone numbers and email addresses
in text become `[phone]` and `[email]`, also loose, spoken and obfuscated ones in common
forms; a PAN-like token and a 6-digit code next to "OTP", "code" or "PIN" are masked
too. It stays conservative: dates, amounts, number words, long digit runs, rate lists and
the cue phrases the scorer reads stay as they were (the egress profile, which an LLM
provider is sent, masks those: `test_masking_egress.py`). Masking twice changes nothing."""

from __future__ import annotations

import time

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from intentguard.domain import masking
from intentguard.domain.masking import EMAIL_MASK, PHONE_MASK, STORED, mask_text

REGION = "IN"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Call me on +91 98765 43210 tomorrow", "Call me on [phone] tomorrow"),
        ("my number is 98765 43210, note it", "my number is [phone], note it"),
        ("Reach the office at 022-2345 6789 after 10", "Reach the office at [phone] after 10"),
        ("+14155550199 is my US line", "[phone] is my US line"),
        ("Write to asha.rao+card@example.co.in please", "Write to [email] please"),
        ("two: a@b.io and C.D@Example.ORG.", "two: [email] and [email]."),
        ("mail josé@example.com and user@bücher.de", "mail [email] and [email]"),
        (
            "Customer: 9876543210. Agent: noted, 9876543210.",
            "Customer: [phone]. Agent: noted, [phone].",
        ),
    ],
)
def test_phones_and_emails_are_replaced(text: str, expected: str) -> None:
    assert mask_text(text, region=REGION) == expected


@pytest.mark.parametrize(
    "text",
    [
        "On 12/03/2026 I paid Rs 1,23,456 for 12 months at 9.5%",
        "Order 48213 shipped; invoice 2024-11; Pincode 400001",
        "Customer: Yes, send me the details, I'm interested.",
        "Agent: Can you hear me? Customer: Yes.",
        "Customer: No thanks, I'm not interested. Stop calling me.",
        "",
    ],
)
def test_dates_amounts_short_numbers_and_cue_phrases_are_untouched(text: str) -> None:
    assert mask_text(text, region=REGION) == text


def test_the_submitted_identifier_values_are_masked_as_written() -> None:
    """What the caller submitted as the phone or email is masked wherever it appears,
    however it was written, even when the matcher would not find it."""
    text = "The caller gave 12345 and 12 345 as the number; mail is Bob at Example dot com"
    masked = mask_text(
        text, region=REGION, phones=("12345", "12 345"), emails=("bob at example dot com",)
    )
    assert (
        masked
        == f"The caller gave {PHONE_MASK} and {PHONE_MASK} as the number; mail is {EMAIL_MASK}"
    )


def test_a_submitted_phone_is_masked_in_its_digits_only_form_too() -> None:
    text = "Dial 919876543210 or (+91) 98765-43210"
    assert (
        mask_text(text, region=REGION, phones=("+91 98765 43210",))
        == f"Dial {PHONE_MASK} or {PHONE_MASK}"
    )


def test_the_masks_hold_no_digits_or_at_signs() -> None:
    assert not any(c.isdigit() or c == "@" for c in PHONE_MASK + EMAIL_MASK)


@given(text=st.text(max_size=200))
@settings(max_examples=200)
def test_masking_is_idempotent(text: str) -> None:
    once = mask_text(text, region=REGION)
    assert mask_text(once, region=REGION) == once


@given(
    text=st.text(
        alphabet=st.characters(blacklist_categories=("Nd", "No", "Nl"), blacklist_characters="@+"),
        max_size=200,
    )
)
@settings(max_examples=200)
def test_text_without_digits_or_at_signs_is_unchanged(text: str) -> None:
    assert mask_text(text, region=REGION) == text


def test_a_submitted_foreign_number_is_masked_in_its_national_form() -> None:
    """The matcher reads the organization's region; a number of another region written
    without its country code is found through the submitted value's national digits."""
    text = "call 50 123 4567 today, or +971501234567"
    assert mask_text(text, region=REGION, phones=("+971 50 123 4567",)) == (
        f"call {PHONE_MASK} today, or {PHONE_MASK}"
    )


@pytest.mark.parametrize(
    "token", ["1" * 200_000, "." * 200_000, "a" * 200_000, "a.b" * 60_000, "1 " * 100_000]
)
def test_a_long_run_masks_in_bounded_time(token: str) -> None:
    """Every pattern is bounded: an unbounded local part backtracked for minutes on a
    200,000-character run (the ingest cap), holding the GIL for the whole process."""
    started = time.perf_counter()

    mask_text(token, region=REGION, phones=("+91 98765 43210",), emails=("a@b.io",))

    assert time.perf_counter() - started < 5.0


# ---- the stored profile's reach (ADR-0036) --------------------------------------------------
SUBMITTED = ("+91 98765 40021",)


@pytest.mark.parametrize(
    ("text", "kept_out"),
    [
        ("mail jane dot doe at example dot com today", "jane dot doe at example"),
        ("jane.doe[at]example[dot]com", "jane.doe[at]example"),
        ("jane.doe (at) example (dot) com", "jane.doe (at) example"),
        ("JANE AT EXAMPLE DOT IN", "JANE AT EXAMPLE"),
        ("write to jane.doe @ example.com", "jane.doe @ example"),
        ("jane.doe@\nexample.com", "jane.doe@"),
        ("bob@localhost is mine", "bob@localhost"),
        ("bob@[203.0.113.5] works", "bob@["),
        ("<bob@corp.example.org>", "bob@corp"),
    ],
)
def test_loose_and_spoken_emails_are_masked(text: str, kept_out: str) -> None:
    masked = mask_text(text, region=REGION)

    assert kept_out not in masked and EMAIL_MASK in masked


@pytest.mark.parametrize(
    ("text", "kept_out"),
    [
        ("98765_40021 or 98765,40021", "40021"),
        ("98765\u200b40021 and 98765\u00ad40021", "40021"),
        ("PAN ABCDE1234F on file", "ABCDE1234F"),
        ("your otp is 482913", "482913"),
        ("482913 is the code", "482913"),
        ("PIN: 400001", "400001"),
    ],
)
def test_the_stored_profile_masks_what_a_matcher_or_a_keyword_finds(
    text: str, kept_out: str
) -> None:
    masked = mask_text(text, region=REGION, phones=SUBMITTED)

    assert kept_out not in masked, masked


@pytest.mark.parametrize(
    "text",
    [
        "it is nine eight seven six five four zero zero two one",
        "double nine eight seven six five four three two",
        "oh nine one, two three four five six",
        "nau aath saat chhe paanch char teen do ek",
        "98765 four zero zero two one",
        "card 4111 1111 1111 1111 expires",
        "aadhaar 2345 6789 0123 please",
        "account 001234567890",
    ],
)
def test_the_stored_profile_leaves_number_words_and_long_runs_as_they_were(text: str) -> None:
    """Conservative by design: what is stored under `mask_pii` is read by reviewers and
    scored again, so only what a phone matcher or a keyword finds is replaced. The same
    texts are masked when an LLM provider is sent them (`test_masking_egress.py`)."""
    assert mask_text(text, region=REGION, phones=SUBMITTED) == text


def test_the_default_profile_is_the_stored_one() -> None:
    text = "nine eight seven six five four three two one, rates 7.5, 7.75, 8.0, 8.25 percent"

    assert mask_text(text, region=REGION) == mask_text(text, region=REGION, profile=STORED) == text


@pytest.mark.parametrize(
    "text",
    [
        "Let's meet at the office at 10, dot the i's and cross the t's.",
        "I'll be at home; my son is at school.",
        "We have settled it at home. My daughter will take the bus.",
        "Look at it. In the end, call me at home. Do as you like.",
        "one or two cards, maybe three",
        "I paid Rs 1,23,456 on 12/03/2026 for 24 months",
        "Order 48213, invoice 2024-11, 6 items, Pincode 400001",
        "In 2023 and 2024 I had two cards.",
        "Customer: Yes, send me the details, I'm interested.",
        "Do one thing: call me at five.",
    ],
)
def test_ordinary_sentences_stay_as_they_are(text: str) -> None:
    assert mask_text(text, region=REGION) == text


@pytest.mark.parametrize(
    "token",
    [
        "a at " * 40_000,
        "a dot " * 33_000,
        "nine " * 40_000,
        "one a " * 33_000,
        "code 123456 " * 16_000,
        "ABCDE1234F " * 18_000,
        "x at y dot " * 18_000,
        "1 - " * 50_000,
        "a[at]b[dot]" * 18_000,
    ],
)
def test_the_stored_profile_masks_in_bounded_time(token: str) -> None:
    """Each pattern is bounded on 200,000 adversarial characters. The bound is generous, as
    `test_masking_egress.py`'s is: the phone matcher's worst case ("1 - ") takes 2.6 s on a
    quiet laptop, and a shared CI runner or a busy machine is slower. Backtracking would
    take minutes; linearity itself is held by that file's growth-ratio tests."""
    started = time.perf_counter()

    mask_text(token, region=REGION, phones=SUBMITTED, emails=("a@b.io",))

    assert time.perf_counter() - started < 15.0


@given(text=st.text(max_size=200))
@settings(max_examples=200)
def test_the_stored_profile_is_idempotent_on_the_new_masks_too(text: str) -> None:
    once = mask_text(text + " nine eight seven six five four three ABCDE1234F", region=REGION)
    assert mask_text(once, region=REGION) == once


# ---- numbers first, then addresses; no turn break (ADR-0036, fix round 4) -------------------


@pytest.mark.parametrize(
    "text",
    [
        "call 98765 43210 at work.in case I miss it",
        "call 98765 43210 at office.co",
        "98765 43210 at home dot com",
        "+91 98765 43210 at home dot com",
        "ring 98765 43210 at gmail dot com now",
        "call 98765 43210 @ work.in",
        "call 98765 43210@work.in",
        "ring 022 2345 6789 at office.in",
    ],
)
def test_a_phone_in_groups_before_an_address_look_alike_is_masked_whole(text: str) -> None:
    """The spoken-address pattern ran before the phone matcher and took the last group of a
    number for the local part of an address (`98765 [email]`), which left the first groups
    stored; the number is masked first now, and its mask is read as part of the address."""
    masked = mask_text(text, region=REGION)

    assert not any(char.isdigit() for char in masked), masked
    assert EMAIL_MASK in masked


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        (
            "Customer: you can call 98765 43210 at work. In case I miss it",
            "Customer: you can call [phone] at work. In case I miss it",
        ),
        ("98765 43210 dot look at it. In the end", "[phone] dot look at it. In the end"),
        ("98765 43210 डोट look at it. In the end", "[phone] डोट look at it. In the end"),
    ],
)
def test_the_stored_profile_masks_the_phone_and_not_the_sentence_after_it(
    text: str, masked: str
) -> None:
    """It reads a written dot between the labels of an address, never with a space after
    it: "at work. In case" is a sentence, and the number before it is masked alone."""
    assert mask_text(text, region=REGION) == masked


@settings(max_examples=300, deadline=None)
@given(
    first=st.sampled_from("6789"),
    digits=st.text(alphabet="0123456789", min_size=9, max_size=9),
    separator=st.sampled_from([" ", "-", "  ", ", "]),
    lead=st.sampled_from(["", "call ", "+91 "]),
    tail=st.sampled_from(
        [
            " at work.in case I miss it",
            " at home dot com",
            " at gmail dot com now",
            " @ work.in",
            "@work.in",
            " at office.co",
            " underscore x at gmail dot com",
        ]
    ),
)
def test_words_that_read_as_an_address_never_leave_more_of_a_phone_stored(
    first: str, digits: str, separator: str, lead: str, tail: str
) -> None:
    number = first + digits
    written = f"{number[:5]}{separator}{number[5:]}"

    alone = mask_text(f"{lead}{written} thanks", region=REGION)
    followed = mask_text(f"{lead}{written}{tail} thanks", region=REGION)

    assert sum(c.isdigit() for c in followed) <= sum(c.isdigit() for c in alone), (followed, alone)


def test_a_private_use_character_is_not_a_separator_to_the_stored_profile() -> None:
    """The egress profile reads a customer turn's break as one private-use character and
    lets a submitted phone run over it. The stored profile reads no break, so a text that
    holds the character, which normalized text never does, is not read as a phone's digits."""
    text = "the file 98765\ue00043210.wav"

    assert mask_text(text, region=REGION, phones=("+91 98765 43210",)) == text


# ---- a number written next to an address (ADR-0036, fix round 5) ---------------------------


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        ("jane.doe@example.com9876543210", "[email][phone]"),
        ("jane.doe@example.com+91 98765 43210", "[email][phone]"),
        ("jane dot doe at gmail dot com 9876543210", "[email] [phone]"),
        # one chain of digit groups to the matcher, which reads the last ten digits alone
        ("call 98765 43210 9876543210@gmail.com", "call [phone] [email]"),
        ("call 98765 43210 9876543210@gmail.com 98765 43210", "call [phone] [email] [phone]"),
        # what the matcher has always refused: a number a letter touches, and 5 digits
        ("jane.doe@example.com9876543210abc", "[email]9876543210abc"),
        ("abc98765 43210 jane.doe@example.com", "abc98765 43210 [email]"),
        ("jane.doe@example.com98765", "[email]98765"),
    ],
)
def test_a_number_written_next_to_an_address_is_read_once_the_address_is_a_mask(
    text: str, masked: str
) -> None:
    """Numbers are masked before addresses, so the matcher met `...com9876543210` (it refuses
    a number a letter touches) and one chain of groups where an address's digits followed a
    number's. It reads what is next to an address mask a second time; round 3 read it once, as
    the address ran first, and so does this."""
    assert mask_text(text, region=REGION) == masked
    assert mask_text(masked, region=REGION) == masked


def test_the_matcher_reads_the_text_once_and_then_only_what_is_next_to_an_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The matcher is the slowest pass: the second look is a window of what is written next to
    each address (overlapping windows are one), not the text again."""
    sizes: list[int] = []
    read = masking._mask_matches

    def spying(text: str, region: str) -> str:
        sizes.append(len(text))
        return read(text, region)

    monkeypatch.setattr(masking, "_mask_matches", spying)
    text = "word " * 20_000 + "jane.doe@example.com9876543210" + " word" * 20_000

    assert mask_text(text, region=REGION).count("[phone]") == 1
    assert sizes[0] == len(text) and len(sizes) == 2 and sizes[1] <= 200

    sizes.clear()
    mask_text("no address, and a number 98765 43210 " * 5_000, region=REGION)
    assert len(sizes) == 1  # nothing is read a second time where there is no address


@pytest.mark.parametrize(
    "emails", [("rahul_9876543210@localcorp",), ("a9876543210@b", "rahul_9876543210@localcorp")]
)
def test_a_submitted_address_the_pattern_does_not_read_is_masked_by_value(
    emails: tuple[str, ...],
) -> None:
    for email in emails:
        masked = mask_text(f"mail {email} now", region=REGION, emails=emails)

        assert masked == f"mail {EMAIL_MASK} now"

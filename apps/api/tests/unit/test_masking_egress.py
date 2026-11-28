"""The egress profile of `domain/masking.py` (ADR-0036): what leaves for an LLM provider.

Privacy over fidelity. On top of the core it shares with the stored profile (the numbers a
phone matcher reads, the submitted identifiers, a PAN-like token, a 6-digit code by its
keyword) it masks what the security review showed a provider could be sent: addresses
written or spoken loosely, numbers read out as words, long digit runs under any
separators, and codes read digit by digit, each also when the customer dictates it over
several turns with the agent answering between (and past a turn of fillers or of the
customer's own answers, "yes" and "right", alone). Numbers are masked before addresses
are read, so an address look-alike after a number takes none of it. It
over-masks ordinary text on purpose (rate lists, years in a row, timestamps, long
amounts): those leave as `[number]`, where the stored profile, which a person reads,
leaves them as they were.

Every bypass of the review's probe that the profile covers is a case below; so is each
over-mask it accepts, with the stored profile shown to leave the same text alone. Both
profiles are held to linear time on 200,000 adversarial characters: a spoken-address
pattern whose words and joiners shared `-` and `_` took more than twenty seconds on
1,000 characters of `a-a-a-...`. What neither detects is what the consent statement says it
does not: names, addresses, other free-form identifiers, and the forms in `RESIDUALS`."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from intentguard.domain.masking import (
    CODE_MASK,
    EGRESS,
    EMAIL_MASK,
    NUMBER_MASK,
    PAN_MASK,
    PHONE_MASK,
    STORED,
    Profile,
    mask_for_egress,
    mask_text,
)
from intentguard.scoring import pipeline
from intentguard.scoring.llm import prompt

REGION = "IN"
SUBMITTED_PHONES = ("+91 98765 40021",)
SUBMITTED_EMAILS = ("jane.doe@example.com",)


def egress(text: str) -> str:
    return mask_for_egress(text, region=REGION, phones=SUBMITTED_PHONES, emails=SUBMITTED_EMAILS)


def stored(text: str) -> str:
    return mask_text(text, region=REGION, phones=SUBMITTED_PHONES, emails=SUBMITTED_EMAILS)


# ---- addresses ---------------------------------------------------------------------------

# Each is the address alone: in a sentence the profile masks all of it and no more.
READ_BY_BOTH = [
    "jane dot doe at example dot com",
    "jane[at]example[dot]com",
    "jane (at) example (dot) com",
    "JANE AT EXAMPLE DOT COM",
    "jane.doe @ example.com",
    "jane.doe@\nexample.com",
    "bob@localhost",
    "bob@[203.0.113.5]",
    "jane_doe-x at gmail dot com",
    "jane at example dot info",
]
READ_BY_EGRESS_ONLY = [
    "jane dot doe at the rate gmail dot com",
    "jane at the rate of gmail dot com",
    "jane dot doe at sign gmail dot com",
    "jane underscore doe at gmail dot com",
    "jane dash doe at gmail dot com",
    "jane hyphen doe at gmail dot com",
    "jane - doe at gmail dot com",
    "jane _ doe at gmail dot com",
    "jane at example dot online",
    "jane at example dot dev",
    "jane at example dot app",
    "jane at gmail . com",
    "jane@gmail . com",
    "jane dot doe at um gmail dot com",
    "a dot b dot c dot d dot e dot f at gmail dot com",
    "jane at a dot b dot c dot d dot e dot com",
    "जेन ऐट जीमेल डॉट कॉम",
]


@pytest.mark.parametrize("address", [*READ_BY_BOTH, *READ_BY_EGRESS_ONLY])
def test_an_address_in_a_sentence_is_masked_whole(address: str) -> None:
    assert egress(f"write to {address} please") == f"write to {EMAIL_MASK} please"


@pytest.mark.parametrize("address", READ_BY_BOTH)
def test_the_stored_profile_reads_the_common_forms_of_an_address(address: str) -> None:
    assert stored(f"write to {address} please") == f"write to {EMAIL_MASK} please"


@pytest.mark.parametrize("address", READ_BY_EGRESS_ONLY)
def test_the_stored_profile_does_not_read_these_forms_of_an_address_whole(address: str) -> None:
    """Conservative: a spoken form with a filler, "at the rate", a dash, a top-level domain
    nobody listed, spaces round a written dot. Part of an address may still be masked, but
    not all of it: the egress profile is what a provider is sent."""
    assert stored(f"write to {address} please") != f"write to {EMAIL_MASK} please"


@pytest.mark.parametrize(
    "text",
    [
        "let us meet at the office dot com",
        "ask priya at the branch dot office",
        "I'll be at home; my son is at school.",
        "Let's meet at the office at 10, dot the i's and cross the t's.",
        "We have settled it at home. My daughter will take the bus.",
    ],
)
def test_ordinary_sentences_with_at_and_dot_stay_as_they_are(text: str) -> None:
    assert egress(text) == text


# ---- numbers -----------------------------------------------------------------------------

# (text, what the egress profile leaves): digits, number words and the codes read out.
NUMBERS = [
    ("nine eight seven six five four three two one zero", CODE_MASK),
    ("it is nine eight seven six five four zero zero two one", f"it is {CODE_MASK}"),
    ("oh nine one, two three four five six", CODE_MASK),
    ("double nine eight seven six five four three two", PHONE_MASK),
    ("dabal nine eight seven six five four three", PHONE_MASK),
    ("ek do teen char paanch chhe saat aath nau", CODE_MASK),
    ("nau aath sat chhe panch chaar teen do ek", CODE_MASK),
    ("nau aath saath chhah panch chaar teen do ek sifar", CODE_MASK),
    ("नौ आठ सात छह पांच चार तीन दो एक शून्य", CODE_MASK),
    ("nine eight seven six uh five four three two one", CODE_MASK),
    ("nine eight seven six, um, five four three two one", CODE_MASK),
    ("nine eight seven six ... five four three two one", CODE_MASK),
    ("98765 four zero zero two one", PHONE_MASK),
    ("9     8     7     6     5     4     3     2     1", CODE_MASK),
    ("98765:40021", NUMBER_MASK),
    ("98765+40021", NUMBER_MASK),
    ("98'765'40021", NUMBER_MASK),
    ("98765/40021", PHONE_MASK),
    ("98765_40021 or 98765,40021", f"{PHONE_MASK} or {PHONE_MASK}"),
    ("card 4111 1111 1111 1111 expires", f"card {NUMBER_MASK} expires"),
    ("aadhaar 2345 6789 0123 please", f"aadhaar {NUMBER_MASK} please"),
    ("account 001234567890", f"account {NUMBER_MASK}"),
    ("my otp is 4 8 2 9 1 3", f"my otp is {CODE_MASK}"),
    ("otp is four eight two nine one three", f"otp is {CODE_MASK}"),
    ("the otp that just came is 482913", f"the otp that just came is {CODE_MASK}"),
    ("otp\n482913", f"otp\n{CODE_MASK}"),
    ("otp 4829135", f"otp {CODE_MASK}"),
    ("your otp is 482913", f"your otp is {CODE_MASK}"),
    ("482913 is the code", f"{CODE_MASK} is the code"),
    ("PIN: 400001", f"PIN: {CODE_MASK}"),
    ("PAN ABCDE1234F on file", f"PAN {PAN_MASK} on file"),
    ("pan abcde1234f", f"pan {PAN_MASK}"),
    ("pan ABCDE 1234F", f"pan {PAN_MASK}"),
    ("a\u200b9\u200b8\u200b7\u200b6\u200b5\u200b4\u200b3\u200b2\u200b1", f"a\u200b{CODE_MASK}"),
]


@pytest.mark.parametrize(("text", "masked"), NUMBERS)
def test_a_number_in_any_of_its_written_or_spoken_forms_is_masked(text: str, masked: str) -> None:
    assert egress(text) == masked


@pytest.mark.parametrize(
    ("turns", "masked"),
    [
        (
            "Customer: my number is 98765\nCustomer: 12345 thanks",
            f"Customer: my number is {NUMBER_MASK}\nCustomer: {NUMBER_MASK} thanks",
        ),
        (
            "Customer: 98765\nCustomer: 12345\nCustomer: ok",
            f"Customer: {NUMBER_MASK}\nCustomer: {NUMBER_MASK}\nCustomer: ok",
        ),
        # the organization's own submitted phone, dictated over two turns: a phone
        (
            "Customer: my number is 98765\nCustomer: 40021 thanks",
            f"Customer: my number is {PHONE_MASK}\nCustomer: {PHONE_MASK} thanks",
        ),
        (
            "Customer: 1234\nCustomer: 5678\nCustomer: 90",
            f"Customer: {NUMBER_MASK}\nCustomer: {NUMBER_MASK}\nCustomer: {NUMBER_MASK}",
        ),
        # fewer than 9 digits across the turns, or a turn between: left as they are
        (
            "Customer: it is 98765\nCustomer: and no more",
            "Customer: it is 98765\nCustomer: and no more",
        ),
        (
            "Customer: it is 98765\nAgent: sorry?\nCustomer: 40021",
            "Customer: it is 98765\nAgent: sorry?\nCustomer: 40021",
        ),
    ],
)
def test_a_number_dictated_over_consecutive_customer_turns_is_masked(
    turns: str, masked: str
) -> None:
    assert egress(turns) == masked


def test_the_numbers_the_stored_profile_leaves_are_masked_for_a_provider() -> None:
    for text, _ in NUMBERS:
        if stored(text) == text:
            assert egress(text) != text, text


def test_a_phone_the_organization_submitted_is_masked_in_words_too() -> None:
    text = "nine eight seven six five four zero zero two one"

    assert mask_for_egress(text, region=REGION, phones=SUBMITTED_PHONES) == CODE_MASK


# ---- over-masking, by design --------------------------------------------------------------

# (text, what the egress profile sends). The stored profile leaves every one as it was.
BY_DESIGN = [
    (
        "FD rates are 7.5, 7.75, 8.0, 8.25 percent for you",
        f"FD rates are {NUMBER_MASK} percent for you",
    ),
    (
        "I was with the bank in 2019, 2020, 2021 and 2022",
        f"I was with the bank in {NUMBER_MASK} and 2022",
    ),
    ("EMIs of 4500, 4500, 4500 for three months", f"EMIs of {NUMBER_MASK} for three months"),
    ("the call was at 2026-11-23 14:05:33 sir", f"the call was at {NUMBER_MASK} sir"),
    ("a limit of 10,00,00,000 rupees", f"a limit of {NUMBER_MASK} rupees"),
    ("your reference number is 4521 7788 90", f"your reference number is {NUMBER_MASK}"),
    ("I need one 100000 rupee card", f"I need {PHONE_MASK} rupee card"),
    ("three 100,000 rupee notes", f"{PHONE_MASK} rupee notes"),
    ("Oh do do do do do do do", CODE_MASK),
    ("ten nine eight seven six five four three two one", f"ten {CODE_MASK}"),
    ("one two three four five six seven days", f"{CODE_MASK} days"),
    (
        "I will be at the office dot. Then at home. com is the best",
        f"I will be at the office dot. {EMAIL_MASK} is the best",
    ),
    ("look at the dot on the map at in the corner", f"{EMAIL_MASK} the map at in the corner"),
    (
        "Look at it. In the end, call me at home. Do as you like.",
        f"{EMAIL_MASK} the end, call me at home. Do as you like.",
    ),
]


@pytest.mark.parametrize(("text", "masked"), BY_DESIGN)
def test_the_egress_profile_over_masks_these_and_the_stored_profile_does_not(
    text: str, masked: str
) -> None:
    assert egress(text) == masked
    assert stored(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "In 2023 and 2024 I had two cards.",
        "Order 48213, invoice 2024-11, 6 items, Pincode 400001",
        "I paid Rs 1,23,456 on 12/03/2026 for 24 months",
        "a limit of 1,00,00,000 rupees",
        "I pay 25000 and 18000 and 12000 every month",
        "born 1985 and my son 2010 and daughter 2012",
        "one or two cards, maybe three",
        "Do one thing: call me at five.",
        "Customer: Yes, send me the details, I'm interested.",
    ],
)
def test_the_egress_profile_leaves_short_numbers_dates_and_amounts_alone(text: str) -> None:
    assert egress(text) == text


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        ("my pin code is 560001 in Bangalore", f"my pin code is {CODE_MASK} in Bangalore"),
        (
            "use the offer code 482913 at the branch",
            f"use the offer code {CODE_MASK} at the branch",
        ),
        ("call 1800 123 4567 toll free", f"call {PHONE_MASK} toll free"),
    ],
)
def test_the_core_both_profiles_share_masks_a_keyword_code_and_a_matched_number(
    text: str, masked: str
) -> None:
    """A 6-digit number next to "pin" or "code" is masked wherever it comes from, a postal
    pin code and an offer code included, and a number the phone matcher reads is a phone."""
    assert egress(text) == stored(text) == masked


# ---- what a customer says over several turns (ADR-0036, fix round 3) ---------------------

T = "\nCustomer: "  # the scoped text's break between two of the customer's turns
FILLER_TURNS = [
    *("um", "uh", "hmm", "ok", "okay", "uhh", "mm", "उम", "हम्म", "ओके"),
    # the customer answers the agent who read a part of it back
    *("yes", "yeah", "yep", "ya", "haan", "han", "right", "sure", "correct", "alright", "ji"),
    *("हाँ", "हां", "जी", "ठीक है", "yes, sure", "okay okay", "um, yeah", "haan ji"),
]

# (text, what the egress profile sends): a number or an address the customer dictates over
# turns, which the agent's turns (stripped from the scoped text) once separated. Each turn
# keeps its own mask, so the turns stay; a turn of fillers alone between them is kept as said.
OVER_TURNS = [
    # number words
    (
        f"Customer: nine eight seven six five{T}four three two one zero",
        f"Customer: {CODE_MASK}{T}{CODE_MASK}",
    ),
    (
        f"Customer: my number is nine eight seven six five{T}four three two one zero thanks",
        f"Customer: my number is {CODE_MASK}{T}{CODE_MASK} thanks",
    ),
    (
        f"Customer: nine eight seven{T}six five four{T}three two one zero",
        f"Customer: {CODE_MASK}{T}{CODE_MASK}{T}{CODE_MASK}",
    ),
    (
        f"Customer: my otp is four eight two{T}nine one three",
        f"Customer: my otp is {CODE_MASK}{T}{CODE_MASK}",
    ),
    (f"Customer: नौ आठ सात छह पांच{T}चार तीन दो एक शून्य", f"Customer: {CODE_MASK}{T}{CODE_MASK}"),
    (
        f"Customer: ek do teen char{T}paanch chhe saat aath nau",
        f"Customer: {CODE_MASK}{T}{CODE_MASK}",
    ),
    (
        f"Customer: double nine eight seven{T}six five four three two",
        f"Customer: {PHONE_MASK}{T}{PHONE_MASK}",
    ),
    # digits, and digits with number words
    (f"Customer: 98765{T}12345", f"Customer: {NUMBER_MASK}{T}{NUMBER_MASK}"),
    (f"Customer: card 4111 1111{T}1111 1111", f"Customer: card {NUMBER_MASK}{T}{NUMBER_MASK}"),
    (f"Customer: 98765{T}four zero zero two one", f"Customer: {PHONE_MASK}{T}{PHONE_MASK}"),
    # spoken and written addresses
    (
        f"Customer: my email is jane dot doe at{T}gmail dot com",
        f"Customer: my email is {EMAIL_MASK}{T}{EMAIL_MASK}",
    ),
    (f"Customer: jane dot{T}doe at gmail dot com", f"Customer: {EMAIL_MASK}{T}{EMAIL_MASK}"),
    (
        f"Customer: jane dot doe{T}at gmail{T}dot com",
        f"Customer: {EMAIL_MASK}{T}{EMAIL_MASK}{T}{EMAIL_MASK}",
    ),
    (
        f"Customer: write to jane at the rate{T}gmail dot com",
        f"Customer: write to {EMAIL_MASK}{T}{EMAIL_MASK}",
    ),
    (f"Customer: jane.doe@{T}example.com", f"Customer: {EMAIL_MASK}{T}{EMAIL_MASK}"),
    (f"Customer: jane.doe{T}@example.com", f"Customer: {EMAIL_MASK}{T}{EMAIL_MASK}"),
    (f"Customer: जेन एट{T}जीमेल डाट कॉम", f"Customer: {EMAIL_MASK}{T}{EMAIL_MASK}"),
]


@pytest.mark.parametrize(("text", "masked"), OVER_TURNS)
def test_a_number_or_an_address_dictated_over_turns_is_masked_turn_by_turn(
    text: str, masked: str
) -> None:
    assert egress(text) == masked
    assert egress(text).count(T) == text.count(T)  # the turns are all still there


@pytest.mark.parametrize(("text", "masked"), OVER_TURNS)
def test_the_stored_profile_joins_no_turns(text: str, masked: str) -> None:
    """A person reads what is stored, a turn at a time: it replaces what one line holds (a
    keyword's code, a number the matcher reads, an address written whole in a turn) and
    reads no run across a break, so it leaves what the egress profile masks."""
    kept = stored(text)

    assert kept.count(T) == text.count(T) and kept != masked


@pytest.mark.parametrize(
    "text",
    [
        f"Customer: nine eight seven six five{T}four three two one zero",
        f"Customer: 98765{T}12345",
        f"Customer: jane dot doe at{T}gmail dot com",
        f"Customer: 98765{T}um{T}12345",
    ],
)
def test_the_stored_profile_leaves_a_run_over_turns_as_it_was(text: str) -> None:
    assert stored(text) == text


@pytest.mark.parametrize("filler", FILLER_TURNS)
@pytest.mark.parametrize(
    ("before", "after", "mask"),
    [
        ("nine eight seven six five", "four three two one zero", CODE_MASK),
        ("98765", "12345", NUMBER_MASK),
        ("jane dot doe at", "gmail dot com", EMAIL_MASK),
        ("jane.doe@", "example.com", EMAIL_MASK),
        ("नौ आठ सात छह पांच", "चार तीन दो एक शून्य", CODE_MASK),
        ("जेन एट", "जीमेल डाट कॉम", EMAIL_MASK),
    ],
)
def test_a_turn_of_fillers_alone_does_not_break_the_chain(
    filler: str, before: str, after: str, mask: str
) -> None:
    text = f"Customer: {before}{T}{filler}{T}{after}"

    assert egress(text) == f"Customer: {mask}{T}{filler}{T}{mask}"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("nine eight seven six five", "four three two one zero"),
        ("98765", "12345"),
        ("jane dot doe at", "gmail dot com"),
    ],
)
def test_a_few_filler_turns_chain_and_many_or_a_word_break_it(before: str, after: str) -> None:
    """Up to three turns of fillers alone are skipped (an address takes more: each gap
    around its `at` skips three, and the `at` may be followed by a filler of its own);
    ten, or a turn that says anything, end the chain. An answer to the agent ("yes",
    "right", "haan") says nothing of the number; a refusal or a request does."""
    for between, chained in [
        (T.join(["um", "uh", "hmm"]), True),
        (T.join(["um", "uh", "hmm", "ok", "okay"] * 2), False),
        (T.join(["yes", "sure", "haan"]), True),
        ("ok sure", True),  # two fillers in a turn say nothing
        ("yes, right", True),
        ("yes please", False),  # a turn that says something
        ("no", False),  # a correction is on its way
        ("no, wait", False),
        ("um, I mean", False),
        ("", True),  # an empty turn says nothing (the scoped text has none)
    ]:
        text = f"Customer: {before}{T}{between}{T}{after}"
        masked = egress(text)
        assert (masked != text) is chained, (between, masked)


def test_a_turn_between_that_is_the_agents_breaks_the_chain() -> None:
    """The agent's turns are stripped from the scoped text; a text that still holds one is
    not one customer's run."""
    text = f"Customer: nine eight seven six five\nAgent: sorry?{T}four three two one zero"

    assert egress(text) == text


@pytest.mark.parametrize(
    "text",
    [
        f"Customer: one two three{T}four five",  # five words in all: not a number
        f"Customer: I will look at{T}the thing",  # an `at` and no address after it
        f"Customer: I have 98765{T}and no more",  # five digits
        f"Customer: jane dot doe at{T}sorry, what?{T}gmail dot com",  # a turn that says something
        f"Customer: nine eight seven six five{T}yes please{T}four three two one zero",
        f"Customer: nine eight seven six five{T}no{T}four three two one zero",
        f"Customer: um{T}um{T}um{T}um{T}um",  # fillers and nothing else
        f"Customer: yes{T}yes{T}yes",  # answers and nothing else
        f"Customer: ok{T}ok",
    ],
)
def test_turns_that_only_come_near_a_chain_are_left_as_they_are(text: str) -> None:
    assert egress(text) == text


def test_a_private_use_character_in_the_text_is_never_read_as_a_turn_break() -> None:
    """The break is a private-use character that normalized text cannot hold; one that
    reaches the profile anyway is a space, and none is ever sent."""
    text = "Customer: nine eight seven six five\ue000four three two one zero"

    masked = egress(text)

    assert "\ue000" not in masked and masked == CODE_MASK.join(["Customer: ", ""])


@settings(max_examples=300, deadline=None)
@given(
    parts=st.lists(
        st.sampled_from(
            [T, T, "one", "nine", "9", "um", "ok", "at", "dot", "jane", " ", "@", "com", "\ue000"]
        ),
        max_size=40,
    )
)
def test_no_text_comes_out_holding_the_turn_marker(parts: list[str]) -> None:
    assert "\ue000" not in egress("Customer: " + "".join(parts))


# ---- an answer to the agent does not end a number (ADR-0036, fix round 4) ---------------------


@pytest.mark.parametrize(
    ("turns", "masked"),
    [
        (f"Customer: 98765{T}yes{T}43210", f"Customer: {NUMBER_MASK}{T}yes{T}{NUMBER_MASK}"),
        (
            f"Customer: my number is 98765{T}yeah{T}43210 thanks",
            f"Customer: my number is {NUMBER_MASK}{T}yeah{T}{NUMBER_MASK} thanks",
        ),
        (
            f"Customer: nine eight seven six five{T}yes{T}four three two one zero",
            f"Customer: {CODE_MASK}{T}yes{T}{CODE_MASK}",
        ),
        (
            f"Customer: jane dot doe at{T}haan{T}gmail dot com",
            f"Customer: {EMAIL_MASK}{T}haan{T}{EMAIL_MASK}",
        ),
        (f"Customer: 98765{T}हाँ{T}43210", f"Customer: {NUMBER_MASK}{T}हाँ{T}{NUMBER_MASK}"),
        (f"Customer: 98765{T}जी{T}43210", f"Customer: {NUMBER_MASK}{T}जी{T}{NUMBER_MASK}"),
        (
            f"Customer: 98765{T}yes, right{T}43210",
            f"Customer: {NUMBER_MASK}{T}yes, right{T}{NUMBER_MASK}",
        ),
        (
            f"Customer: 4111 1111{T}yes{T}1111{T}right{T}sure{T}1111",
            f"Customer: {NUMBER_MASK}{T}yes{T}{NUMBER_MASK}{T}right{T}sure{T}{NUMBER_MASK}",
        ),
    ],
)
def test_an_answer_to_the_agent_between_two_parts_of_a_number_does_not_end_it(
    turns: str, masked: str
) -> None:
    """The agent reads a part back ("is that 98765?") and the customer says "yes" and goes on:
    the scoped text holds the customer's side alone, `98765` / `yes` / `43210`. The answer is
    kept as it was said; what it sits between is masked turn by turn."""
    assert egress(turns) == masked


# ---- numbers are masked before addresses are read (ADR-0036, fix round 4) ---------------------

# (text, what the egress profile sends). A number written in groups, then words that read as an
# address ("at work. In case ...", a spoken dot): the address patterns used to run first and take
# the last group for the local part of an address, so the groups before it were sent as written
# (`98765 [email]`, `2345 6789 [email]`). Now the number is a mask when they run, and the mask
# is read as part of the address, which is masked whole (over-masking, by design, as the
# sentence "look at it. In the end" is).
BEFORE_AN_ADDRESS = [
    (
        "Customer: you can call 98765 43210 at work. In case I miss it",
        f"Customer: you can call {EMAIL_MASK} case I miss it",
    ),
    (
        "Customer: My aadhaar is 2345 6789 0123 at home. In the evening",
        f"Customer: My aadhaar is {EMAIL_MASK} the evening",
    ),
    ("Customer: 98765 43210 डोट look at it. In the end", f"Customer: {EMAIL_MASK} the end"),
    ("Customer: 98765 43210 dot look at it. In the end", f"Customer: {EMAIL_MASK} the end"),
    (
        "Customer: reach me on +91 98765 43210 at office. In the afternoon",
        f"Customer: reach me on {EMAIL_MASK} the afternoon",
    ),
    (
        "Customer: card 4111 1111 1111 1111 at home. In the evening",
        f"Customer: card {EMAIL_MASK} the evening",
    ),
    (
        "Customer: my pan is ABCDE 1234F at work. In the evening",
        f"Customer: my pan is {EMAIL_MASK} the evening",
    ),
    (
        "Customer: nine eight seven six five four three two one at work. In case",
        f"Customer: {EMAIL_MASK} case",
    ),
    (
        "Customer: call 98765 43210 at work.in case I miss it",
        f"Customer: call {EMAIL_MASK} case I miss it",
    ),
    ("Customer: 98765 43210@work.in", f"Customer: {EMAIL_MASK}"),
    ("Customer: 98765 43210 @ work.in", f"Customer: {EMAIL_MASK}"),
    (
        f"Customer: call 98765{T}43210 at work. In case I miss it",
        f"Customer: call {NUMBER_MASK}{T}{EMAIL_MASK} case I miss it",
    ),
    (
        f"Customer: call 98765{T}yes{T}43210 at work. In case I miss it",
        f"Customer: call {NUMBER_MASK}{T}yes{T}{EMAIL_MASK} case I miss it",
    ),
    (f"Customer: 98765 43210 at{T}gmail dot com", f"Customer: {EMAIL_MASK}{T}{EMAIL_MASK}"),
]


@pytest.mark.parametrize(("text", "masked"), BEFORE_AN_ADDRESS)
def test_a_number_written_in_groups_is_masked_whole_before_an_address_is_read(
    text: str, masked: str
) -> None:
    assert egress(text) == masked
    assert not any(char.isdigit() for char in masked), "each case pins a text with no digit left"


@pytest.mark.parametrize(
    "text",
    [
        "Customer: you can call 98765 43210 at work. In case I miss it",
        f"Customer: you can call 98765{T}43210 at work. In case I miss it",
    ],
)
def test_the_customers_own_submitted_phone_is_masked_whole_before_an_address_is_read(
    text: str,
) -> None:
    """The submitted phone, the very number said, is a number the profile knows: no digit of
    it is sent, with the address-looking words after it or without."""
    masked = mask_for_egress(text, region=REGION, phones=("+91 98765 43210",))

    assert not any(char.isdigit() for char in masked), masked
    assert masked.count(T) == text.count(T)


# An address whose local part, or whose word, is a number: masked first as the number it is, then
# read as the address it is, from the mask. The domain is not left behind.
NUMBER_IN_AN_ADDRESS = [
    "9876543210@gmail.com",
    "rahul9876543210@gmail.com",
    "rahul.98765.43210@example.co.in",
    "ABCDE1234F@gmail.com",
    "jane@12345678901.com",
    "rahul 9876543210 at gmail dot com",
    "98765 43210 at gmail dot com",
    "jane at 9876543210 dot com",
    "otp 482913 at gmail dot com",
    "jane@98765-43210.org",
    "jane.doe@mail.9876543210.example.com",
    "bob@[192.168.100.200]",  # an IP literal of 12 digits is a run of digits to the pass for them
    "bob@[2001:0db8:85a3:0000:0000:8a2e:0370:7334]",
]


@pytest.mark.parametrize("address", NUMBER_IN_AN_ADDRESS)
def test_an_address_with_a_number_in_it_is_masked_whole(address: str) -> None:
    masked = egress(f"write to {address} please")

    assert not any(char.isdigit() for char in masked), masked
    assert "@" not in masked and "gmail" not in masked and "example" not in masked, masked
    assert masked.startswith("write to ") and masked.endswith(" please")


@pytest.mark.parametrize("address", NUMBER_IN_AN_ADDRESS)
def test_the_stored_profile_masks_an_address_with_a_number_in_it_whole_too(address: str) -> None:
    masked = stored(f"write to {address} please")

    assert "@" not in masked and "gmail" not in masked and "example" not in masked, masked
    assert masked.startswith("write to ") and masked.endswith(" please")


def test_a_mask_in_the_text_is_part_of_an_address_but_an_email_mask_is_not() -> None:
    """Numbers are masked first, so their masks are what an address pattern meets; the mask of
    an address is not a word of one (two addresses side by side are two)."""
    assert egress(f"{PHONE_MASK} at gmail dot com") == EMAIL_MASK
    assert egress(f"{NUMBER_MASK}@example.com") == EMAIL_MASK
    assert egress(f"{EMAIL_MASK} at gmail dot com") == f"{EMAIL_MASK} at gmail dot com"


GROUPINGS = [(5, 5), (4, 4, 4), (4, 4, 4, 4), (3, 3, 4), (3, 4, 3), (2, 4, 4), (6, 6), (3, 3, 3)]
SEPARATORS = [" ", "-", "  ", ", ", ".", "_"]
LEADS = ["", "my number is ", "you can call ", "aadhaar ", "card "]
# Words after a number that read as the rest of an address, or that begin one.
ADDRESS_LOOK_ALIKES = [
    " at work. In case I miss it",
    " at home. In the evening",
    " dot look at it. In the end",
    " डोट look at it. In the end",
    " at gmail dot com",
    " at the rate gmail dot com",
    " at sign gmail dot com",
    "@gmail.com",
    " @ work.in",
    " at work.in",
    " underscore x at gmail dot com",
    " at office.co now",
    " at jane dot doe at example dot com",
]


def _readable_digits(text: str) -> int:
    return sum(char.isdigit() for char in text)


def _in_groups(digits: str, grouping: tuple[int, ...], separator: str) -> str:
    parts, start = [], 0
    for size in grouping:
        parts.append(digits[start : start + size])
        start += size
    return separator.join(parts)


@settings(max_examples=500, deadline=None)
@given(
    digits=st.text(alphabet="0123456789", min_size=16, max_size=16),
    grouping=st.sampled_from(GROUPINGS),
    separator=st.sampled_from(SEPARATORS),
    lead=st.sampled_from(LEADS),
    tail=st.sampled_from(ADDRESS_LOOK_ALIKES),
)
def test_no_digit_of_a_number_in_groups_is_sent_whatever_follows_it(
    digits: str, grouping: tuple[int, ...], separator: str, lead: str, tail: str
) -> None:
    """A phone, an Aadhaar or a card number written in the usual groups: not a digit of it
    survives next to an address mask, however the words after it read."""
    number = _in_groups(digits, grouping, separator)

    sent = egress(f"Customer: {lead}{number}{tail} thanks")

    assert _readable_digits(sent) == 0, sent


@settings(max_examples=500, deadline=None)
@given(
    digits=st.text(alphabet="0123456789", min_size=16, max_size=16),
    grouping=st.sampled_from([*GROUPINGS, (5, 5, 5), (1, 9)]),
    separator=st.sampled_from([*SEPARATORS, "/", " - "]),
    lead=st.sampled_from(LEADS),
    tail=st.sampled_from(ADDRESS_LOOK_ALIKES),
)
def test_words_that_read_as_an_address_never_leave_more_of_a_number_readable(
    digits: str, grouping: tuple[int, ...], separator: str, lead: str, tail: str
) -> None:
    """The property behind the order of the passes: whatever follows a number, however much
    of an address it looks like, no more of the number's digits are sent than when it stands
    alone (a phone matcher reading a part of a very long number leaves the rest: that is the
    same with and without the words after it)."""
    number = _in_groups(digits, grouping, separator)
    alone = egress(f"Customer: {lead}{number} thanks")
    followed = egress(f"Customer: {lead}{number}{tail} thanks")

    assert _readable_digits(followed) <= _readable_digits(alone), (followed, alone)


@settings(max_examples=300, deadline=None)
@given(
    digits=st.text(alphabet="0123456789", min_size=16, max_size=16),
    grouping=st.sampled_from(GROUPINGS),
    tail=st.sampled_from(ADDRESS_LOOK_ALIKES),
)
def test_an_address_look_alike_after_a_number_dictated_over_turns_leaves_no_more_of_it(
    digits: str, grouping: tuple[int, ...], tail: str
) -> None:
    """The same when the number's first group is said in one turn and the rest in the next,
    the address look-alike closing the second."""
    first, *rest = _in_groups(digits, grouping, " ").split(" ")
    text = f"Customer: my number is {first}{T}{' '.join(rest)}{tail} thanks"
    alone = egress(f"Customer: my number is {first}{T}{' '.join(rest)} thanks")

    assert _readable_digits(egress(text)) <= _readable_digits(alone)


# ---- what the order of the passes must not lose (ADR-0036, fix round 5) ---------------------

# A submitted address the written-address pattern does not read (no top-level label), holding a
# number: the number passes ran first and masked its digits, and the value was no longer there to
# find (`rahul_[phone]@localcorp`). It is masked by value before them.
UNREAD_SUBMITTED = [
    "rahul_9876543210@localcorp",
    "a9876543210@b",
    "9876543210@localcorp",
    "ABCDE1234F@corp",
    "nine.eight.seven.six.five.four.three@corp",
]


@pytest.mark.parametrize("profile", [STORED, EGRESS])
@pytest.mark.parametrize("address", UNREAD_SUBMITTED)
def test_a_submitted_address_the_pattern_does_not_read_is_masked_whole_with_its_number(
    profile: Profile, address: str
) -> None:
    masked = mask_text(
        f"write to {address} please",
        region=REGION,
        phones=("+91 98765 43210",),
        emails=(address,),
        profile=profile,
    )

    assert masked == f"write to {EMAIL_MASK} please"


@pytest.mark.parametrize("profile", [STORED, EGRESS])
@pytest.mark.parametrize(
    "text", ["write to xjane.doe@example.com please", "write to jane.doe@example.comxyz please"]
)
def test_a_submitted_address_the_pattern_reads_keeps_what_is_glued_to_it(
    profile: Profile, text: str
) -> None:
    """The pattern, not the value, takes the letters round it: they are part of the address
    the customer wrote."""
    masked = mask_text(
        text, region=REGION, phones=SUBMITTED_PHONES, emails=SUBMITTED_EMAILS, profile=profile
    )

    assert masked == f"write to {EMAIL_MASK} please"


@pytest.mark.parametrize("profile", [STORED, EGRESS])
def test_a_submitted_phone_is_still_masked_inside_an_address_the_pattern_does_not_read(
    profile: Profile,
) -> None:
    """The submitted phones come after the phone matcher, as they always did: the digits are
    a phone, and the rest of the address is left (it is no submitted email)."""
    masked = mask_text(
        "write to 9876543210@localcorp please",
        region=REGION,
        phones=("+91 98765 43210",),
        profile=profile,
    )

    assert masked == f"write to {PHONE_MASK}@localcorp please"


# A number written next to an address. The phone matcher refuses a number that follows a letter
# and reads a chain of digit groups as one candidate, and numbers are masked before addresses
# are: the stored profile gives the matcher another look at what is written next to an address
# mask (`test_masking.py`), and the egress profile reads these in its runs of digits (no letter
# next to them stops one), with the mask of a run: `[number]`.
NEXT_TO_AN_ADDRESS = [
    ("jane.doe@example.com9876543210", f"{EMAIL_MASK}{NUMBER_MASK}"),
    ("jane.doe@example.com+91 98765 43210", f"{EMAIL_MASK}{PHONE_MASK}"),
    ("call 98765 43210 9876543210@gmail.com", f"call {NUMBER_MASK} {EMAIL_MASK}"),
    (
        "call 98765 43210 9876543210@gmail.com 98765 43210",
        f"call {NUMBER_MASK} {EMAIL_MASK} {PHONE_MASK}",
    ),
    ("jane.doe@example.com9876543210abc", f"{EMAIL_MASK}{NUMBER_MASK}abc"),
    ("jane dot doe at gmail dot com9876543210", f"{EMAIL_MASK}{NUMBER_MASK}"),
]


@pytest.mark.parametrize(("text", "masked"), NEXT_TO_AN_ADDRESS)
def test_a_number_written_next_to_an_address_is_masked(text: str, masked: str) -> None:
    sent = mask_for_egress(text, region=REGION)

    assert sent == masked
    assert not any(char.isdigit() for char in sent)


# A PAN-like token with a code glued to it: the code is a mask by the time the token is read, so
# the token is a token (it has no digit or letter next to it): masked after the codes, as it was.
@pytest.mark.parametrize("profile", [STORED, EGRESS])
@pytest.mark.parametrize(
    ("text", "masked"),
    [
        ("ABCDE1234F482913 otp", f"{PAN_MASK}{CODE_MASK} otp"),
        ("pin 482913ABCDE1234F", f"pin {CODE_MASK}{PAN_MASK}"),
        ("ABCDE1234F482913 code and pin 482913", f"{PAN_MASK}{CODE_MASK} code and pin {CODE_MASK}"),
    ],
)
def test_a_pan_glued_to_a_code_is_masked_after_the_code(
    profile: Profile, text: str, masked: str
) -> None:
    assert mask_text(text, region=REGION, profile=profile) == masked


def test_a_pan_glued_to_a_four_digit_code_is_masked_by_the_egress_profile() -> None:
    assert egress("code 43210ABCDE1234F") == f"code {CODE_MASK}{PAN_MASK}"
    assert egress("pan ABCDE 1234F482913 otp") == f"pan {PAN_MASK}{CODE_MASK} otp"


@pytest.mark.parametrize("profile", [STORED, EGRESS])
@pytest.mark.parametrize("text", ["ABCDE1234F482913", "ABCDE1234F12", "otp ABCDE1234F482913"])
def test_a_pan_like_token_with_digits_after_it_and_no_code_is_left_as_it_always_was(
    profile: Profile, text: str
) -> None:
    """Not a PAN (a token of ten characters), and no keyword makes a code of what follows."""
    assert mask_text(text, region=REGION, profile=profile) == text


# ---- the research datasets ----------------------------------------------------------------

REPO = Path(__file__).resolve().parents[4]
DATASETS = (
    REPO / "datasets" / "synthetic" / "wts_benchmark.jsonl",
    REPO / "experiments" / "datasets" / "wts-calls" / "v0" / "items.jsonl",
    REPO / "experiments" / "datasets" / "wts-multichannel" / "v0" / "items.jsonl",
)


@pytest.mark.parametrize("profile", [STORED, EGRESS])
@pytest.mark.parametrize("path", DATASETS, ids=lambda path: path.parent.name)
def test_neither_profile_masks_a_word_of_the_invented_datasets(
    path: Path, profile: Profile
) -> None:
    """The datasets hold invented people and no identifier, so a mask in them is a false
    positive (the review's measure: 0 per 1,000 words, in 482 texts). It would also move
    what an LLM is scored on without a person having changed a label."""
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    assert len(rows) >= 62
    changed = []
    for row in rows:
        scoped = pipeline.prepare(row["text"]).scoped
        if mask_text(scoped, region=REGION, profile=profile) != scoped:
            changed.append(row.get("key") or row.get("id"))

    assert changed == []


# ---- through the prompt -------------------------------------------------------------------


def test_the_prompt_sends_the_egress_profiles_text_and_not_the_stored_ones() -> None:
    raw = (
        "Agent: How can we reach you?\n"
        "Customer: write to jane dot doe at the rate gmail dot com or call "
        "nine eight seven six five four three two one zero. Our FD rates are 7.5, 7.75, 8.0, 8.25."
    )
    scoped = pipeline.prepare(raw).scoped

    outgoing = prompt.outgoing_text(scoped, region=REGION)

    assert outgoing.text == mask_for_egress(scoped, region=REGION)
    assert outgoing.text != mask_text(scoped, region=REGION, profile=STORED)
    assert outgoing.text == (
        f"Customer: write to {EMAIL_MASK} or call {CODE_MASK}. Our FD rates are {NUMBER_MASK}."
    )


# ---- what neither detects -----------------------------------------------------------------

# Accepted, and said in the consent statement and the ADR: the profile reads common written
# and spoken forms, not every way a person could dictate an identifier. (text, what of it
# a provider is still sent).
RESIDUALS = [
    ("j a n e d o e at gmail dot com", "j a n e d o"),  # spelled out letter by letter
    ("jane period doe at gmail period com", "jane period doe"),  # "period" or "point" for a dot
    ("janeatgmaildotcom", "janeatgmaildotcom"),  # no spaces at all
    ("jane nine eight at gmail dot com", "jane nine"),  # a name followed by spoken digits
    ("98765 and 40021", "98765"),  # two groups of digits joined by a word
    ("98765O4OO21", "98765O4OO21"),  # the letter O for a zero inside a number
    ("nine hundred eighty seven thousand six hundred fifty", "nine hundred"),  # tens, hundreds
    ("cvv 123 expiry 08/27", "cvv 123"),
    ("ifsc HDFC0001234", "HDFC0001234"),
    ("passport K1234567", "K1234567"),
    ("account 12345678", "12345678"),  # an account number of 8 digits
]


@pytest.mark.parametrize(("text", "still_sent"), RESIDUALS)
def test_what_the_profile_does_not_detect_is_documented_and_left(
    text: str, still_sent: str
) -> None:
    assert still_sent in egress(text)


@pytest.mark.parametrize(
    "text",
    ["Jane Doe lives at 12 Park Street, Pune", "my name is Priya Sharma", "Dr Rao of Axis Bank"],
)
def test_names_and_addresses_are_not_detected(text: str) -> None:
    assert egress(text) == text


# ---- time ---------------------------------------------------------------------------------


def _turns(*said: str) -> str:
    """Customer turns, a line each, as the scoped text writes them."""
    return "".join(f"Customer: {line}\n" for line in said)


# Short enough to run fast, long enough that exponential backtracking cannot hide: the
# spoken-address pattern took over twenty seconds on the first of these at 1,000 characters.
SHORT_ADVERSARIAL = [
    "9-" * 1_000,
    "a-" * 1_000,
    "a_" * 1_000,
    "a+" * 1_000,
    "a - " * 500,
    "a _ " * 500,
    "a dash " * 300,
    "a underscore " * 150,
    "jane-doe_x dot y at z dash q . " * 70,
    "डॉट" * 700,
    "डॉट " * 500,
    "एट" * 1_000,
    "जेनडॉटडोएट" * 200,
    "a dot " * 400,
    "a at b " * 300,
    "9876543210 " * 200,
    "Customer: um\n" * 150,
    "Customer: nine\n" * 120,
    _turns("nine", "um", "uh", "hmm", "ok") * 40,
    "Customer: jane dot\nCustomer: um\n" * 60,
    "Customer: x at\n" * 150,
    "Customer: 1\nCustomer: um\n" * 80,
    # a number's mask is a word of an address (fix round 4), and an answer is a filler
    "[phone]" * 800,
    "a[phone]" * 400,
    "[phone] dot [phone] at " * 100,
    "Customer: yes sure ya\n" * 150,
    "Customer: nine\nCustomer: yes sure\n" * 80,
    "y" + "a" * 3_000,
    "a@b.co9876543210 " * 100,
    "1 a@b.co 1 " * 150,
    "ABCDE1234F482913 otp " * 60,
]

# 200,000 characters of what each pattern could be made to chew on.
LONG_ADVERSARIAL = {
    "digit-dash": "9-" * 100_000,
    "word-dash": "a-" * 100_000,
    "word-underscore": "a_" * 100_000,
    "spaced dashes": "a - " * 50_000,
    "spoken dash": "a dash " * 28_572,
    "spoken underscore": "a underscore " * 15_385,
    "mixed spoken": "jane-doe_x dot y at z dash q . " * 6_452,
    "dots": "a." * 100_000,
    "at signs": "a@" * 100_000,
    "long local part": ("a" * 63 + "@") * 3_125,
    "long labels": "a@" + ("b" * 62 + ".") * 3_125,
    "spoken dots": "a dot " * 33_334,
    "spoken ats": "a at " * 40_000,
    "bracketed": "a[at]b[dot]" * 18_182,
    "devanagari dot": "डॉट" * 66_667,
    "devanagari at": "एट" * 100_000,
    "number words": "one " * 50_000,
    "words and digits": "one 1 " * 33_334,
    "hindi words": "ek do teen char " * 12_500,
    "words near the bound": "one two three four five six. " * 6_900,
    "digits, three separators": "1 , . 2 , . " * 16_667,
    "invisible separators": "9\u200b" * 100_000,
    "keyword noise": "code 12 code 34 " * 12_500,
    "six-digit soup": "123456 " * 28_572,
    "otp": "otp " * 50_000,
    "pan-ish": "ABCDE1234 " * 20_000,
    "phone stream": "9876543210 " * 18_182,
    "turns of digits": "Customer: 12345\n" * 12_500,
    # a chain over turns, and what comes near one (every break is read as one character)
    "turns of fillers": "Customer: um\n" * 15_000,
    "turns of number words": "Customer: nine\n" * 14_000,
    "words, then four fillers": _turns("nine", "um", "uh", "hmm", "ok") * 4_000,
    "words and fillers": "Customer: nine\nCustomer: um\n" * 7_000,
    "digits and fillers": "Customer: 1\nCustomer: um\n" * 8_000,
    "address parts": "Customer: jane dot\n" * 10_500,
    "address parts and fillers": "Customer: jane dot\nCustomer: um\n" * 6_000,
    "an at per turn": "Customer: x at\n" * 13_000,
    "dots and ats": "Customer: a dot\nCustomer: b at\n" * 6_500,
    "devanagari parts": "Customer: जेन एट\nCustomer: जीमेल डाट\n" * 6_000,
    "mixed turns": _turns("nine eight", "um", "jane dot", "12345", "at ") * 3_500,
    # a number's mask is a word of an address, and an answer is a filler (fix round 4)
    "masks": "[phone]" * 28_000,
    "masks in a local part": "a[phone]" * 25_000,
    "masks and ats": "[phone] at " * 18_000,
    "answers": "Customer: yes sure ya\n" * 9_000,
    "answers and number words": "Customer: nine\nCustomer: yes sure\n" * 6_000,
    "a long answer": "y" + "a" * 199_000,
    # a number next to an address, a PAN next to a code, a submitted address (fix round 5)
    "addresses glued to numbers": "a@b.co9876543210 " * 11_000,
    "digits around addresses": "1 a@b.co 1 " * 18_000,
    "addresses and digit groups": "a@b.co 1 - " * 18_000,
    "spoken addresses and digits": "a at b dot co 1 2 3 4 5 " * 8_000,
    "a PAN glued to a code": "ABCDE1234F482913 otp " * 9_000,
    "a submitted address": "rahul_9876543210@localcorp " * 7_000,
}
TIME_BOUND = 15.0  # seconds: generous; the slowest here is the phone matcher's, 2.6 s


@pytest.mark.parametrize("profile", [STORED, EGRESS])
@pytest.mark.parametrize("token", SHORT_ADVERSARIAL, ids=lambda t: f"{t[:12]!r}x{len(t)}")
def test_no_pattern_backtracks_on_a_short_adversarial_run(profile: Profile, token: str) -> None:
    started = time.perf_counter()

    mask_text(token, region=REGION, phones=SUBMITTED_PHONES, emails=("a@b.io",), profile=profile)

    assert time.perf_counter() - started < 2.0


@pytest.mark.parametrize("profile", [STORED, EGRESS])
@pytest.mark.parametrize("name", LONG_ADVERSARIAL)
def test_each_profile_masks_200k_adversarial_characters_in_linear_time(
    profile: Profile, name: str
) -> None:
    """Each pattern is bounded: the analyst's transcript is capped at 200,000 characters
    and a worker thread that backtracks on one holds the GIL until it finishes."""
    token = "Customer: " + LONG_ADVERSARIAL[name]
    started = time.perf_counter()

    mask_text(token, region=REGION, phones=SUBMITTED_PHONES, emails=("a@b.io",), profile=profile)

    assert time.perf_counter() - started < TIME_BOUND


def _cpu(profile: Profile, text: str) -> float:
    """The best of three runs' CPU time, which a busy machine disturbs least."""
    best = float("inf")
    for _ in range(3):
        started = time.process_time()
        mask_text(text, region=REGION, profile=profile)
        best = min(best, time.process_time() - started)
    return best


@pytest.mark.parametrize("profile", [STORED, EGRESS])
@pytest.mark.parametrize(
    "unit",
    [
        "Customer: nine\nCustomer: um\n",
        "Customer: nine\nCustomer: um\nCustomer: uh\nCustomer: hmm\nCustomer: ok\n",
        "Customer: 1\nCustomer: um\n",
        "Customer: jane dot\nCustomer: um\n",
        "Customer: x at\n",
        "Customer: nine eight\nCustomer: um\nCustomer: jane dot\nCustomer: 12345\nCustomer: at \n",
        "Customer: nine\nCustomer: yes, sure\n",
        "Customer: jane dot\nCustomer: yes\nCustomer: right ya\n",
        "a@b.co9876543210 ",
    ],
    ids=lambda unit: repr(unit[:24]),
)
def test_a_chain_over_turns_costs_what_its_length_costs(profile: Profile, unit: str) -> None:
    """Four times the text, four times the work: quadratic work would take sixteen times as
    long. The floor keeps a fast machine's noise out of the ratio."""
    small, large = unit * (50_000 // len(unit)), unit * (200_000 // len(unit))

    assert _cpu(profile, large) / max(_cpu(profile, small), 0.01) < 9.0


# ---- properties ---------------------------------------------------------------------------


def test_the_masks_hold_no_digit_number_word_at_sign_or_keyword() -> None:
    for mask in (EMAIL_MASK, PHONE_MASK, NUMBER_MASK, PAN_MASK, CODE_MASK):
        assert not any(c.isdigit() or c == "@" for c in mask)
        assert egress(mask) == mask
        assert egress(f"otp {mask}") == f"otp {mask}"
    assert egress(" ".join([EMAIL_MASK, PHONE_MASK, NUMBER_MASK, PAN_MASK, CODE_MASK] * 3)) == (
        " ".join([EMAIL_MASK, PHONE_MASK, NUMBER_MASK, PAN_MASK, CODE_MASK] * 3)
    )


def test_masking_twice_changes_nothing_for_every_text_above() -> None:
    """Each text of this file, once masked, is stable. (Text that glues a number to a word,
    or follows one keyword with two codes, may mask a little more the second time, never
    less: a mask holds nothing a second pass could read back.)"""
    tables = [
        *(f"write to {a} please" for a in [*READ_BY_BOTH, *READ_BY_EGRESS_ONLY]),
        *(text for text, _ in NUMBERS),
        *(text for text, _ in BY_DESIGN),
        *(text for text, _ in RESIDUALS),
    ]
    for text in tables:
        once = egress(text)
        assert egress(once) == once, text


@settings(max_examples=200, deadline=None)
@given(text=st.text(max_size=200))
def test_the_egress_profile_is_idempotent_on_any_text(text: str) -> None:
    once = mask_for_egress(text + " nine eight seven six five four three ABCDE1234F", region=REGION)

    assert mask_for_egress(once, region=REGION) == once

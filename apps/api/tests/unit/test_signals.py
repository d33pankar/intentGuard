import pytest
from hypothesis import given
from hypothesis import strategies as st

from intentguard.domain.signals import (
    DISENGAGE_CUES,
    EVIDENCE_SCHEMA_VERSION,
    INTEREST_CUES,
    Evidence,
    bare_response_detected,
    build_evidence,
    cue_words,
    opt_out_detected,
)
from intentguard.domain.speakers import TURN_RE
from intentguard.domain.text import collapse_whitespace, normalize_text

LONG = (
    "Agent: Good morning, may I speak with David Chen? "
    "Customer: This is David speaking. Who is calling, please? "
    "Agent: I am Jessica with American Express Corporate Outreach. "
    "Customer: Yeah, go ahead and please send me the brochure over to my email. "
    "I will review it with our accountant next week, no promises yet."
)
FLAT = " ".join(LONG.split())
VERDICT = "Zero-shot P(interested)=0.97 vs P(disengaged)=0.03"


def test_opt_out_patterns_including_typographic_apostrophes() -> None:
    assert opt_out_detected("Please put me on your do not call list.")
    assert opt_out_detected("Don’t call me again.")  # curly apostrophe
    assert opt_out_detected("Customer: DNC")
    assert not opt_out_detected("I don't call people at night.")


def test_cue_quotes_its_sentence_and_the_turn_speaker() -> None:
    cues = cue_words(LONG)
    assert "send me" in cues
    ev = build_evidence(VERDICT, LONG, cues)
    assert ev.verdict == VERDICT and ev.schema_version == EVIDENCE_SCHEMA_VERSION
    first = ev.cues[0]
    assert first.cue == "send me" and first.speaker == "Customer"
    assert first.quote == "Yeah, go ahead and please send me the brochure over to my email."
    assert "…" not in first.quote
    assert "Good morning, may I speak" not in ev.text()


REGRESSION = (
    "Customer: I'm a bit busy right now.\n"
    "Customer: I already have two cards, I don't really need another one. Maybe some other time."
)


def test_each_cue_quotes_its_own_sentence_without_the_label() -> None:
    ev = build_evidence(VERDICT, REGRESSION, cue_words(REGRESSION))
    assert [(h.cue, h.speaker, h.quote) for h in ev.cues] == [
        ("busy", "Customer", "I'm a bit busy right now."),
        ("already have", "Customer", "I already have two cards, I don't really need another one."),
    ]
    assert not any(TURN_RE.search(h.quote) for h in ev.cues)


def test_speaker_holds_for_a_cue_deep_in_a_long_turn() -> None:
    story = "We went through the statement line by line and checked every charge. " * 4
    text = f"Agent: Any questions about the offer? Customer: {story}Honestly, I'm busy this week."
    flat = " ".join(text.split())
    assert flat.find("busy") - flat.find("Customer:") > 200
    hit = build_evidence(VERDICT, text, ("busy",)).cues[0]
    assert hit.speaker == "Customer"
    assert hit.quote == "Honestly, I'm busy this week."


def test_overlong_sentence_falls_back_to_a_word_window() -> None:
    items = " ".join(f"item{i}" for i in range(40))
    sentence = f"Look, {items} and honestly I am far too busy for {items} this month."
    assert len(sentence) > 200
    hit = build_evidence(VERDICT, f"Customer: Fine. {sentence} Bye now.", ("busy",)).cues[0]
    assert hit.speaker == "Customer"
    assert hit.quote.startswith("…") and hit.quote.endswith("…") and "busy" in hit.quote
    inner = hit.quote.strip("…")
    assert len(inner) < 200
    pos = sentence.find(inner)
    assert pos > 0 and sentence[pos - 1] == " "  # whole words on both sides
    assert sentence[pos + len(inner)] == " "
    # A cue near the start of a long sentence is cut on one side only, and the
    # window never reaches back into the previous sentence or the label.
    head = build_evidence(VERDICT, f"Customer: Fine. Busy, {items}.", ("busy",)).cues[0]
    assert head.quote.startswith("Busy, item0 ") and head.quote.endswith("…")


def test_unlabelled_text_quotes_its_sentence_unattributed() -> None:
    text = "Thanks for calling back. Right now I'm quite busy! Try me next month."
    hit = build_evidence(VERDICT, text, ("busy",)).cues[0]
    assert hit.speaker == "" and hit.quote == "Right now I'm quite busy!"
    # Text before the first label belongs to nobody.
    text = "Busy line, sorry. Agent: Hello? Customer: Who is this?"
    hit = build_evidence(VERDICT, text, ("busy",)).cues[0]
    assert hit.speaker == "" and hit.quote == "Busy line, sorry."


ONE_SENTENCE = (
    # A period with no space after it: decimals, prices and domains.
    ("With 1.5% cashback on hdfcbank.com orders it sounds good.", "sounds good"),
    ("Apply on www.HDFCBank.com at 5.99 a month and I'm interested.", "interested"),
    # A period followed by a digit or a lower-case word.
    ("Not unless you waive the Rs. 999 renewal fee too, then I'm interested.", "interested"),
    ("Call me after 6 p.m. and I can look it over then.", "look it over"),
    ("Something cheaper, e.g. a basic card, would be worth a look.", "worth a look"),
    # A title or an initial before a capital.
    ("I don't think Mr. Sharma would be interested.", "interested"),
    ("My husband R. K. Sharma might be interested.", "interested"),
    ("A basic card, e.g. Amex Everyday, would be worth a look.", "worth a look"),
    ("After 6 p.m. Tuesday I'm busy.", "busy"),
    # A pause that the sentence goes on after.
    ("I was interested... but not anymore, my bank gave me one.", "interested"),
    ("I'm not... interested.", "interested"),
)


@pytest.mark.parametrize(("sentence", "cue"), ONE_SENTENCE)
def test_quote_keeps_abbreviations_numbers_and_pauses_in_one_sentence(
    sentence: str, cue: str
) -> None:
    # Cutting at "Rs." or "not..." would drop the condition or negation before the cue.
    text = f"Agent: Any thoughts on the card? Customer: Fine. {sentence} Bye now."
    hit = build_evidence(VERDICT, text, (cue,)).cues[0]
    assert (hit.speaker, hit.quote) == ("Customer", sentence)


@pytest.mark.parametrize(
    ("text", "cue", "quote"),
    [
        ("Customer: No. I'm busy this week.", "busy", "I'm busy this week."),
        ("Customer: Not sure... Maybe I'm interested.", "interested", "Maybe I'm interested."),
        (
            'Customer: (I said "not now.") Call me back in May.',
            "call me back",
            "Call me back in May.",
        ),
    ],
)
def test_a_capital_after_a_stop_still_starts_a_new_sentence(
    text: str, cue: str, quote: str
) -> None:
    assert build_evidence(VERDICT, text, (cue,)).cues[0].quote == quote


def test_every_turn_label_maps_to_its_role() -> None:
    text = "Rep: Let me schedule a call for you. Caller: I already have a card, thanks."
    ev = build_evidence(VERDICT, text, cue_words(text))
    assert [(h.cue, h.speaker, h.quote) for h in ev.cues] == [
        ("schedule", "Agent", "Let me schedule a call for you."),
        ("already have", "Customer", "I already have a card, thanks."),
    ]


def test_interest_cue_is_quoted_where_it_is_not_negated() -> None:
    text = "Customer: Not interested in the gold card. The platinum one, I'm interested."
    cues = cue_words(text)
    assert cues == ("interested", "not interested")
    quotes = {h.cue: h.quote for h in build_evidence(VERDICT, text, cues).cues}
    assert quotes == {
        "interested": "The platinum one, I'm interested.",
        "not interested": "Not interested in the gold card.",
    }


def test_dotted_capital_i_does_not_shift_quotes() -> None:
    # "İ" lower-cases to two characters; offsets must still point into the text.
    text = "Customer: İpek, İlker, İrem, İsmail and İdil are all busy. Call later."
    hit = build_evidence(VERDICT, text, cue_words(text)).cues[0]
    assert hit.cue == "busy"
    assert hit.quote == "İpek, İlker, İrem, İsmail and İdil are all busy."


def test_windows_never_cut_mid_word() -> None:
    ev = build_evidence(VERDICT, LONG, ("accountant",))
    inner = ev.cues[0].quote.strip("…")
    pos = FLAT.find(inner)
    assert pos != -1
    assert pos == 0 or FLAT[pos - 1] == " "
    end = pos + len(inner)
    assert end == len(FLAT) or FLAT[end] == " "


def test_no_cues_falls_back_to_head_and_tail() -> None:
    text = (
        "Agent: Good morning, may I speak with David Chen? "
        "Customer: This is David speaking. Who is calling, please? "
        "Agent: I am Jessica with American Express Corporate Outreach, "
        "following up on your inquiry form. "
        * 2
        + "Customer: I will review it with our accountant next week. Goodbye and take care."
    )
    assert cue_words(text) == ()
    ev = build_evidence(VERDICT, text, ())
    assert ev.cues == []
    assert "Good morning" in ev.excerpt and "take care" in ev.excerpt
    assert "Good morning" in ev.text() and "take care" in ev.text()


def test_cues_match_whole_words_and_negations_win() -> None:
    assert "yes" not in cue_words("I spoke to them yesterday")
    assert "deal" not in cue_words("that would be ideal")
    cues = cue_words("Customer: No, not interested at all.")
    assert "not interested" in cues and "interested" not in cues
    cues = cue_words("I'm interested, and not interested in the other one")
    assert "interested" in cues and "not interested" in cues
    assert {"email me", "look it over", "no promises"} <= set(
        cue_words("email me the guide, I will look it over, no promises")
    )


def test_short_text_has_no_ellipsis() -> None:
    ev = build_evidence(VERDICT, "Yes, sign me up!", ("sign me up",))
    assert "…" not in ev.cues[0].quote


def test_prompt_included_in_text_and_json_roundtrip() -> None:
    ev = build_evidence(VERDICT, LONG, (), prompt=("hyp-a", "hyp-b"), guard=None)
    assert "hyp-a" in ev.text() and "hyp-b" in ev.text()
    assert Evidence.model_validate(ev.model_dump()) == ev


def test_bare_response_detection() -> None:
    assert bare_response_detected("Yes.")
    assert bare_response_detected("Nope")
    assert bare_response_detected("Yes, go ahead")
    assert bare_response_detected("Customer: Yes. Customer: Ok. Customer: Sure. Customer: Fine.")
    assert not bare_response_detected("Yes I'm interested")
    assert not bare_response_detected("Yes, I want to proceed. Send the form.")
    assert not bare_response_detected("No thanks, I am not interested. Bye.")


def test_weak_affirmations_never_get_cards() -> None:
    text = "Agent: Is this a good time? Customer: Yes, it is. How can I help?"
    ev = build_evidence(VERDICT, text, cue_words(text))
    assert len(ev.cues) == 1
    assert ev.cues[0].cue == "yes" and ev.cues[0].strong is False
    assert ev.weak_cues == ["yes"]
    assert "Weak mentions" in ev.text() and "Excerpt:" in ev.text()


def test_substantive_cues_keep_cards() -> None:
    ev = build_evidence(VERDICT, LONG, cue_words(LONG))
    by_cue = {h.cue: h for h in ev.cues}
    assert by_cue["send me"].strong is True
    assert "Weak mentions" not in ev.text()


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (
            "Yes, go ahead and send me the form.",
            "Actually wait, I already have this card, no need.",
        ),
        (
            "Sounds good, yes, send me the details.",
            "Actually, do not call me again, remove me from your list.",
        ),
    ],
)
def test_cues_in_one_sentence_share_one_quote_slot(first: str, second: str) -> None:
    # Three interest cues in one sentence (one of them weak) are one card, so
    # the disengage sentence after them still gets its own.
    text = f"Customer: {first} {second}"
    ev = build_evidence(VERDICT, text, cue_words(text))
    assert [h.quote for h in ev.cues] == [first] * 3 + [second] * 2
    assert {h.quote for h in ev.cues if h.strong} == {first, second}


def test_interest_quotes_never_crowd_out_a_disengage_quote() -> None:
    text = (
        "Customer: Sounds good. Send me the form. Schedule a call for Monday. "
        "Actually, I already have this card."
    )
    ev = build_evidence(VERDICT, text, cue_words(text))
    assert [(h.cue, h.quote) for h in ev.cues] == [
        ("sounds good", "Sounds good."),
        ("schedule", "Schedule a call for Monday."),
        ("already have", "Actually, I already have this card."),
    ]


def test_quote_budget_caps_distinct_quotes_not_cues() -> None:
    text = "Customer: Sounds good, send me the form. Schedule a call. Tell me more."
    ev = build_evidence(VERDICT, text, cue_words(text), max_quotes=2)
    assert [h.cue for h in ev.cues] == ["sounds good", "schedule", "send me"]
    assert len({h.quote for h in ev.cues}) == 2


LABELS = (
    "Agent",
    "Customer",
    "Rep",
    "Sales rep",
    "Representative",
    "Caller",
    "Client",
    "Prospect",
    "CUSTOMER",
    "agent",
)
# Tokens with punctuation inside, which no quote may cut through.
PUNCTUATED = ("5.99", "1.5%", "Rs.999", "hdfcbank.com", "www.HDFCBank.com", "Rs.", "Mr.", "e.g.")
WORDS = (
    st.text(st.characters(categories=["L"]), min_size=1, max_size=10)
    | st.sampled_from((*INTEREST_CUES, *DISENGAGE_CUES))
    | st.sampled_from(PUNCTUATED)
)


@st.composite
def sentences(draw: st.DrawFn) -> str:
    words = draw(st.lists(WORDS, min_size=1, max_size=30))
    return " ".join(words) + draw(st.sampled_from((".", "!", "?", "...", "…", "")))


@st.composite
def conversations(draw: st.DrawFn) -> str:
    preamble = draw(st.lists(sentences(), max_size=1))
    turns = draw(
        st.lists(
            st.tuples(st.sampled_from(LABELS), st.lists(sentences(), min_size=1, max_size=3)),
            min_size=1,
            max_size=5,
        )
    )
    said = [f"{label}: {' '.join(lines)}" for label, lines in turns]
    return draw(st.sampled_from((" ", "\n"))).join([*preamble, *said])


@given(conversations())
def test_quotes_are_label_free_excerpts_of_the_text(text: str) -> None:
    flat = collapse_whitespace(normalize_text(text))
    cues = cue_words(text)
    ev = build_evidence(VERDICT, text, cues, max_quotes=len(cues) + 1)
    assert [h.cue for h in ev.cues] == list(cues)  # every reported cue gets a quote
    for hit in ev.cues:
        inner = hit.quote.removeprefix("…").removesuffix("…")
        assert f" {inner} " in f" {flat} "  # whole words: "5.99" or "x.com" is never cut
        assert TURN_RE.search(hit.quote) is None
        assert hit.cue in hit.quote.lower()
        assert hit.speaker in {"Agent", "Customer", ""}


@given(conversations())
def test_quote_budget_hides_neither_side(text: str) -> None:
    cues = cue_words(text)
    every = build_evidence(VERDICT, text, cues, max_quotes=len(cues) + 1).cues
    shown = build_evidence(VERDICT, text, cues).cues
    cards = {(h.speaker, h.quote) for h in shown if h.strong}
    assert len(cards) <= 3
    # Weak cues, and every cue that shares a shown quote, are listed too.
    assert shown == [h for h in every if not h.strong or (h.speaker, h.quote) in cards]
    # Interest cues never crowd out every disengage cue, nor the other way round.
    sides = {h.cue in DISENGAGE_CUES for h in every if h.strong}
    assert {h.cue in DISENGAGE_CUES for h in shown if h.strong} == sides

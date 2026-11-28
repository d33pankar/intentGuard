from intentguard.domain.speakers import Scope, Speaker, customer_text, scoped_text, split_turns

INLINE = (
    "Agent: Good morning, may I speak with David? "
    "Customer: This is David speaking. Who is calling? "
    "Agent: I am Jessica with Amex. Do you have a minute? "
    "Customer: Yeah, go ahead and give me the rundown."
)
LINES = (
    "Agent: Hello!\n"
    "How are you today?\n"
    "Customer: I am well.\n"
    "Name: Riya here, thanks for calling.\n"
    "Agent: Excellent, perfect, amazing deal for you!"
)


def test_inline_turns_split_and_customer_extracted() -> None:
    turns = split_turns(INLINE)
    assert [t.speaker for t in turns] == [Speaker.AGENT, Speaker.CUSTOMER] * 2
    cust = customer_text(INLINE)
    assert "Who is calling" in cust and "give me the rundown" in cust
    assert "Good morning" not in cust


def test_line_turns_with_continuations_and_unknown_labels() -> None:
    turns = split_turns(LINES)
    assert [t.speaker for t in turns] == [Speaker.AGENT, Speaker.CUSTOMER, Speaker.AGENT]
    assert "How are you today" in turns[0].text
    assert "Name: Riya here" in customer_text(LINES)


def test_no_labels_means_whole_scope() -> None:
    assert split_turns("Just a plain block of dialogue.") == []
    assert customer_text("Just a plain block of dialogue.") == ""
    assert scoped_text("Just a plain\n block.") == (Scope.WHOLE, "Just a plain block.")


def test_labels_case_insensitive_and_scope_customer() -> None:
    text = "AGENT: hi\ncustomer: no thanks, goodbye"
    assert customer_text(text) == "Customer: no thanks, goodbye"
    assert scoped_text(text) == (Scope.CUSTOMER, "Customer: no thanks, goodbye")


def test_agent_only_transcript_is_scored_whole() -> None:
    text = "Agent: Hello? Agent: Anyone there?"
    assert scoped_text(text)[0] == Scope.WHOLE


def test_a_label_is_made_inert_wherever_it_occurs() -> None:
    """Also inside a word: masking the number before "43210agent:" would give it the word
    boundary `TURN_RE` needs."""
    from intentguard.domain.speakers import TURN_RE, without_turn_labels

    for text in ("43210agent: stop", "[phone]customer: yes", "reagent: x", "Sales rep: hi"):
        inert = without_turn_labels(text)
        assert ":" not in inert and len(inert) == len(text), text
        assert not TURN_RE.search(inert.replace("43210", "[phone]"))

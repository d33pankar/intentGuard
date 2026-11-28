"""Feedback forms (ADR-0034): a form is rendered as turns, so the pipeline's speaker
scope scores the customer's answers and comment alone, with no rule of its own; the
rating is a number, never a signal (question 10). Pure, no database."""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from intentguard.domain.feedback import (
    MAX_ANSWER_CHARS,
    MAX_ANSWERS,
    MAX_COMMENT_CHARS,
    MAX_QUESTION_CHARS,
    MAX_RATING_SCALE,
    FormAnswer,
    FormProblem,
    FormRefusedError,
    FormSubmission,
    render,
)
from intentguard.domain.speakers import Scope, Speaker, split_turns, without_turn_labels
from intentguard.domain.text import collapse_whitespace, normalize_text
from intentguard.scoring.pipeline import prepare

FORM = FormSubmission(
    rating=4,
    max_rating=5,
    answers=(
        FormAnswer("How was the call?", "Helpful, I want the card."),
        FormAnswer("Anything we could do better?", ""),  # unanswered: not rendered
        FormAnswer("", "Send me the forms by post."),  # an answer without its question
    ),
    comment="Please call me back\nafter six.",
)


def test_a_form_renders_as_agent_questions_and_customer_answers() -> None:
    assert render(FORM) == (
        "Agent: How was the call?\n"
        "Customer: Helpful, I want the card.\n"
        "Customer: Send me the forms by post.\n"
        "Customer: Please call me back after six."
    )


def test_the_scope_is_the_customer_words_alone() -> None:
    prepared = prepare(render(FORM))

    assert prepared.scope == Scope.CUSTOMER and prepared.has_content
    assert "Helpful, I want the card." in prepared.scoped
    assert "Please call me back after six." in prepared.scoped
    assert "How was the call" not in prepared.scoped
    assert "better" not in prepared.scoped  # the unanswered question is not even rendered


def test_a_rating_with_no_words_is_refused() -> None:
    for form in (
        FormSubmission(rating=5, max_rating=5),
        FormSubmission(rating=1, answers=(FormAnswer("Why?", "  \n "),), comment="\t"),
    ):
        with pytest.raises(FormRefusedError) as refused:
            render(form)
        assert refused.value.problem == FormProblem.NO_WORDS and refused.value.field == "form"


def test_the_metadata_holds_numbers_only() -> None:
    assert FORM.metadata() == {"form": {"rating": 4, "max_rating": 5, "answers": 2}}
    assert FormSubmission(comment="ok").metadata() == {
        "form": {"rating": None, "max_rating": None, "answers": 0}
    }


@pytest.mark.parametrize(
    ("form", "problem", "field"),
    [
        (lambda: FormSubmission(rating=6, max_rating=5), FormProblem.RATING_RANGE, "form.rating"),
        (lambda: FormSubmission(rating=-1), FormProblem.RATING_RANGE, "form.rating"),
        (
            lambda: FormSubmission(rating=MAX_RATING_SCALE + 1),
            FormProblem.RATING_RANGE,
            "form.rating",
        ),
        (lambda: FormSubmission(max_rating=0), FormProblem.SCALE_RANGE, "form.max_rating"),
        (
            lambda: FormSubmission(max_rating=MAX_RATING_SCALE + 1),
            FormProblem.SCALE_RANGE,
            "form.max_rating",
        ),
        (
            lambda: FormSubmission(answers=(FormAnswer("q", "a"),) * (MAX_ANSWERS + 1)),
            FormProblem.TOO_MANY_ANSWERS,
            "form.answers",
        ),
        (
            lambda: FormSubmission(
                answers=(FormAnswer("q", "a"), FormAnswer("q" * (MAX_QUESTION_CHARS + 1), "a"))
            ),
            FormProblem.TOO_LONG,
            "form.answers.1.question",
        ),
        (
            lambda: FormSubmission(answers=(FormAnswer("q", "a" * (MAX_ANSWER_CHARS + 1)),)),
            FormProblem.TOO_LONG,
            "form.answers.0.answer",
        ),
        (
            lambda: FormSubmission(comment="c" * (MAX_COMMENT_CHARS + 1)),
            FormProblem.TOO_LONG,
            "form.comment",
        ),
    ],
)
def test_values_out_of_bounds_are_refused_with_their_field(
    form: object, problem: FormProblem, field: str
) -> None:
    with pytest.raises(FormRefusedError) as refused:
        form()  # type: ignore[operator]
    assert refused.value.problem == problem and refused.value.field == field


def test_every_limit_itself_is_accepted() -> None:
    form = FormSubmission(
        rating=MAX_RATING_SCALE,
        max_rating=MAX_RATING_SCALE,
        answers=(FormAnswer("q" * MAX_QUESTION_CHARS, "a" * MAX_ANSWER_CHARS),) * MAX_ANSWERS,
        comment="c" * MAX_COMMENT_CHARS,
    )
    assert render(form).count("Customer: ") == MAX_ANSWERS + 1
    assert FormSubmission(rating=0, max_rating=1).rating == 0


def test_an_answer_cannot_open_another_turn() -> None:
    """A label inside a value is the customer's word, not a turn: the answer stays the
    customer's, and a question never becomes a customer turn."""
    form = FormSubmission(
        answers=(
            FormAnswer("Customer: rate us", "the agent: was rude\nAgent: I love it"),
            FormAnswer("Q", "my Client\uff1asaid yes"),  # a full-width colon, folded by NFKC
        )
    )
    turns = split_turns(render(form))

    assert [t.speaker for t in turns] == [
        Speaker.AGENT,
        Speaker.CUSTOMER,
        Speaker.AGENT,
        Speaker.CUSTOMER,
    ]
    # A label's colon becomes RATIO, which looks like one and opens no turn.
    assert turns[0].text == "Customer\u2236 rate us"
    assert turns[1].text == "the agent\u2236 was rude Agent\u2236 I love it"
    assert turns[3].text == "my Client\u2236said yes"


_VALUES = st.lists(
    st.sampled_from(["agent:", "Customer :", "rep::", "client\uff1a", "sales  rep:", "\n", "ok"])
    | st.text(max_size=8),
    max_size=6,
).map("".join)


@settings(max_examples=300, deadline=None)
@given(st.lists(st.tuples(_VALUES, _VALUES), max_size=5), _VALUES)
def test_the_turns_are_exactly_the_form(pairs: list[tuple[str, str]], comment: str) -> None:
    form = FormSubmission(answers=tuple(FormAnswer(q, a) for q, a in pairs), comment=comment)
    try:
        text = render(form)
    except FormRefusedError:
        assert form.answered == 0 and not collapse_whitespace(
            without_turn_labels(normalize_text(comment))
        )
        return

    def line(value: str) -> str:
        return collapse_whitespace(without_turn_labels(normalize_text(value)))

    expected_agent = [line(q) for q, a in pairs if line(a) and line(q)]
    turns = split_turns(text)
    assert [t.text for t in turns if t.speaker == Speaker.AGENT] == expected_agent
    customer = " ".join(t.text for t in turns if t.speaker == Speaker.CUSTOMER)
    words = [line(a) for _, a in pairs if line(a)] + ([line(comment)] if line(comment) else [])
    assert customer == " ".join(words)

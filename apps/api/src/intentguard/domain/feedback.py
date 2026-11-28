"""Feedback-form submissions as communications (ADR-0034).

A form holds an optional rating on an optional scale, up to `MAX_ANSWERS` question and
answer pairs, and a comment. `render(form)` writes it as speaker turns: each question an
`Agent:` line, each answer and the comment a `Customer:` line. The pipeline's speaker
scope then scores the customer's words alone, with no rule of its own (question 10 of
11: the rating is not a signal; it is kept as a number, and a form with a rating and no
words is refused).

Each value is normalized and put on one line with no turn label left in it, so an
answer can never open an agent's turn (and hide the customer's words) nor a question a
customer's (and have the form's own words scored). Pure, like the rest of `domain`.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from intentguard.domain.speakers import without_turn_labels
from intentguard.domain.text import collapse_whitespace, normalize_text

MAX_ANSWERS = 20
MAX_QUESTION_CHARS = 500
MAX_ANSWER_CHARS = 5_000
MAX_COMMENT_CHARS = 20_000
MAX_RATING_SCALE = 100
AGENT_LABEL = "Agent: "
CUSTOMER_LABEL = "Customer: "


class FormProblem(StrEnum):
    TOO_MANY_ANSWERS = "too_many_answers"
    TOO_LONG = "too_long"
    RATING_RANGE = "rating_range"
    SCALE_RANGE = "scale_range"
    NO_WORDS = "no_words"


class FormRefusedError(ValueError):
    """A form that cannot be a communication. `field` names where (`form.rating`,
    `form.answers.3.answer`); the message names a limit, never a value."""

    def __init__(self, problem: FormProblem, field: str, message: str) -> None:
        super().__init__(message)
        self.problem = problem
        self.field = field
        self.message = message


@dataclass(frozen=True, slots=True)
class FormAnswer:
    question: str = ""
    answer: str = ""


@dataclass(frozen=True, slots=True)
class FormSubmission:
    """A checked form: building one with a value out of bounds raises
    `FormRefusedError`."""

    rating: int | None = None
    max_rating: int | None = None
    answers: tuple[FormAnswer, ...] = ()
    comment: str = ""

    def __post_init__(self) -> None:
        _check_rating(self.rating, self.max_rating)
        if len(self.answers) > MAX_ANSWERS:
            raise FormRefusedError(
                FormProblem.TOO_MANY_ANSWERS, "form.answers", f"at most {MAX_ANSWERS} answers"
            )
        for index, pair in enumerate(self.answers):
            _check_length(pair.question, MAX_QUESTION_CHARS, f"form.answers.{index}.question")
            _check_length(pair.answer, MAX_ANSWER_CHARS, f"form.answers.{index}.answer")
        _check_length(self.comment, MAX_COMMENT_CHARS, "form.comment")

    @property
    def answered(self) -> int:
        """The answers that hold words."""
        return sum(1 for pair in self.answers if _line(pair.answer))

    def metadata(self) -> dict[str, object]:
        """What a communication keeps of the form beside its text: numbers only."""
        return {
            "form": {
                "rating": self.rating,
                "max_rating": self.max_rating,
                "answers": self.answered,
            }
        }


def render(form: FormSubmission) -> str:
    """The form as turns: `Agent: <question>` before each answer that holds words,
    `Customer: <answer>`, then `Customer: <comment>`. A form with no words of the
    customer's is refused (`no_words`): a rating alone is not scored."""
    lines: list[str] = []
    for pair in form.answers:
        answer = _line(pair.answer)
        if not answer:
            continue
        question = _line(pair.question)
        if question:
            lines.append(AGENT_LABEL + question)
        lines.append(CUSTOMER_LABEL + answer)
    comment = _line(form.comment)
    if comment:
        lines.append(CUSTOMER_LABEL + comment)
    if not lines:
        raise FormRefusedError(
            FormProblem.NO_WORDS,
            "form",
            "holds no words from the customer: a rating alone is not scored",
        )
    return "\n".join(lines)


def inert_values(text: str) -> str:
    """A rendered form with every value's turn labels made inert again, its own line
    labels kept: what masking a rendered form may need (ADR-0034)."""
    return "\n".join(_inert_line(line) for line in text.split("\n"))


def _inert_line(line: str) -> str:
    for label in (AGENT_LABEL, CUSTOMER_LABEL):
        if line.startswith(label):
            return label + without_turn_labels(line[len(label) :])
    return without_turn_labels(line)


def _line(value: str) -> str:
    """A value on one line, normalized as the pipeline reads it, with no turn label."""
    return collapse_whitespace(without_turn_labels(normalize_text(value)))


def _check_rating(rating: int | None, scale: int | None) -> None:
    if scale is not None and not 1 <= scale <= MAX_RATING_SCALE:
        raise FormRefusedError(
            FormProblem.SCALE_RANGE, "form.max_rating", f"must be from 1 to {MAX_RATING_SCALE}"
        )
    top = scale if scale is not None else MAX_RATING_SCALE
    if rating is not None and not 0 <= rating <= top:
        raise FormRefusedError(FormProblem.RATING_RANGE, "form.rating", f"must be from 0 to {top}")


def _check_length(value: str, limit: int, field: str) -> None:
    if len(value) > limit:
        raise FormRefusedError(FormProblem.TOO_LONG, field, f"is longer than {limit:,} characters")

"""Annotation (ADR-0029), as pure rules: the state an item is in, who may add the next
annotation, what a person is shown, and the reading an item ends with.

Two people label each item, blind. Until an item has two annotations nobody is shown
another person's label, and the annotate view never shows the model's label, score or
evidence, nor a seeded `expected`. Two equal labels agree; two different labels are a
dispute, which an adjudication settles. A scenario or a style the two annotators
disagree on stays blank unless the adjudicator sets it. An item whose communication's
text was purged is unavailable: nobody can read it any more. An item is a communication
or, from slice 4.9, a case (one customer and campaign in one window, read across its
texts; `domain.cases`): the same rules hold, a case's scenario is `wts-multichannel`'s,
and a case is unavailable once any of its texts is purged.

    open --2 equal labels--> agreed
    open --2 different labels--> disputed --adjudication--> adjudicated
    open | disputed --text purged--> unavailable
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from intentguard.domain.cases import CASE_SCENARIOS
from intentguard.domain.labels import Label
from intentguard.domain.problems import Problem

ANNOTATIONS_PER_ITEM = 2
NOTE_MAX_CHARS = 1000
INSTRUCTIONS_MAX_CHARS = 4000
TASK_NAME_MAX_CHARS = 120
TASK_MAX_ITEMS = 5000
# The frozen benchmark's eight scenarios (datasets/README.md).
SCENARIOS: tuple[str, ...] = (
    "clear_interest",
    "explicit_rejection",
    "polite_deflection",
    "not_now",
    "contradictory",
    "varied_style",
    "opt_out",
    "thin_reply",
)
STYLES: tuple[str, ...] = (
    "plain",
    "terse",
    "verbose",
    "indirect",
    "hinglish_roman",
    "hinglish_devanagari",
)


class ItemState(StrEnum):
    OPEN = "open"
    AGREED = "agreed"
    DISPUTED = "disputed"
    ADJUDICATED = "adjudicated"
    UNAVAILABLE = "unavailable"


class TaskStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class ItemKind(StrEnum):
    """What an item asks a person to read, and what a task holds (one kind per task)."""

    COMMUNICATION = "communication"
    CASE = "case"  # one customer and campaign in one window, read across its texts (4.9)


class ExampleAgreement(StrEnum):
    """How an annotated example's label was reached."""

    UNANIMOUS = "unanimous"
    ADJUDICATED = "adjudicated"


class ExampleScope(StrEnum):
    COMMUNICATION = "communication"
    CASE = "case"  # a multichannel case's label (4.7)


# The states a purge turns into `unavailable`: the item still needed a person to read it.
STATES_NEEDING_TEXT: frozenset[str] = frozenset({ItemState.OPEN, ItemState.DISPUTED})


class Refusal(StrEnum):
    """Why a write is refused; each is a 409 of its own."""

    TASK_CLOSED = "task_closed"
    ITEM_UNAVAILABLE = "item_unavailable"
    ALREADY_ANNOTATED = "already_annotated"
    ITEM_COMPLETE = "item_complete"
    NOT_DISPUTED = "not_disputed"
    TASK_HAS_DISPUTES = "task_has_disputes"


@dataclass(frozen=True, slots=True)
class Reading:
    """One person's reading of an item: who (an id, as text) and what they said."""

    annotator: str
    label: str
    scenario: str = ""
    style: str = ""


@dataclass(frozen=True, slots=True)
class FinalReading:
    """The reading an item ends with, which its labelled example records."""

    label: str
    scenario: str
    style: str
    agreement: ExampleAgreement


def reading_problems(
    *, label: str, scenario: str, style: str, note: str, kind: str = ItemKind.COMMUNICATION
) -> list[Problem]:
    """What keeps an annotation or an adjudication from being recorded. A case's
    scenario is one of `wts-multichannel`'s; a communication's one of the benchmark's."""
    problems: list[Problem] = []
    if label not in Label:
        problems.append(Problem("label", "One of INTERESTED, UNCERTAIN or DISENGAGED"))
    if kind == ItemKind.CASE:
        if scenario and scenario not in CASE_SCENARIOS:
            problems.append(Problem("scenario", "One of the multichannel scenarios, or blank"))
    elif scenario and scenario not in SCENARIOS:
        problems.append(Problem("scenario", "One of the benchmark's eight scenarios, or blank"))
    if style and style not in STYLES:
        problems.append(Problem("style", f"One of {', '.join(STYLES)}, or blank"))
    if len(note) > NOTE_MAX_CHARS:
        problems.append(Problem("note", f"A note is at most {NOTE_MAX_CHARS} characters"))
    return problems


def annotation_refusal(
    *,
    task_status: str,
    state: str,
    has_text: bool,
    readings: Sequence[Reading],
    annotator: str,
) -> Refusal | None:
    """Why `annotator` may not add a reading to the item now, or None. The caller counts
    `readings` under the item's row lock, so a third reading is refused even when two
    people submit at once."""
    if task_status != TaskStatus.OPEN:
        return Refusal.TASK_CLOSED
    if state == ItemState.UNAVAILABLE or not has_text:
        return Refusal.ITEM_UNAVAILABLE
    if any(reading.annotator == annotator for reading in readings):
        return Refusal.ALREADY_ANNOTATED
    if len(readings) >= ANNOTATIONS_PER_ITEM:
        return Refusal.ITEM_COMPLETE
    return None


def state_after(readings: Sequence[Reading]) -> ItemState:
    """The item's state once it holds `readings`: open below two, then agreed or
    disputed on the label alone."""
    if len(readings) < ANNOTATIONS_PER_ITEM:
        return ItemState.OPEN
    return ItemState.AGREED if len({r.label for r in readings}) == 1 else ItemState.DISPUTED


def adjudication_refusal(*, state: str, has_text: bool) -> Refusal | None:
    """Only a disputed item whose text is still stored takes an adjudication."""
    if state != ItemState.DISPUTED:
        return Refusal.NOT_DISPUTED
    if not has_text:
        return Refusal.ITEM_UNAVAILABLE
    return None


def close_refusal(states: Iterable[str]) -> Refusal | None:
    """A task closes once no item waits for an adjudication."""
    if any(state == ItemState.DISPUTED for state in states):
        return Refusal.TASK_HAS_DISPUTES
    return None


def shared(values: Iterable[str]) -> str:
    """The value every reading gave, or blank when they differ or any left it blank."""
    distinct = set(values)
    if len(distinct) != 1:
        return ""
    return distinct.pop()


def agreed_reading(readings: Sequence[Reading]) -> FinalReading:
    """Two equal labels: that label, and the scenario and style both gave."""
    label = shared(r.label for r in readings)
    if len(readings) < ANNOTATIONS_PER_ITEM or not label:
        msg = "An agreed reading needs two readings with one label"
        raise ValueError(msg)
    return FinalReading(
        label=label,
        scenario=shared(r.scenario for r in readings),
        style=shared(r.style for r in readings),
        agreement=ExampleAgreement.UNANIMOUS,
    )


def adjudicated_reading(readings: Sequence[Reading], adjudication: Reading) -> FinalReading:
    """The adjudicator's label; a scenario or style they leave blank is the one both
    annotators gave, or blank when the annotators disagree."""
    return FinalReading(
        label=adjudication.label,
        scenario=adjudication.scenario or shared(r.scenario for r in readings),
        style=adjudication.style or shared(r.style for r in readings),
        agreement=ExampleAgreement.ADJUDICATED,
    )


def shown[R](
    readings: Sequence[R],
    *,
    annotator_of: Callable[[R], str],
    viewer: str | None,
    sees_complete: bool,
) -> list[R]:
    """The blind rule: what a viewer is shown of an item's readings. Before the item has
    two, only the viewer's own (nothing to a viewer who has none). From two on, every
    reading to a viewer allowed to see completed items, and the viewer's own to others."""
    complete = len(readings) >= ANNOTATIONS_PER_ITEM
    if complete and sees_complete:
        return list(readings)
    return [r for r in readings if viewer is not None and annotator_of(r) == viewer]

"""Annotation as pure rules (ADR-0029): the item's state machine, the refusals, the
reading an item ends with, and the blind rule."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from intentguard.domain.annotation import (
    NOTE_MAX_CHARS,
    SCENARIOS,
    STYLES,
    ExampleAgreement,
    ItemState,
    Reading,
    Refusal,
    TaskStatus,
    adjudicated_reading,
    adjudication_refusal,
    agreed_reading,
    annotation_refusal,
    close_refusal,
    reading_problems,
    shown,
    state_after,
)

INT, U, D = "INTERESTED", "UNCERTAIN", "DISENGAGED"


def _refusal(
    readings: list[Reading],
    *,
    annotator: str = "carol",
    task_status: str = TaskStatus.OPEN,
    state: str = ItemState.OPEN,
    has_text: bool = True,
) -> Refusal | None:
    return annotation_refusal(
        task_status=task_status,
        state=state,
        has_text=has_text,
        readings=readings,
        annotator=annotator,
    )


def test_two_readings_settle_the_item_on_the_label_alone() -> None:
    ann = Reading("ann", INT, "clear_interest", "terse")

    assert state_after([]) == ItemState.OPEN
    assert state_after([ann]) == ItemState.OPEN
    assert state_after([ann, Reading("bob", INT, "not_now", "")]) == ItemState.AGREED
    assert state_after([ann, Reading("bob", U)]) == ItemState.DISPUTED


def test_an_item_takes_two_annotations_from_two_people() -> None:
    ann, bob = Reading("ann", INT), Reading("bob", D)

    assert _refusal([], annotator="ann") is None
    assert _refusal([ann], annotator="bob") is None
    assert _refusal([ann], annotator="ann") == Refusal.ALREADY_ANNOTATED
    assert _refusal([ann, bob], annotator="carol") == Refusal.ITEM_COMPLETE
    # Their own second try is "already annotated", the more telling answer.
    assert _refusal([ann, bob], annotator="bob") == Refusal.ALREADY_ANNOTATED


def test_a_closed_task_or_an_unavailable_item_takes_no_annotation() -> None:
    assert _refusal([], task_status=TaskStatus.CLOSED) == Refusal.TASK_CLOSED
    assert _refusal([], state=ItemState.UNAVAILABLE) == Refusal.ITEM_UNAVAILABLE
    assert _refusal([], has_text=False) == Refusal.ITEM_UNAVAILABLE


@pytest.mark.parametrize("state", [s for s in ItemState if s != ItemState.DISPUTED])
def test_only_a_disputed_item_is_adjudicated(state: ItemState) -> None:
    assert adjudication_refusal(state=state, has_text=True) == Refusal.NOT_DISPUTED
    assert adjudication_refusal(state=ItemState.DISPUTED, has_text=True) is None
    assert adjudication_refusal(state=ItemState.DISPUTED, has_text=False) == (
        Refusal.ITEM_UNAVAILABLE
    )


def test_a_task_closes_once_no_item_is_disputed() -> None:
    assert close_refusal([ItemState.OPEN, ItemState.AGREED, ItemState.UNAVAILABLE]) is None
    assert close_refusal([ItemState.AGREED, ItemState.DISPUTED]) == Refusal.TASK_HAS_DISPUTES


def test_an_agreed_reading_keeps_what_both_gave() -> None:
    final = agreed_reading(
        [Reading("ann", INT, "clear_interest", "terse"), Reading("bob", INT, "clear_interest", "")]
    )

    assert (final.label, final.scenario, final.style, final.agreement) == (
        INT,
        "clear_interest",
        "",  # one left the style blank: it stays blank
        ExampleAgreement.UNANIMOUS,
    )
    with pytest.raises(ValueError, match="two readings with one label"):
        agreed_reading([Reading("ann", INT), Reading("bob", D)])


def test_the_adjudicator_settles_the_label_and_what_the_two_disagreed_on() -> None:
    readings = [Reading("ann", INT, "not_now", "terse"), Reading("bob", U, "not_now", "verbose")]

    blank = adjudicated_reading(readings, Reading("cat", U))
    assert (blank.label, blank.scenario, blank.style, blank.agreement) == (
        U,
        "not_now",  # both annotators gave it
        "",  # they disagreed and the adjudicator left it blank
        ExampleAgreement.ADJUDICATED,
    )
    chosen = adjudicated_reading(readings, Reading("ann", INT, "polite_deflection", "terse"))
    assert (chosen.label, chosen.scenario, chosen.style) == (INT, "polite_deflection", "terse")


def test_the_reading_problems() -> None:
    assert reading_problems(label=INT, scenario="", style="", note="") == []
    assert reading_problems(label=U, scenario=SCENARIOS[0], style=STYLES[-1], note="ok") == []
    fields = [
        p.field
        for p in reading_problems(
            label="MAYBE", scenario="haiku", style="shouty", note="x" * (NOTE_MAX_CHARS + 1)
        )
    ]
    assert fields == ["label", "scenario", "style", "note"]


def _annotator(reading: Reading) -> str:
    return reading.annotator


def test_blind_before_two_readings() -> None:
    first = [Reading("ann", INT)]

    # The annotator sees their own; another annotator and a researcher see nothing.
    assert shown(first, annotator_of=_annotator, viewer="ann", sees_complete=True) == first
    assert shown(first, annotator_of=_annotator, viewer="bob", sees_complete=True) == []
    assert shown(first, annotator_of=_annotator, viewer=None, sees_complete=True) == []


def test_from_two_readings_those_who_may_see_completed_items_see_both() -> None:
    both = [Reading("ann", INT), Reading("bob", D)]

    assert shown(both, annotator_of=_annotator, viewer=None, sees_complete=True) == both
    assert shown(both, annotator_of=_annotator, viewer="ann", sees_complete=False) == both[:1]
    assert shown(both, annotator_of=_annotator, viewer="cat", sees_complete=False) == []


@given(
    st.lists(
        st.tuples(st.sampled_from(["ann", "bob", "cat"]), st.sampled_from([INT, U, D])),
        max_size=1,
    ),
    st.sampled_from(["ann", "bob", "cat"]),
    st.booleans(),
)
def test_nobody_sees_another_persons_label_before_the_item_has_two(
    given_readings: list[tuple[str, str]], viewer: str, sees_complete: bool
) -> None:
    readings = [Reading(who, label) for who, label in given_readings]

    visible = shown(readings, annotator_of=_annotator, viewer=viewer, sees_complete=sees_complete)

    assert all(reading.annotator == viewer for reading in visible)

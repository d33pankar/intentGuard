"""The customer-campaign status rules (ADR-0021) as pure functions: the truth table
and the one invariant EC3 rests on."""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from intentguard.domain.status import (
    CurrentDecisionFacts,
    PairState,
    PairStatus,
    derive_status,
)

REVIEW = CurrentDecisionFacts("REQUIRES_REVIEW", None)
INTERESTED = CurrentDecisionFacts("DECIDED", "Interested")
NOT_INTERESTED = CurrentDecisionFacts("DECIDED", "Not interested")


@pytest.mark.parametrize(
    ("attempts_total", "attempts_successful", "communications_total", "decision", "expected"),
    [
        (2, 0, 0, None, PairState(PairStatus.NOT_CONTACTED, "Not contacted")),
        (1, 1, 0, None, PairState(PairStatus.CONTACTED, None)),
        (3, 1, 0, None, PairState(PairStatus.CONTACTED, None)),
        (2, 0, 1, None, PairState(PairStatus.AWAITING_DECISION, None)),
        (0, 0, 1, None, PairState(PairStatus.AWAITING_DECISION, None)),
        (0, 0, 1, REVIEW, PairState(PairStatus.NEEDS_REVIEW, None)),
        (4, 0, 2, INTERESTED, PairState(PairStatus.INTERESTED, "Interested")),
        (0, 0, 1, NOT_INTERESTED, PairState(PairStatus.NOT_INTERESTED, "Not interested")),
        # A decision outranks everything the history says, however it was reached.
        (5, 3, 9, NOT_INTERESTED, PairState(PairStatus.NOT_INTERESTED, "Not interested")),
        # A decided version with no resolution (the constraints allow the shape, nothing
        # writes it) says nothing: the history rules apply, in Python as in the view.
        (
            2,
            0,
            1,
            CurrentDecisionFacts("DECIDED", None),
            PairState(PairStatus.AWAITING_DECISION, None),
        ),
        (2, 1, 0, CurrentDecisionFacts("DECIDED", None), PairState(PairStatus.CONTACTED, None)),
    ],
)
def test_the_truth_table(
    attempts_total: int,
    attempts_successful: int,
    communications_total: int,
    decision: CurrentDecisionFacts | None,
    expected: PairState,
) -> None:
    state = derive_status(
        attempts_total=attempts_total,
        attempts_successful=attempts_successful,
        communications_total=communications_total,
        decision=decision,
    )
    assert state == expected


def test_a_pair_with_no_history_has_no_status() -> None:
    with pytest.raises(ValueError, match="no history"):
        derive_status(
            attempts_total=0, attempts_successful=0, communications_total=0, decision=None
        )


@given(
    attempts_total=st.integers(min_value=0, max_value=6),
    successful=st.integers(min_value=0, max_value=6),
    communications_total=st.integers(min_value=0, max_value=3),
    decision=st.sampled_from([None, REVIEW, INTERESTED, NOT_INTERESTED]),
)
@settings(max_examples=200)
def test_not_contacted_holds_exactly_for_tries_without_contact_or_communication(
    attempts_total: int,
    successful: int,
    communications_total: int,
    decision: CurrentDecisionFacts | None,
) -> None:
    """EC3: `Not contacted` appears only for pairs with at least one attempt, none of
    them connected, and no communication (and so no decision)."""
    successful = min(successful, attempts_total)
    if attempts_total == 0 and communications_total == 0 and decision is None:
        return
    state = derive_status(
        attempts_total=attempts_total,
        attempts_successful=successful,
        communications_total=communications_total,
        decision=decision,
    )
    not_contacted = attempts_total > 0 and successful == 0 and communications_total == 0
    not_contacted = not_contacted and decision is None
    assert (state.status == PairStatus.NOT_CONTACTED) is not_contacted
    assert (state.resolution == "Not contacted") is not_contacted
    assert state.resolution in {None, "Interested", "Not interested", "Not contacted"}


# ---- a window that waits (slice 4.8) -------------------------------------------------------


STOPPED = CurrentDecisionFacts("DECIDED", "Not interested", True)
CONTINUED = CurrentDecisionFacts("DECIDED", "Interested", False)


@pytest.mark.parametrize("decision", [None, INTERESTED, CONTINUED])
def test_a_waiting_window_above_the_decision_awaits_one(
    decision: CurrentDecisionFacts | None,
) -> None:
    """The pair's newest evidence is being gathered: it awaits a decision, whatever an
    older window decided to continue with."""
    state = derive_status(
        attempts_total=1,
        attempts_successful=1,
        communications_total=2,
        decision=decision,
        waiting=True,
    )
    assert state == PairState(PairStatus.AWAITING_DECISION, None)


def test_a_standing_stop_outranks_a_waiting_window() -> None:
    """A stop is never hidden: `needs_review`, then the stop, then `awaiting_decision`."""
    state = derive_status(
        attempts_total=0,
        attempts_successful=0,
        communications_total=2,
        decision=STOPPED,
        waiting=True,
    )
    assert state == PairState(PairStatus.NOT_INTERESTED, "Not interested")


def test_a_decision_in_review_outranks_a_waiting_window() -> None:
    """The queue still holds the current version: a person can decide it."""
    state = derive_status(
        attempts_total=0,
        attempts_successful=0,
        communications_total=2,
        decision=REVIEW,
        waiting=True,
    )
    assert state == PairState(PairStatus.NEEDS_REVIEW, None)


def test_a_window_waits_for_a_communication_it_holds() -> None:
    with pytest.raises(ValueError, match="waits"):
        derive_status(
            attempts_total=1,
            attempts_successful=1,
            communications_total=0,
            decision=None,
            waiting=True,
        )

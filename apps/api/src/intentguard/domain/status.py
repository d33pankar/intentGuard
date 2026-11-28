"""The current state of a customer-campaign pair (ADR-0021), derived from its history
alone. Pure functions, no I/O; the `customer_campaign_status` view computes the same
rules in SQL, and a property test keeps the two equal.

Precedence, highest first: the pair's current decision in review; a current decision
that stops (`to_stop`: a stop is never hidden); a window that waits for more channels and
ranks above the current decision (slice 4.8: the pair's newest evidence is being
gathered); the resolution the current decision was decided with; any communication, scored or not
(a decision is pending); any connected attempt (the customer was reached); and
otherwise, with tries and no contact, `not_contacted`. `Not contacted` is never stored:
it is the resolution of exactly that last case.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from intentguard.domain.labels import DecisionStatus, EngineResolution


class PairStatus(StrEnum):
    NEEDS_REVIEW = "needs_review"
    INTERESTED = "interested"
    NOT_INTERESTED = "not_interested"
    AWAITING_DECISION = "awaiting_decision"
    CONTACTED = "contacted"
    NOT_CONTACTED = "not_contacted"


# The statuses a current decision gives, by the resolution it was decided with.
_DECIDED_BY_VALUE = {
    EngineResolution.INTERESTED.value: PairStatus.INTERESTED,
    EngineResolution.NOT_INTERESTED.value: PairStatus.NOT_INTERESTED,
}


@dataclass(frozen=True, slots=True)
class CurrentDecisionFacts:
    """What the pair's current decision version says: its status, resolution and whether
    it stops."""

    status: str
    engine_resolution: str | None
    to_stop: bool | None = None


@dataclass(frozen=True, slots=True)
class PairState:
    status: PairStatus
    resolution: str | None


def derive_status(
    *,
    attempts_total: int,
    attempts_successful: int,
    communications_total: int,
    decision: CurrentDecisionFacts | None,
    waiting: bool = False,
) -> PairState:
    """The pair's status and resolution from its history; see the module note for
    the precedence. `waiting`: a window waits that ranks above the current decision (a
    waiting window holds a communication); a decision that stops outranks it. A pair
    with no history has no state: it is not a row."""
    if attempts_total == 0 and communications_total == 0 and decision is None:
        raise ValueError("a pair with no history has no status")
    if waiting and communications_total == 0:
        raise ValueError("a window waits for a communication it holds")
    if decision is not None:
        if decision.status == DecisionStatus.REQUIRES_REVIEW:
            return PairState(PairStatus.NEEDS_REVIEW, None)
        if waiting and decision.to_stop is not True:
            return PairState(PairStatus.AWAITING_DECISION, None)
        decided = _DECIDED_BY_VALUE.get(decision.engine_resolution or "")
        if decided is not None:
            return PairState(decided, decision.engine_resolution)
    if communications_total > 0:
        return PairState(PairStatus.AWAITING_DECISION, None)
    if attempts_successful > 0:
        return PairState(PairStatus.CONTACTED, None)
    return PairState(PairStatus.NOT_CONTACTED, EngineResolution.NOT_CONTACTED.value)

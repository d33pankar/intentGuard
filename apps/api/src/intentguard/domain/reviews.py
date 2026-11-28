"""Human verdicts on decisions (ADR-0019), as pure rules.

A reviewer decides a decision the engine sent to review, or overrides any
current decision. Either way the result is a new, decided version: no verdict
leaves a pair in review, and none yields `Not contacted`, which only contact
history derives. A decide carries a label (the reviewer's reading of the
communication, kept as a labelled example) and may carry a note; an override
carries a reason and may carry a label. An explicit opt-out stays stopped: no
override turns it back into "continue" (ADR-0012).
"""

from __future__ import annotations

from enum import StrEnum

from intentguard.domain.decisions import Decision
from intentguard.domain.labels import DecisionStatus, EngineResolution, Label
from intentguard.domain.problems import Problem

REASON_MIN_CHARS = 10
REASON_MAX_CHARS = 1000
NOTE_MAX_CHARS = 2000
REASON_RULE = f"An override needs a reason of {REASON_MIN_CHARS} to {REASON_MAX_CHARS} characters"
# The guard `scoring.pipeline` sets on an assessment when the customer opted out.
OPT_OUT_GUARD = "opt_out"


class ReviewKind(StrEnum):
    DECIDE = "decide"
    OVERRIDE = "override"
    CONFLICT = "conflict"  # slice 2.6: a resolved identity conflict


class Verdict(StrEnum):
    INTERESTED = "interested"
    NOT_INTERESTED = "not_interested"


_OUTCOMES = {
    Verdict.INTERESTED: Decision(DecisionStatus.DECIDED, EngineResolution.INTERESTED, False),
    Verdict.NOT_INTERESTED: Decision(DecisionStatus.DECIDED, EngineResolution.NOT_INTERESTED, True),
}


def outcome_of(verdict: Verdict) -> Decision:
    """The decided state a verdict produces."""
    return _OUTCOMES[Verdict(verdict)]


def review_problems(kind: str, verdict: str, *, label: str | None, note: str = "") -> list[Problem]:
    """What keeps a review request from being recorded: nothing, or each field at fault."""
    problems: list[Problem] = []
    if kind not in (ReviewKind.DECIDE, ReviewKind.OVERRIDE):
        problems.append(Problem("kind", "A review of a decision is a decide or an override"))
    if verdict not in Verdict:
        problems.append(Problem("verdict", f"Unknown verdict {verdict!r}"))
    if label and label not in Label:
        problems.append(Problem("label", f"Unknown label {label!r}"))
    if kind == ReviewKind.DECIDE:
        if not label:
            problems.append(Problem("label", "A label is required to decide"))
        if len(note) > NOTE_MAX_CHARS:
            problems.append(Problem("note", f"A note is at most {NOTE_MAX_CHARS} characters"))
    if (
        kind == ReviewKind.OVERRIDE
        and not REASON_MIN_CHARS <= len(note.strip()) <= REASON_MAX_CHARS
    ):
        problems.append(Problem("note", REASON_RULE))
    return problems


def override_allowed(guard: str, verdict: Verdict) -> bool:
    """Whether a human verdict may replace a decision whose assessment carried `guard`:
    an explicit opt-out is never turned back into "continue"."""
    return not (guard == OPT_OUT_GUARD and Verdict(verdict) == Verdict.INTERESTED)

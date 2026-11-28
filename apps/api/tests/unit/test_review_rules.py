"""The review rules (ADR-0019) as pure functions: what a verdict decides, what a
decide and an override must carry, and the opt-out lock."""

from __future__ import annotations

import pytest

from intentguard.domain.decisions import Decision
from intentguard.domain.labels import DecisionStatus, EngineResolution, Label
from intentguard.domain.problems import Problem
from intentguard.domain.reviews import (
    NOTE_MAX_CHARS,
    OPT_OUT_GUARD,
    REASON_MAX_CHARS,
    REASON_MIN_CHARS,
    REASON_RULE,
    ReviewKind,
    Verdict,
    outcome_of,
    override_allowed,
    review_problems,
)
from intentguard.scoring.pipeline import GUARD_OPT_OUT

REASON = "The customer called back and asked us to stop."


def test_verdicts_map_to_decided_outcomes() -> None:
    assert outcome_of(Verdict.INTERESTED) == Decision(
        DecisionStatus.DECIDED, EngineResolution.INTERESTED, False
    )
    assert outcome_of(Verdict.NOT_INTERESTED) == Decision(
        DecisionStatus.DECIDED, EngineResolution.NOT_INTERESTED, True
    )


def test_no_verdict_yields_not_contacted_or_leaves_the_pair_in_review() -> None:
    for verdict in Verdict:
        outcome = outcome_of(verdict)
        assert outcome.status == DecisionStatus.DECIDED
        assert outcome.engine_resolution != EngineResolution.NOT_CONTACTED
        assert outcome.to_stop is not None


def test_a_decide_needs_a_label_and_may_carry_a_note() -> None:
    assert review_problems(ReviewKind.DECIDE, Verdict.INTERESTED, label=None, note="") == [
        Problem("label", "A label is required to decide")
    ]
    assert review_problems(ReviewKind.DECIDE, Verdict.INTERESTED, label="", note="") == [
        Problem("label", "A label is required to decide")
    ]
    assert review_problems(ReviewKind.DECIDE, Verdict.INTERESTED, label=Label.UNCERTAIN) == []
    assert (
        review_problems(
            ReviewKind.DECIDE, Verdict.NOT_INTERESTED, label="DISENGAGED", note="x" * NOTE_MAX_CHARS
        )
        == []
    )
    assert review_problems(
        ReviewKind.DECIDE,
        Verdict.NOT_INTERESTED,
        label="DISENGAGED",
        note="x" * (NOTE_MAX_CHARS + 1),
    ) == [Problem("note", f"A note is at most {NOTE_MAX_CHARS} characters")]


@pytest.mark.parametrize(
    ("note", "ok"),
    [
        ("", False),
        ("x" * (REASON_MIN_CHARS - 1), False),
        ("x" * REASON_MIN_CHARS, True),
        (REASON, True),
        ("x" * REASON_MAX_CHARS, True),
        ("x" * (REASON_MAX_CHARS + 1), False),
    ],
)
def test_an_override_needs_a_reason_of_ten_to_a_thousand_characters(note: str, ok: bool) -> None:
    problems = review_problems(ReviewKind.OVERRIDE, Verdict.NOT_INTERESTED, label=None, note=note)
    if ok:
        assert problems == []
    else:
        assert problems == [Problem("note", REASON_RULE)]


def test_a_reason_of_spaces_is_no_reason() -> None:
    assert review_problems(
        ReviewKind.OVERRIDE, Verdict.NOT_INTERESTED, label=None, note=" " * 12
    ) == [Problem("note", REASON_RULE)]
    assert (
        review_problems(
            ReviewKind.OVERRIDE, Verdict.NOT_INTERESTED, label=None, note=f"  {REASON}  "
        )
        == []
    )


def test_an_override_may_carry_a_label_but_only_a_known_one() -> None:
    assert (
        review_problems(ReviewKind.OVERRIDE, Verdict.INTERESTED, label="INTERESTED", note=REASON)
        == []
    )
    assert review_problems(ReviewKind.OVERRIDE, Verdict.INTERESTED, label="MAYBE", note=REASON) == [
        Problem("label", "Unknown label 'MAYBE'")
    ]
    assert review_problems(ReviewKind.DECIDE, Verdict.INTERESTED, label="MAYBE", note="") == [
        Problem("label", "Unknown label 'MAYBE'")
    ]


def test_unknown_kinds_and_verdicts_are_problems_not_crashes() -> None:
    assert review_problems("conflict", Verdict.INTERESTED, label="INTERESTED", note="") == [
        Problem("kind", "A review of a decision is a decide or an override")
    ]
    assert review_problems(ReviewKind.DECIDE, "maybe", label="INTERESTED", note="") == [
        Problem("verdict", "Unknown verdict 'maybe'")
    ]


def test_the_opt_out_lock_keeps_an_explicit_opt_out_stopped() -> None:
    assert OPT_OUT_GUARD == GUARD_OPT_OUT
    assert override_allowed(OPT_OUT_GUARD, Verdict.INTERESTED) is False
    assert override_allowed(OPT_OUT_GUARD, Verdict.NOT_INTERESTED) is True
    assert override_allowed("", Verdict.INTERESTED) is True
    assert override_allowed("bare_reply", Verdict.INTERESTED) is True

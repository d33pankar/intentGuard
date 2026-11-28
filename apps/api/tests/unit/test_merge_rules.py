"""The conflict-verdict and merge rules (ADR-0022) as pure functions."""

from __future__ import annotations

import uuid

import pytest

from intentguard.domain.merge import (
    RESOLUTION_MAX_CHARS,
    ConflictFacts,
    ConflictVerdict,
    MergeCandidate,
    MergeRefusal,
    conflict_review_problems,
    flattening_map,
    merge_refusal,
)

CANDIDATES = ("MID-000001", "MID-000002")


@pytest.mark.parametrize(
    ("verdict", "survivor", "fields"),
    [
        ("same_customer", "MID-000001", []),
        ("same_customer", None, ["survivor_mid"]),
        ("same_customer", "MID-000009", ["survivor_mid"]),
        ("different_customers", None, []),
        ("different_customers", "MID-000001", ["survivor_mid"]),
        ("not_actionable", None, []),
        ("maybe", None, ["verdict"]),
    ],
)
def test_a_survivor_is_named_exactly_for_the_same_customer(
    verdict: str, survivor: str | None, fields: list[str]
) -> None:
    problems = conflict_review_problems(verdict, survivor_mid=survivor, candidate_mids=CANDIDATES)
    assert [p.field for p in problems] == fields


def test_a_conflict_note_fits_the_resolution_column() -> None:
    fits = conflict_review_problems(
        "not_actionable",
        survivor_mid=None,
        candidate_mids=CANDIDATES,
        note="x" * RESOLUTION_MAX_CHARS,
    )
    too_long = conflict_review_problems(
        "not_actionable", survivor_mid=None, candidate_mids=CANDIDATES, note="x" * 501
    )
    assert fits == [] and [p.field for p in too_long] == ["note"]
    assert set(ConflictVerdict) == {"same_customer", "different_customers", "not_actionable"}


A, B, C = MergeCandidate("MID-000001"), MergeCandidate("MID-000002"), MergeCandidate("MID-000003")
RESOLVED_SAME = ConflictFacts("resolved", "same_customer", "MID-000001", CANDIDATES)


@pytest.mark.parametrize(
    ("survivor", "merged", "conflict", "refusal"),
    [
        (A, B, RESOLVED_SAME, None),
        (A, A, RESOLVED_SAME, MergeRefusal.SAME_CUSTOMER),
        (A, B, ConflictFacts("open", "", None, CANDIDATES), MergeRefusal.CONFLICT_NOT_RESOLVED),
        (
            A,
            B,
            ConflictFacts("resolved", "different_customers", None, CANDIDATES),
            MergeRefusal.CONFLICT_NOT_RESOLVED,
        ),
        (
            A,
            B,
            ConflictFacts("resolved", "not_actionable", None, CANDIDATES),
            MergeRefusal.CONFLICT_NOT_RESOLVED,
        ),
        (B, A, RESOLVED_SAME, MergeRefusal.CONFLICT_NAMES_OTHERS),  # the other one survives
        (A, C, RESOLVED_SAME, MergeRefusal.CONFLICT_NAMES_OTHERS),  # C is no candidate
        (
            A,
            MergeCandidate("MID-000002", merged_into_mid="MID-000003"),
            RESOLVED_SAME,
            MergeRefusal.ALREADY_MERGED,
        ),
        (
            MergeCandidate("MID-000001", merged_into_mid="MID-000003"),
            B,
            RESOLVED_SAME,
            MergeRefusal.ALREADY_MERGED,
        ),
    ],
)
def test_the_merge_truth_table(
    survivor: MergeCandidate,
    merged: MergeCandidate,
    conflict: ConflictFacts,
    refusal: MergeRefusal | None,
) -> None:
    assert merge_refusal(survivor=survivor, merged=merged, conflict=conflict) is refusal


def test_the_flattening_map_points_the_whole_group_at_the_survivor() -> None:
    survivor, merged, older, oldest = (uuid.uuid4() for _ in range(4))
    assert flattening_map(survivor, merged, [older, oldest]) == {
        merged: survivor,
        older: survivor,
        oldest: survivor,
    }
    assert flattening_map(survivor, merged, []) == {merged: survivor}

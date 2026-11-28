"""Identity conflicts resolved and customers merged (ADR-0022), as pure rules.

A reviewer resolves a conflict as `same_customer` (naming which candidate
survives), `different_customers` or `not_actionable`. Only a conflict resolved as
the same customer may be followed by a merge, by an owner or admin, of the other
candidate into that survivor; the merge redirects (ADR-0017) and moves no history.
Merges stay flat: customers already merged into the merged one are re-pointed at
the survivor.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from intentguard.domain.problems import Problem

# A conflict note becomes the conflict's `resolution` (varchar 500).
RESOLUTION_MAX_CHARS = 500
MERGE_NOTE_MAX_CHARS = 1000


class ConflictVerdict(StrEnum):
    SAME_CUSTOMER = "same_customer"
    DIFFERENT_CUSTOMERS = "different_customers"
    NOT_ACTIONABLE = "not_actionable"


class ConflictStatus(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"


def conflict_review_problems(
    verdict: str, *, survivor_mid: str | None, candidate_mids: Sequence[str], note: str = ""
) -> list[Problem]:
    """What keeps a conflict verdict from being recorded: nothing, or each field at fault.
    A survivor is named exactly when the customers are the same, and is a candidate."""
    problems: list[Problem] = []
    if verdict not in ConflictVerdict:
        problems.append(Problem("verdict", f"Unknown verdict {verdict!r}"))
    elif verdict == ConflictVerdict.SAME_CUSTOMER:
        if not survivor_mid:
            problems.append(Problem("survivor_mid", "Name the customer that survives"))
        elif survivor_mid not in candidate_mids:
            problems.append(Problem("survivor_mid", "The survivor must be one of the candidates"))
    elif survivor_mid:
        problems.append(
            Problem("survivor_mid", "A survivor is named only when the customers are the same")
        )
    if len(note) > RESOLUTION_MAX_CHARS:
        problems.append(Problem("note", f"A note is at most {RESOLUTION_MAX_CHARS} characters"))
    return problems


def resolution_summary(verdict: str, survivor_mid: str | None) -> str:
    """What the conflict row says about its resolution: a fixed phrase, never the
    reviewer's note, which is free text and stays on the review (session-only)."""
    if verdict == ConflictVerdict.SAME_CUSTOMER:
        return f"resolved as the same customer; {survivor_mid} survives"
    if verdict == ConflictVerdict.DIFFERENT_CUSTOMERS:
        return "resolved as different customers"
    return "not actionable"


@dataclass(frozen=True, slots=True)
class MergeCandidate:
    """A customer as the merge rules see it: its MID and, when it was merged already,
    the MID it was merged into."""

    mid: str
    merged_into_mid: str | None = None


@dataclass(frozen=True, slots=True)
class ConflictFacts:
    """What the merge rules read from the conflict named for the merge."""

    status: str
    verdict: str
    survivor_mid: str | None
    candidate_mids: Sequence[str]


class MergeRefusal(StrEnum):
    """Why a merge is refused, each a stable code the API answers with."""

    SAME_CUSTOMER = "same_customer"  # the two MIDs are one customer: 422
    CONFLICT_NOT_RESOLVED = "conflict_not_resolved"  # 409
    CONFLICT_NAMES_OTHERS = "conflict_names_others"  # 422
    ALREADY_MERGED = "already_merged"  # 409


def merge_refusal(
    *, survivor: MergeCandidate, merged: MergeCandidate, conflict: ConflictFacts
) -> MergeRefusal | None:
    """Why `merged` may not be merged into `survivor` on the strength of `conflict`;
    None when it may. The conflict must be resolved as the same customer, name both
    customers among its candidates and this survivor as its survivor; and neither
    customer may already be merged."""
    if survivor.mid == merged.mid:
        return MergeRefusal.SAME_CUSTOMER
    if conflict.status != ConflictStatus.RESOLVED or (
        conflict.verdict != ConflictVerdict.SAME_CUSTOMER
    ):
        return MergeRefusal.CONFLICT_NOT_RESOLVED
    # Before the names are compared: a candidate merged since names its survivor in the
    # conflict's effective candidates, so a merged customer would otherwise read as a
    # stranger to the conflict rather than as already merged.
    if survivor.merged_into_mid is not None or merged.merged_into_mid is not None:
        return MergeRefusal.ALREADY_MERGED
    if (
        survivor.mid not in conflict.candidate_mids
        or merged.mid not in conflict.candidate_mids
        or conflict.survivor_mid != survivor.mid
    ):
        return MergeRefusal.CONFLICT_NAMES_OTHERS
    return None


def flattening_map(
    survivor_id: uuid.UUID, merged_id: uuid.UUID, merged_members: Iterable[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Where each customer of the merged one's group points after the merge: the
    merged customer and every customer already merged into it point at the survivor,
    so the group stays one hop deep."""
    return dict.fromkeys((merged_id, *merged_members), survivor_id)

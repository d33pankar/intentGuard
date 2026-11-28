"""Cases (slice 4.9) as pure rules: what a case is, its key, and its window.

A case is one customer and one campaign in one window, read across the window's
communications: the unit a fused decision decides (ADR-0035), a person labels in a
case annotation item (ADR-0029's addendum), and a `multichannel` dataset version holds.

Its key is `<effective customer>/<campaign>/<window>`, by ids: a month's id
(`2026-10`), or a rolling window's end (`20261120T090000Z`), so two cases months apart
in one rolling series are two cases. A review of a fused decision and an annotation of a
case item build it the same way (`case_key`). At most 90 characters
(`datasets_labeledexample.case_key` holds 100).

A case's texts are the merge group's communications for its campaign whose event time
falls in its window or that were received in it (ADR-0035: an opt-out is effective on
receipt), in event-time order. What a person read of them is bound to their annotation
by `texts_digest`, a SHA-256 over each text's channel, event time and text (null once
purged), in order: opaque, it says nothing a person may not see.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Final

from intentguard.domain.research import canonical_json, sha256_hex
from intentguard.domain.windows import (
    DEFAULT_WINDOW,
    MONTHLY,
    ROLLING_30D,
    Window,
    month_of,
    rolling_window,
)

# The `wts-multichannel` scenarios (the dataset spec of slice 4.9): a case annotation's
# scenario is one of these, or blank.
CASE_SCENARIOS: Final = (
    "all_warm",
    "one_commits",
    "all_closed",
    "polite_then_refusal",
    "opt_out_one_channel",
    "all_vague",
    "commit_and_refuse",
    "thin_mixed",
)
CASE_LABEL_RULE: Final = "wts-case-rule-1"
# A case holds at most this many communications: a case item over more is refused, a
# case annotated after it grew past it is refused, and a cut leaves it out.
CASE_MAX_TEXTS: Final = 50
# A case task holds at most this many cases: a cut holds at most 2,000 cases too.
CASE_TASK_MAX_ITEMS: Final = 2_000
ROLLING_END_FORMAT: Final = "%Y%m%dT%H%M%SZ"
CASE_SPLIT_RULE: Final = (
    "by case: a seeded shuffle of cases stratified by the case's scenario (by its label "
    "where none): ~40% test, ~30% val, rest train, each stratum as close as rounding "
    "allows and the version within one case; a case's texts share its split, as do one "
    "effective customer's cases, cases sharing a text and cases whose texts cover each "
    "other both ways; a case keeps the split an earlier version gave its texts, a case "
    "holding a text of a registered test split or copying a baseline probe line stays in "
    "test, one copying a baseline training line in train; where pins disagree, earlier "
    "versions decide, then the most pinned cases, ties to test, and only the cases "
    "pinned elsewhere are left out; of unpinned cases that would join cases settled in "
    "two splits, only those joined to two splits, then those joined to the split fewer "
    "of them reach, are left out; a case holding a text another dataset of the "
    "organization trains or validates on never goes to test"
)


class CaseKeyError(ValueError):
    """A key that does not name a case. The message names no customer."""


def window_part(window_id: str, window_end: datetime | None) -> str:
    """The window's part of a case key: a month's id, or a rolling window's end."""
    if window_id == ROLLING_30D:
        if window_end is None:
            msg = "a rolling window's case names its end"
            raise CaseKeyError(msg)
        return window_end.astimezone(UTC).strftime(ROLLING_END_FORMAT)
    return window_id


def case_key(
    customer_id: uuid.UUID, campaign_id: uuid.UUID, window_id: str, window_end: datetime | None
) -> str:
    """The case's key: `<effective customer>/<campaign>/<window>`."""
    if window_id == DEFAULT_WINDOW:
        msg = "a case is a window of a windowed campaign, never `default`"
        raise CaseKeyError(msg)
    return f"{customer_id}/{campaign_id}/{window_part(window_id, window_end)}"


def case_window(policy: str, window_id: str, window_end: datetime | None) -> Window:
    """The window a case names in a campaign of `policy`: a month by its id (any end
    given must be the month's), or the 30 days up to a rolling window's end."""
    if policy == MONTHLY:
        try:
            window = month_of(window_id)
        except ValueError:
            msg = "a monthly campaign's case names its month (`2026-10`)"
            raise CaseKeyError(msg) from None
        if window_end is not None and window_end.astimezone(UTC) != window.end:
            msg = "a month's case ends where the month ends"
            raise CaseKeyError(msg)
        return window
    if policy == ROLLING_30D:
        if window_id != ROLLING_30D or window_end is None:
            msg = "a rolling window's case is `rolling_30d` with its end"
            raise CaseKeyError(msg)
        return rolling_window(window_end)
    msg = "only a windowed campaign has cases"
    raise CaseKeyError(msg)


def stored_window(window_id: str, start: datetime, end: datetime) -> Window:
    """A case item's window from its stored bounds: a month ends exclusive, a rolling
    window at its newest event, inclusive."""
    return Window(window_id, start, end, end_inclusive=window_id == ROLLING_30D)


def texts_digest(texts: Iterable[tuple[str, datetime, str | None]]) -> str:
    """The SHA-256 of a case's texts as a person is shown them, in order: each one's
    channel, event time (UTC) and text, null once purged. Any text added, purged,
    masked or reordered changes it."""
    return sha256_hex(
        canonical_json(
            [
                [channel, event_time.astimezone(UTC).isoformat(), text]
                for channel, event_time, text in texts
            ]
        )
    )

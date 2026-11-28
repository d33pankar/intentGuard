"""Decision windows (ADR-0035) as pure rules: which window a communication falls in,
and what a window's bounds are.

A campaign's window policy is set when it is created and never changes:

- `per_communication`: the window `default`, one input, a version per communication.
  It has no bounds. Every product's default campaign decides this way.
- `monthly`: the UTC calendar month of the communication's event time, `YYYY-MM`, from
  the first instant of the month (inclusive) to the first of the next (exclusive).
- `rolling_30d`: one series, `rolling_30d`, over the 30 days up to the pair's newest
  event time, both ends inclusive. It is anchored on that event, never on the wall
  clock, so replaying the same communications gives the same window.

Event times are instants; a date given alone is midnight UTC of that day, so it falls
in the month of that date. Ingest refuses an event before `EARLIEST_EVENT` (1990), and
the bounds here are clamped to what a datetime holds, so no event time can fail a job.

An opt-out is effective on receipt (ADR-0035): it belongs to the window of its event
time and to the window holding the time it was received. `receipt_window` is the
month of the receipt; a rolling window holds an opt-out received at or after its start.

Readiness and cutoff (slice 4.8). A window with no version waits until it is ready: it
holds an input that counts (a usable score with a weight above 0) on at least the
policy's `min_channels` channels, or an opt-out, which never waits (rule 1 comes before
readiness); with the default of 1 any assessment decides it, as before. A window that
waits is decided at its cutoff, `cutoff_hours` after its first communication was
received (`created_at`, never its event time: a backdated email cannot close a window in
the past), with what it has. Once a window has a version, every assessment in it makes
the next one (ADR-0035's rule). A month keeps its
versions; the rolling series is decided while its current version reaches into the
window (`decided_by`), and begins again, and waits, after 30 days with nothing in them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

PER_COMMUNICATION: Final = "per_communication"
MONTHLY: Final = "monthly"
ROLLING_30D: Final = "rolling_30d"
WINDOW_POLICIES: Final = (PER_COMMUNICATION, MONTHLY, ROLLING_30D)

DEFAULT_WINDOW: Final = "default"
ROLLING_DAYS: Final = 30
ROLLING_SPAN: Final = timedelta(days=ROLLING_DAYS)
# No communication happened before this: ingest refuses an earlier event time on every
# channel, as `domain.email_text` refuses an earlier email `Date`.
EARLIEST_EVENT: Final = datetime(1990, 1, 1, tzinfo=UTC)
_FIRST: Final = datetime.min.replace(tzinfo=UTC)
_LAST: Final = datetime.max.replace(tzinfo=UTC)

# A policy's readiness (`catalog_policy.min_channels`, `cutoff_hours`): the defaults make
# every window ready at its first assessment, as before 4.8.
MIN_CHANNELS_DEFAULT: Final = 1
MIN_CHANNELS_MAX: Final = 4  # every channel (`domain.fusion.CHANNELS`; a test holds them)
CUTOFF_HOURS_DEFAULT: Final = 72
CUTOFF_HOURS_MAX: Final = 720  # 30 days


@dataclass(frozen=True, slots=True)
class Window:
    """One window of a pair's decisions: its id (the series its versions are numbered
    in) and its bounds. `end_inclusive` says whether `end` itself is inside: a month
    ends where the next begins, a rolling window at the newest event it holds."""

    id: str
    start: datetime
    end: datetime
    end_inclusive: bool

    def contains(self, at: datetime) -> bool:
        _require_aware(at)
        if at < self.start:
            return False
        return at <= self.end if self.end_inclusive else at < self.end


def is_windowed(policy: str) -> bool:
    """Whether a campaign with this window policy fuses its channels (ADR-0035)."""
    if policy not in WINDOW_POLICIES:
        msg = f"unknown window policy {policy!r}"
        raise ValueError(msg)
    return policy != PER_COMMUNICATION


def monthly_window(event_time: datetime) -> Window:
    """The UTC calendar month the event falls in. December 9999 ends at the last
    instant a datetime holds, inclusive."""
    _require_aware(event_time)
    at = _utc(event_time)
    start = datetime(at.year, at.month, 1, tzinfo=UTC)
    window_id = f"{at.year:04d}-{at.month:02d}"
    if at.month < 12:
        return Window(window_id, start, start.replace(month=at.month + 1), end_inclusive=False)
    if at.year < _LAST.year:
        return Window(window_id, start, datetime(at.year + 1, 1, 1, tzinfo=UTC), False)
    return Window(window_id, start, _LAST, end_inclusive=True)


def month_of(window_id: str) -> Window:
    """A monthly window from its id (`YYYY-MM`)."""
    year, _, month = window_id.partition("-")
    if len(year) != 4 or len(month) != 2 or not (year + month).isdigit():
        msg = f"{window_id!r} is not a month"
        raise ValueError(msg)
    return monthly_window(datetime(int(year), int(month), 1, tzinfo=UTC))


def rolling_window(newest_event: datetime) -> Window:
    """The 30 days up to the pair's newest event, both ends inclusive; one that would
    start before the first instant a datetime holds starts there."""
    _require_aware(newest_event)
    end = _utc(newest_event)
    start = end - ROLLING_SPAN if end - _FIRST >= ROLLING_SPAN else _FIRST
    return Window(id=ROLLING_30D, start=start, end=end, end_inclusive=True)


def receipt_window(policy: str, received_at: datetime) -> Window | None:
    """The month an opt-out received at `received_at` also belongs to; None for a
    rolling campaign, whose one series holds an opt-out received at or after its start
    (`holds_receipt`)."""
    return monthly_window(received_at) if policy == MONTHLY else None


def holds_receipt(window: Window, received_at: datetime) -> bool:
    """Whether an opt-out received then is effective in the window: received in the
    month, or, for a rolling window, at or after its start (the window runs up to the
    pair's newest event, and a receipt later than that is the present). The
    specification of its SQL twin, `communications.selectors.window_assessments`'s
    `received` filter; a property test holds the two equal
    (`tests/integration/test_window_candidates.py`)."""
    _require_aware(received_at)
    if window.id == ROLLING_30D:
        return received_at >= window.start
    return window.contains(received_at)


def window_for(policy: str, event_time: datetime, newest_event: datetime) -> Window:
    """The window a windowed campaign decides a communication in: its month, or the
    rolling window the pair's newest event anchors (`newest_event` is at least
    `event_time`: the communication itself is one of the pair's)."""
    if policy == MONTHLY:
        return monthly_window(event_time)
    if policy == ROLLING_30D:
        if newest_event < event_time:
            msg = "the pair's newest event cannot be older than one of its communications"
            raise ValueError(msg)
        return rolling_window(newest_event)
    msg = f"{policy!r} has no window: a per-communication campaign decides in `default`"
    raise ValueError(msg)


def min_channels_problem(value: object) -> str:
    """Why this cannot be a policy's `min_channels`, or "": a whole number of channels
    from 1 to every channel."""
    if isinstance(value, bool) or not isinstance(value, int):
        return "is a whole number of channels"
    if not MIN_CHANNELS_DEFAULT <= value <= MIN_CHANNELS_MAX:
        return f"is from {MIN_CHANNELS_DEFAULT} to {MIN_CHANNELS_MAX}"
    return ""


def cutoff_hours_problem(value: object) -> str:
    """Why this cannot be a policy's `cutoff_hours`, or "": whole hours, 1 to 720."""
    if isinstance(value, bool) or not isinstance(value, int):
        return "is a whole number of hours"
    if not 1 <= value <= CUTOFF_HOURS_MAX:
        return f"is from 1 to {CUTOFF_HOURS_MAX}"
    return ""


def is_ready(*, counted: int, heard: int, opt_out: bool, min_channels: int) -> bool:
    """Whether a window with no version is decided now. An opt-out never waits (rule 1
    comes before readiness). Otherwise it needs `min_channels` channels that count: a
    channel counts when it has an input that counts (a usable score with a weight above
    0), so a bare reply, an inactive model's score or a channel the policy weighs 0
    never releases a wait for a second channel (`counted`, of the `heard` channels the
    window holds an assessment of). With the default of 1 any assessment decides, as
    before 4.8."""
    if not 0 <= counted <= heard or min_channels < MIN_CHANNELS_DEFAULT:
        msg = "a window counts no more channels than it heard, and waits for one at least"
        raise ValueError(msg)
    if opt_out:
        return True
    if min_channels == MIN_CHANNELS_DEFAULT:
        return heard > 0
    return counted >= min_channels


def cutoff_of(first_received: datetime, cutoff_hours: int) -> datetime:
    """When a waiting window is decided with what it has: `cutoff_hours` after its first
    communication was received. Clamped to the last instant a datetime holds."""
    _require_aware(first_received)
    if cutoff_hours < 1:
        msg = "a cutoff is an hour or more after the first receipt"
        raise ValueError(msg)
    at = _utc(first_received)
    span = timedelta(hours=cutoff_hours)
    return at + span if _LAST - at >= span else _LAST


def decided_by(window: Window, version_end: datetime | None) -> bool:
    """Whether the series' current version still decides `window`, so the window no
    longer waits: a month's always does; the rolling series' does while its window
    reaches into this one (its end, the newest event it read, at or after this window's
    start). A rolling series silent for 30 days begins again, and waits as a new window
    does, its old version current until the new one is decided."""
    if window.id != ROLLING_30D:
        return True
    if version_end is None:
        return False
    _require_aware(version_end)
    return version_end >= window.start


def _utc(at: datetime) -> datetime:
    """The instant in UTC; one too close to a datetime's limits to convert is clamped."""
    try:
        return at.astimezone(UTC)
    except OverflowError:
        return _FIRST if at.year == datetime.min.year else _LAST


def _require_aware(at: datetime) -> None:
    if at.tzinfo is None or at.utcoffset() is None:
        msg = "an event time is an instant: a naive datetime has no month"
        raise ValueError(msg)

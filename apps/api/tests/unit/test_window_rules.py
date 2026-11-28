"""Decision windows (ADR-0035, `domain/windows.py`): a month is the UTC calendar month of
the event time, a date given alone is midnight UTC of its day, and a rolling window is
the 30 days up to the pair's newest event, both ends inclusive. From slice 4.8, a window
with no version waits until it is ready (an opt-out never waits) and is decided at its
cutoff, counted from receipt."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest
from hypothesis import given
from hypothesis import strategies as st

from intentguard.domain.fusion import CHANNELS
from intentguard.domain.windows import (
    CUTOFF_HOURS_DEFAULT,
    CUTOFF_HOURS_MAX,
    DEFAULT_WINDOW,
    EARLIEST_EVENT,
    MIN_CHANNELS_DEFAULT,
    MIN_CHANNELS_MAX,
    MONTHLY,
    PER_COMMUNICATION,
    ROLLING_30D,
    cutoff_hours_problem,
    cutoff_of,
    decided_by,
    holds_receipt,
    is_ready,
    is_windowed,
    min_channels_problem,
    month_of,
    monthly_window,
    receipt_window,
    rolling_window,
    window_for,
)

IST = timezone(timedelta(hours=5, minutes=30))
NEW_YORK_WINTER = timezone(timedelta(hours=-5))


def test_a_month_runs_from_its_first_instant_to_the_next_months() -> None:
    window = monthly_window(datetime(2026, 11, 22, 9, 30, tzinfo=UTC))

    assert window.id == "2026-11"
    assert window.start == datetime(2026, 11, 1, tzinfo=UTC)
    assert window.end == datetime(2026, 12, 1, tzinfo=UTC)
    assert not window.end_inclusive
    assert window.contains(window.start)
    assert not window.contains(window.end)
    assert window.contains(window.end - timedelta(microseconds=1))


def test_december_ends_at_the_next_new_year() -> None:
    window = monthly_window(datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC))

    assert (window.id, window.end) == ("2026-12", datetime(2027, 1, 1, tzinfo=UTC))


@pytest.mark.parametrize(
    ("at", "month"),
    [
        # 23:30 in New York on 31 October is 04:30 UTC on 1 November.
        (datetime(2026, 10, 31, 23, 30, tzinfo=NEW_YORK_WINTER), "2026-11"),
        # 02:00 in India on 1 November is 20:30 UTC on 31 October.
        (datetime(2026, 11, 1, 2, 0, tzinfo=IST), "2026-10"),
        (datetime(2026, 11, 1, 0, 0, tzinfo=UTC), "2026-11"),
        (datetime(2026, 10, 31, 23, 59, 59, 999999, tzinfo=UTC), "2026-10"),
    ],
)
def test_month_boundaries_are_utc(at: datetime, month: str) -> None:
    assert monthly_window(at).id == month


@pytest.mark.parametrize("day", [1, 15, 30])
def test_a_date_given_alone_falls_in_its_own_month(day: int) -> None:
    """Ingest stores a date without a time as midnight UTC of that day."""
    assert monthly_window(datetime(2026, 9, day, tzinfo=UTC)).id == "2026-09"


def test_a_rolling_window_holds_the_30_days_up_to_the_newest_event() -> None:
    newest = datetime(2026, 11, 22, 12, 0, tzinfo=IST)
    window = rolling_window(newest)

    assert window.id == ROLLING_30D and window.end_inclusive
    assert window.end == newest.astimezone(UTC)
    assert window.start == window.end - timedelta(days=30)
    assert window.contains(window.start) and window.contains(window.end)
    assert not window.contains(window.start - timedelta(microseconds=1))
    assert not window.contains(window.end + timedelta(microseconds=1))


def test_the_rolling_window_follows_the_pair_not_the_clock() -> None:
    """Anchored on the newest event: the same communications give the same window."""
    event = datetime(2026, 1, 10, tzinfo=UTC)
    newest = datetime(2026, 2, 1, tzinfo=UTC)

    assert window_for(ROLLING_30D, event, newest) == window_for(ROLLING_30D, event, newest)
    assert window_for(ROLLING_30D, event, newest).start == datetime(2026, 1, 2, tzinfo=UTC)
    with pytest.raises(ValueError, match="newest event"):
        window_for(ROLLING_30D, newest, event)


def test_a_monthly_window_ignores_the_newest_event() -> None:
    event = datetime(2026, 3, 3, tzinfo=UTC)

    assert window_for(MONTHLY, event, datetime(2026, 6, 1, tzinfo=UTC)).id == "2026-03"


def test_a_per_communication_campaign_has_no_window_but_default() -> None:
    assert not is_windowed(PER_COMMUNICATION)
    assert is_windowed(MONTHLY) and is_windowed(ROLLING_30D)
    at = datetime(2026, 3, 3, tzinfo=UTC)
    with pytest.raises(ValueError, match="default"):
        window_for(PER_COMMUNICATION, at, at)
    with pytest.raises(ValueError, match="unknown window policy"):
        is_windowed("weekly")


def test_a_naive_time_has_no_month() -> None:
    with pytest.raises(ValueError, match="naive"):
        monthly_window(datetime(2026, 3, 3))
    with pytest.raises(ValueError, match="naive"):
        rolling_window(datetime(2026, 3, 3))


instants = st.datetimes(
    min_value=datetime(2000, 1, 1), max_value=datetime(2100, 1, 1), timezones=st.just(UTC)
)


@given(at=instants)
def test_every_instant_is_in_exactly_its_month(at: datetime) -> None:
    window = monthly_window(at)

    assert window.contains(at)
    assert not monthly_window(window.start - timedelta(microseconds=1)).contains(at)
    assert monthly_window(window.end).id != window.id
    assert window.id == at.strftime("%Y-%m")


@given(newest=instants, back=st.timedeltas(min_value=timedelta(0), max_value=timedelta(days=60)))
def test_a_rolling_window_holds_what_is_at_most_30_days_older(
    newest: datetime, back: timedelta
) -> None:
    assert rolling_window(newest).contains(newest - back) is (back <= timedelta(days=30))


@pytest.mark.parametrize(
    "at",
    [
        datetime.min.replace(tzinfo=UTC),
        datetime(1, 1, 10, tzinfo=UTC),
        datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=5))),  # before year 1 in UTC
        datetime.max.replace(tzinfo=UTC),
        datetime(9999, 12, 31, 23, tzinfo=timezone(timedelta(hours=-5))),  # past 9999 in UTC
    ],
)
def test_no_datetime_overflows_a_window(at: datetime) -> None:
    """Ingest refuses events before 1990, and a window never fails on any instant a
    datetime holds: its bounds are clamped, so no event time can fail its job."""
    month, rolling = monthly_window(at), rolling_window(at)

    assert month.start <= month.end and rolling.start <= rolling.end
    assert rolling.end - rolling.start <= timedelta(days=30)
    assert datetime(1990, 1, 1, tzinfo=UTC) == EARLIEST_EVENT


def test_a_month_is_found_again_from_its_id() -> None:
    assert month_of("2026-11") == monthly_window(datetime(2026, 11, 30, tzinfo=UTC))
    for bad in ("rolling_30d", "2026-1", "26-11", "2026-xx", "default"):
        with pytest.raises(ValueError, match="not a month"):
            month_of(bad)


def test_an_opt_out_is_effective_on_receipt() -> None:
    """ADR-0035: an opt-out received in a month belongs to that month too; a rolling
    window holds one received at or after its start, however old its event."""
    received = datetime(2026, 11, 22, 10, tzinfo=UTC)

    assert receipt_window(MONTHLY, received) == monthly_window(received)
    assert receipt_window(ROLLING_30D, received) is None
    rolling = rolling_window(datetime(2026, 11, 20, tzinfo=UTC))
    assert holds_receipt(rolling, received)  # after the window's newest event: the present
    assert not holds_receipt(rolling, rolling.start - timedelta(microseconds=1))
    november = monthly_window(received)
    assert holds_receipt(november, received)
    assert not holds_receipt(monthly_window(datetime(2026, 10, 5, tzinfo=UTC)), received)


def test_the_default_window_is_one_constant() -> None:
    from intentguard.decisions.models import Decision

    assert Decision._meta.get_field("window_id").default == DEFAULT_WINDOW


# ---- readiness and cutoff (slice 4.8) ------------------------------------------------------


def test_the_default_readiness_decides_at_the_first_assessment() -> None:
    """As before 4.8: any assessment, a bare reply's included, decides the window."""
    assert is_ready(counted=1, heard=1, opt_out=False, min_channels=MIN_CHANNELS_DEFAULT)
    assert is_ready(counted=0, heard=1, opt_out=False, min_channels=MIN_CHANNELS_DEFAULT)
    assert not is_ready(counted=0, heard=0, opt_out=False, min_channels=MIN_CHANNELS_DEFAULT)


@pytest.mark.parametrize("min_channels", [2, 3, 4])
def test_a_window_is_ready_with_as_many_counted_channels_as_the_policy_needs(
    min_channels: int,
) -> None:
    assert not is_ready(
        counted=min_channels - 1, heard=min_channels - 1, opt_out=False, min_channels=min_channels
    )
    assert is_ready(
        counted=min_channels, heard=min_channels, opt_out=False, min_channels=min_channels
    )
    assert is_ready(counted=4, heard=4, opt_out=False, min_channels=min_channels)


@pytest.mark.parametrize("min_channels", [2, 3, 4])
def test_a_channel_heard_without_an_input_that_counts_never_releases_a_wait(
    min_channels: int,
) -> None:
    """A bare reply, an inactive model's score or a channel weighed 0 is heard and not
    counted: a "thanks" on a second channel does not release a wait for two."""
    assert not is_ready(counted=min_channels - 1, heard=4, opt_out=False, min_channels=min_channels)


@given(counted=st.integers(0, 4), extra=st.integers(0, 4), min_channels=st.integers(1, 4))
def test_an_opt_out_never_waits(counted: int, extra: int, min_channels: int) -> None:
    """Rule 1 comes before readiness: whatever the policy needs, an opt-out decides now."""
    heard = min(counted + extra, 4)
    assert is_ready(
        counted=min(counted, heard), heard=heard, opt_out=True, min_channels=min_channels
    )


def test_readiness_refuses_what_cannot_be() -> None:
    with pytest.raises(ValueError, match="waits"):
        is_ready(counted=-1, heard=0, opt_out=False, min_channels=1)
    with pytest.raises(ValueError, match="waits"):
        is_ready(counted=2, heard=1, opt_out=False, min_channels=1)
    with pytest.raises(ValueError, match="waits"):
        is_ready(counted=1, heard=1, opt_out=False, min_channels=0)


def test_the_cutoff_counts_hours_from_the_first_receipt() -> None:
    received = datetime(2026, 11, 22, 23, 30, tzinfo=IST)

    assert cutoff_of(received, CUTOFF_HOURS_DEFAULT) == received + timedelta(hours=72)
    assert cutoff_of(received, 1).tzinfo is not None
    with pytest.raises(ValueError, match="hour or more"):
        cutoff_of(received, 0)
    with pytest.raises(ValueError, match="naive"):
        cutoff_of(datetime(2026, 11, 22, 9), 72)


def test_no_cutoff_overflows() -> None:
    last = datetime.max.replace(tzinfo=UTC)
    assert cutoff_of(last - timedelta(hours=1), CUTOFF_HOURS_MAX) == last


def test_a_month_with_a_version_never_waits_again() -> None:
    november = monthly_window(datetime(2026, 11, 5, tzinfo=UTC))
    assert decided_by(november, november.end)
    assert decided_by(november, None)


def test_the_rolling_series_waits_again_after_30_silent_days() -> None:
    """The series is decided while its current version's window reaches into the new
    one: the newest event that version read is at or after the new window's start."""
    window = rolling_window(datetime(2026, 11, 30, 9, tzinfo=UTC))

    assert decided_by(window, window.start)
    assert decided_by(window, window.end)
    assert not decided_by(window, window.start - timedelta(microseconds=1))
    assert not decided_by(window, None)


def test_the_readiness_bounds_are_the_policys() -> None:
    assert len(CHANNELS) == MIN_CHANNELS_MAX
    assert [min_channels_problem(n) for n in (1, 4)] == ["", ""]
    assert all(min_channels_problem(n) for n in (0, 5, True, 1.5, "2"))
    assert [cutoff_hours_problem(h) for h in (1, 72, CUTOFF_HOURS_MAX)] == ["", "", ""]
    assert all(cutoff_hours_problem(h) for h in (0, CUTOFF_HOURS_MAX + 1, False, 2.0))

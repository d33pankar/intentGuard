"""The contact rules (ADR-0020) as pure functions: which outcomes count as contact,
what a submitted record must carry, when two records are the same event, and the
metrics a history yields."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from intentguard.domain.contacts import (
    EVENT_ID_PATTERN,
    FUTURE_TOLERANCE,
    MAX_DURATION_SECONDS,
    MIN_OCCURRED_AT,
    SUCCESSFUL_OUTCOMES,
    AttemptEvent,
    AttemptFacts,
    ContactChannel,
    ContactMetrics,
    ContactOutcome,
    ContactRecord,
    fact_differences,
    is_successful,
    parse_occurred_at,
    record_problems,
    same_event,
    summarize,
)
from intentguard.domain.problems import Problem

NOW = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
T = [NOW - timedelta(hours=h) for h in range(10, 0, -1)]  # t1 < t2 < …


def _record(**overrides: object) -> ContactRecord:
    fields: dict[str, object] = {
        "event_id": "crm-1",
        "occurred_at": "2026-11-01T11:00:00+00:00",
        "channel": "call",
        "outcome": "connected",
        "phone": "+91 98765 43210",
        "product_code": "gold-card",
    }
    fields.update(overrides)
    return ContactRecord(**fields)  # type: ignore[arg-type]


def test_only_a_two_way_exchange_counts_as_contact() -> None:
    assert frozenset({ContactOutcome.CONNECTED}) == SUCCESSFUL_OUTCOMES
    assert is_successful("connected") is True
    for outcome in ContactOutcome:
        assert is_successful(outcome) is (outcome == ContactOutcome.CONNECTED)
    assert set(ContactChannel) == {"call", "email", "sms", "chat", "visit"}
    assert set(ContactOutcome) == {
        "connected",
        "no_answer",
        "busy",
        "declined",
        "voicemail",
        "unreachable",
        "wrong_number",
    }


def test_a_complete_record_has_no_problems() -> None:
    assert record_problems(_record(), now=NOW) == []
    assert record_problems(_record(phone=None, mid="MID-000001"), now=NOW) == []
    assert record_problems(_record(phone=None, email="a@example.com"), now=NOW) == []
    assert record_problems(_record(product_code=None, campaign_id=str(uuid.uuid4())), now=NOW) == []
    assert record_problems(_record(duration_seconds="120", agent_ref="agent-7"), now=NOW) == []


@given(event_id=st.from_regex(EVENT_ID_PATTERN, fullmatch=True))
@settings(max_examples=60)
def test_event_ids_matching_the_pattern_are_accepted(event_id: str) -> None:
    assert [p.field for p in record_problems(_record(event_id=event_id), now=NOW)] == []


@pytest.mark.parametrize(
    "event_id", ["", " x", "-abc", "é1", "a" * 129, "a b", "id/with/slash", "x\n"]
)
def test_event_ids_outside_the_pattern_are_refused(event_id: str) -> None:
    problems = record_problems(_record(event_id=event_id), now=NOW)
    assert [p.field for p in problems] == ["event_id"]


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        ("2026-11-01T11:00:00+00:00", True),
        ("2026-11-01T16:30:00+05:30", True),
        ("2026-11-01T11:00:00Z", True),
        (datetime(2026, 11, 1, 11, tzinfo=timezone(timedelta(hours=1))), True),
        ("2026-11-01T11:00:00", False),  # no offset: a dialer's local time is ambiguous
        ("2026-11-01", False),
        ("yesterday", False),
        ("", False),
        (None, False),
        (datetime(2026, 11, 1, 11), False),
    ],
)
def test_occurred_at_needs_an_explicit_offset(value: object, ok: bool) -> None:
    parsed = parse_occurred_at(value)
    assert (parsed is not None) is ok
    fields = [p.field for p in record_problems(_record(occurred_at=value), now=NOW)]
    assert fields == ([] if ok else ["occurred_at"])


def test_occurred_at_may_run_a_little_ahead_of_the_clock_but_not_more() -> None:
    soon = (NOW + FUTURE_TOLERANCE - timedelta(seconds=1)).isoformat()
    later = (NOW + FUTURE_TOLERANCE + timedelta(seconds=1)).isoformat()
    assert record_problems(_record(occurred_at=soon), now=NOW) == []
    assert record_problems(_record(occurred_at=later), now=NOW) == [
        Problem("occurred_at", "is in the future")
    ]


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"channel": "fax"}, "channel"),
        ({"outcome": "maybe"}, "outcome"),
        ({"duration_seconds": -1}, "duration_seconds"),
        ({"duration_seconds": MAX_DURATION_SECONDS + 1}, "duration_seconds"),
        ({"duration_seconds": "twelve"}, "duration_seconds"),
        ({"agent_ref": "a" * 65}, "agent_ref"),
        ({"full_name": "n" * 241}, "full_name"),
        ({"phone": None}, "phone"),  # no MID, phone or email
        ({"product_code": None}, "product_code"),  # no product and no campaign
        ({"phone": "+" + "9" * 64}, "phone"),
        ({"email": "e" * 310 + "@example.com"}, "email"),
        ({"mid": "M" * 33}, "mid"),
        ({"product_code": "c" * 65}, "product_code"),
        ({"campaign_id": "x" * 37}, "campaign_id"),
        ({"agent_ref": "a\x00b"}, "agent_ref"),
        ({"full_name": "Asha\x00"}, "full_name"),
        ({"phone": "+91 98765 43210\x1f"}, "phone"),
        ({"email": "a@b.co\x00"}, "email"),
        ({"mid": "MID-\x00001"}, "mid"),
        ({"product_code": "gold\x00card"}, "product_code"),
        ({"occurred_at": "0001-01-01T00:00:00+14:00"}, "occurred_at"),
        ({"occurred_at": "1969-12-31T23:59:59+00:00"}, "occurred_at"),
    ],
)
def test_each_field_has_its_rule(overrides: dict[str, object], field: str) -> None:
    assert [p.field for p in record_problems(_record(**overrides), now=NOW)] == [field]


def test_the_oldest_accepted_instant_is_the_epoch() -> None:
    assert record_problems(_record(occurred_at=MIN_OCCURRED_AT.isoformat()), now=NOW) == []
    assert record_problems(_record(occurred_at="1970-01-01T05:30:00+05:30"), now=NOW) == []


def test_problems_accumulate_so_a_row_is_reported_once() -> None:
    problems = record_problems(
        _record(event_id="", occurred_at="noon", channel="fax", outcome="maybe"), now=NOW
    )
    assert [p.field for p in problems] == ["event_id", "occurred_at", "channel", "outcome"]


def test_same_event_compares_the_resolved_facts() -> None:
    customer, campaign = uuid.uuid4(), uuid.uuid4()
    stored = AttemptFacts(customer, campaign, "call", "connected", T[0], 120, "agent-7")
    assert same_event(stored, stored)
    # The same instant written in another offset is the same event.
    shifted = T[0].astimezone(timezone(timedelta(hours=5, minutes=30)))
    assert same_event(
        stored, AttemptFacts(customer, campaign, "call", "connected", shifted, 120, "agent-7")
    )
    for change in (
        {"customer_id": uuid.uuid4()},
        {"campaign_id": uuid.uuid4()},
        {"channel": "sms"},
        {"outcome": "no_answer"},
        {"occurred_at": T[1]},
        {"duration_seconds": None},
        {"agent_ref": ""},
    ):
        fields = {
            "customer_id": customer,
            "campaign_id": campaign,
            "channel": "call",
            "outcome": "connected",
            "occurred_at": T[0],
            "duration_seconds": 120,
            "agent_ref": "agent-7",
        }
        fields.update(change)
        changed = AttemptFacts(**fields)  # type: ignore[arg-type]
        assert not same_event(stored, changed), change
        assert fact_differences(stored, changed) == tuple(change)


HISTORY = [
    AttemptEvent("e1", "no_answer", T[0]),
    AttemptEvent("e2", "declined", T[1]),
    AttemptEvent("e3", "connected", T[2]),
    AttemptEvent("e4", "busy", T[3]),
    AttemptEvent("e5", "connected", T[4]),
    AttemptEvent("e6", "voicemail", T[5]),
]


def test_summarize_counts_failures_and_moves_contact_on_connected_attempts_only() -> None:
    assert summarize(HISTORY) == ContactMetrics(
        attempts_total=6,
        attempts_successful=2,
        attempts_failed=4,
        first_contacted_at=T[2],
        last_contacted_at=T[4],
        last_attempt_at=T[5],
        last_outcome="voicemail",
    )


def test_summarize_of_failures_only_has_no_contact_and_of_nothing_has_nothing() -> None:
    failed = [a for a in HISTORY if not is_successful(a.outcome)]
    metrics = summarize(failed)
    assert (metrics.attempts_total, metrics.attempts_successful, metrics.attempts_failed) == (
        4,
        0,
        4,
    )
    assert metrics.first_contacted_at is None and metrics.last_contacted_at is None
    assert metrics.last_attempt_at == T[5] and metrics.last_outcome == "voicemail"
    assert summarize([]) == ContactMetrics(0, 0, 0, None, None, None, None)


@given(order=st.permutations(HISTORY), copies=st.integers(min_value=1, max_value=3))
@settings(max_examples=40)
def test_summarize_is_unchanged_by_order_and_by_replayed_events(
    order: list[AttemptEvent], copies: int
) -> None:
    assert summarize(order * copies) == summarize(HISTORY)

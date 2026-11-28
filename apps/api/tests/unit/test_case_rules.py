"""Cases as pure rules (slice 4.9, `domain.cases`): a case's key reads back to the
customer, campaign and window it names, a case's window is one its campaign has, and a
case's scenario is `wts-multichannel`'s."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from intentguard.domain.annotation import ItemKind, reading_problems
from intentguard.domain.cases import (
    CaseKeyError,
    case_key,
    case_window,
    stored_window,
    texts_digest,
)
from intentguard.domain.windows import month_of, monthly_window, rolling_window

instants = st.datetimes(
    min_value=datetime(1990, 1, 1), max_value=datetime(9999, 11, 30), timezones=st.just(UTC)
).map(lambda at: at.replace(microsecond=0))


@given(customer=st.uuids(), campaign=st.uuids(), at=instants)
def test_a_cases_key_names_its_customer_campaign_and_window(
    customer: uuid.UUID, campaign: uuid.UUID, at: datetime
) -> None:
    month = monthly_window(at)

    key = case_key(customer, campaign, month.id, month.end)
    rolling = case_key(customer, campaign, "rolling_30d", at)

    assert key == f"{customer}/{campaign}/{month.id}"
    assert rolling == f"{customer}/{campaign}/{at.strftime('%Y%m%dT%H%M%SZ')}"
    assert max(len(key), len(rolling)) <= 90


def test_keys_that_name_no_case_are_refused() -> None:
    customer, campaign = uuid.uuid4(), uuid.uuid4()
    with pytest.raises(CaseKeyError):
        case_key(customer, campaign, "default", None)
    with pytest.raises(CaseKeyError):
        case_key(customer, campaign, "rolling_30d", None)


texts = st.lists(
    st.tuples(st.sampled_from(["call", "email", "form"]), instants, st.none() | st.text()),
    max_size=5,
)


@given(shown=texts)
def test_the_digest_changes_with_any_text_added_purged_or_reordered(
    shown: list[tuple[str, datetime, str | None]],
) -> None:
    digest = texts_digest(shown)

    assert len(digest) == 64 and digest == texts_digest(list(shown))
    added = [*shown, ("email", datetime(2026, 10, 1, tzinfo=UTC), "one more")]
    assert texts_digest(added) != digest
    if shown and shown[0][2] is not None:
        purged = [(shown[0][0], shown[0][1], None), *shown[1:]]
        assert texts_digest(purged) != digest
    if len(set(shown)) > 1:
        assert texts_digest(list(reversed(shown))) != digest or shown == shown[::-1]


def test_a_cases_window_is_one_its_campaign_has() -> None:
    october = month_of("2026-10")
    end = datetime(2026, 10, 20, 9, tzinfo=UTC)

    assert case_window("monthly", "2026-10", None) == october
    assert case_window("monthly", "2026-10", october.end) == october
    assert case_window("rolling_30d", "rolling_30d", end) == rolling_window(end)
    assert stored_window("rolling_30d", end - timedelta(days=30), end).contains(end)
    assert not stored_window("2026-10", october.start, october.end).contains(october.end)
    for policy, window_id, at in (
        ("monthly", "2026-13", None),
        ("monthly", "rolling_30d", None),
        ("monthly", "2026-10", end),
        ("rolling_30d", "2026-10", end),
        ("rolling_30d", "rolling_30d", None),
        ("per_communication", "default", None),
    ):
        with pytest.raises(CaseKeyError):
            case_window(policy, window_id, at)


def test_a_cases_scenario_is_the_multichannel_sets() -> None:
    def fields(kind: str, scenario: str) -> list[str]:
        problems = reading_problems(
            label="UNCERTAIN", scenario=scenario, style="", note="", kind=kind
        )
        return [problem.field for problem in problems]

    assert fields(ItemKind.CASE, "commit_and_refuse") == []
    assert fields(ItemKind.CASE, "not_now") == ["scenario"]
    assert fields(ItemKind.COMMUNICATION, "not_now") == []
    assert fields(ItemKind.COMMUNICATION, "commit_and_refuse") == ["scenario"]

"""The pure rules of shadow scoring (ADR-0032): a sample is stable, grows with its
percentage, takes about its share, and is the rule's own; the names a job and its
evidence text go by."""

from __future__ import annotations

import uuid

import pytest
from hypothesis import given
from hypothesis import strategies as st

from intentguard.domain.shadow import (
    CONTINUE,
    REVIEW,
    SAMPLE_MAX,
    SAMPLE_MIN,
    STOP,
    TRANSITIONS,
    evidence_key,
    job_key,
    outcome_of,
    samples_in,
)

ids = st.uuids(version=4)
percents = st.integers(min_value=SAMPLE_MIN, max_value=SAMPLE_MAX)


@given(ids, ids, percents)
def test_a_sample_answers_the_same_every_time(
    communication: uuid.UUID, rule: uuid.UUID, percent: int
) -> None:
    assert samples_in(communication, rule, percent) == samples_in(communication, rule, percent)


@given(ids, ids, st.integers(min_value=SAMPLE_MIN, max_value=SAMPLE_MAX - 1))
def test_a_larger_sample_keeps_every_communication_a_smaller_one_took(
    communication: uuid.UUID, rule: uuid.UUID, percent: int
) -> None:
    if samples_in(communication, rule, percent):
        assert samples_in(communication, rule, percent + 1)


@given(ids, ids)
def test_a_full_sample_takes_everything(communication: uuid.UUID, rule: uuid.UUID) -> None:
    assert samples_in(communication, rule, SAMPLE_MAX)


def test_a_sample_takes_about_its_share_and_two_rules_sample_apart() -> None:
    rule, other = uuid.uuid7(), uuid.uuid7()
    communications = [uuid.uuid7() for _ in range(4000)]
    taken = {c for c in communications if samples_in(c, rule, 25)}
    assert 0.21 < len(taken) / len(communications) < 0.29
    other_taken = {c for c in communications if samples_in(c, other, 25)}
    # Independent samples overlap by about a quarter of a quarter, not wholly.
    assert 0.03 < len(taken & other_taken) / len(communications) < 0.10


@pytest.mark.parametrize("percent", [0, 101, -5])
def test_a_sample_is_a_percentage(percent: int) -> None:
    with pytest.raises(ValueError, match="percent"):
        samples_in(uuid.uuid7(), uuid.uuid7(), percent)


def test_the_names_of_a_job_and_its_evidence_text() -> None:
    communication, model, row = uuid.uuid7(), uuid.uuid7(), uuid.uuid7()
    assert job_key(communication, model) == f"shadow:{communication}:{model}"
    assert evidence_key(row) == f"shadow:{row}"
    assert evidence_key(row) != str(row)  # never an assessment's key


def test_an_outcome_and_the_order_of_changes() -> None:
    assert outcome_of(in_review=True, to_stop=None) == REVIEW
    assert outcome_of(in_review=False, to_stop=True) == STOP
    assert outcome_of(in_review=False, to_stop=False) == CONTINUE
    assert TRANSITIONS[0] == (CONTINUE, STOP)  # the costly one first
    assert len(set(TRANSITIONS)) == 6 and all(before != after for before, after in TRANSITIONS)

"""The demo credit-card calls (`intentguard/cli/demo/credit_cards.jsonl`) follow the
benchmark's annotation contract, so a seeded app shows every outcome for the
reasons its labels give. Framework-free: no database, no Django."""

from collections import Counter

import phonenumbers
import pytest

from intentguard.cli.demo.credit_cards import (
    MAX_DAYS_AGO,
    PRODUCTS,
    SCENARIOS,
    DemoCall,
    customers_of,
    demo_phone,
    load_calls,
    oldest_first,
)
from intentguard.domain.identity import normalize_phone
from intentguard.domain.labels import Label
from intentguard.domain.signals import bare_response_detected, opt_out_detected
from intentguard.domain.speakers import Scope, Speaker
from intentguard.scoring.pipeline import prepare

CALLS = load_calls()


def test_six_cards_seven_calls_each_for_36_customers() -> None:
    assert len(CALLS) == 42
    assert Counter(c.product_code for c in CALLS) == dict.fromkeys(PRODUCTS, 7)
    assert len(customers_of(CALLS)) == 36


def test_ids_are_unique_interaction_refs() -> None:
    ids = [c.id for c in CALLS]
    assert len(set(ids)) == len(ids)
    # A rerun finds stored calls by these, so each must be stored as it is written.
    assert all(ref and ref == ref.strip() for ref in ids)


def test_codes_scenarios_labels_and_days_are_known() -> None:
    labels = {label.value for label in Label}
    for call in CALLS:
        assert call.product_code in PRODUCTS, call.id
        assert call.scenario in SCENARIOS, call.id
        assert call.expected in labels, call.id
        assert type(call.days_ago) is int and 0 <= call.days_ago <= MAX_DAYS_AGO, call.id
    assert {c.expected for c in CALLS} == labels  # every outcome shows up
    assert {c.scenario for c in CALLS} == SCENARIOS


def test_a_customer_key_always_names_the_same_person() -> None:
    people: dict[str, tuple[str, str | None]] = {}
    for call in CALLS:
        person = (call.customer_name, call.email)
        assert people.setdefault(call.customer_key, person) == person, call.id
    emails = [email for _, email in people.values() if email is not None]
    # One email per customer: identity resolution never sees a conflict.
    assert len(set(emails)) == len(emails)
    assert all(email.endswith("@example.com") for email in emails)  # reserved, never delivered


def test_every_call_has_a_customer_turn() -> None:
    for call in CALLS:
        prepared = prepare(call.text)
        assert prepared.scope == Scope.CUSTOMER, call.id
        assert any(t.speaker == Speaker.CUSTOMER for t in prepared.turns), call.id


@pytest.mark.parametrize("call", CALLS, ids=lambda call: call.id)
def test_the_guards_fire_exactly_on_their_scenarios(call: DemoCall) -> None:
    """The guards read the customer's turns (`domain.speakers.scoped_text`), prepared
    by the same `pipeline.prepare` the worker runs: opt-outs must be decided by
    the rule and thin replies must abstain, never the model, and no other call
    may trip either guard."""
    scoped = prepare(call.text).scoped
    assert opt_out_detected(scoped) is (call.scenario == "opt_out")
    assert bare_response_detected(scoped) is (call.scenario == "thin_reply")


def test_each_customer_gets_a_unique_indian_number_that_is_nobodys() -> None:
    """Possible, so the identity rules accept it (they ask for no more); never
    valid, so it is in no range assigned to a subscriber and can't be a real
    person's number."""
    phones = [customer.phone for customer in customers_of(CALLS)]
    assert len(set(phones)) == len(phones)
    for phone in phones:
        number = phonenumbers.parse(phone)
        assert phonenumbers.region_code_for_number(number) == "IN", phone
        assert phonenumbers.is_possible_number(number), phone
        assert not phonenumbers.is_valid_number(number), phone
        assert normalize_phone(phone, region="IN") == phonenumbers.format_number(
            number, phonenumbers.PhoneNumberFormat.E164
        )


def test_phone_numbers_are_derived_from_the_key_alone() -> None:
    # Pinned: a rerun against an existing database must find the same customers.
    assert demo_phone("a-rohan-malhotra") == "+91 5048 372 322"
    first = customers_of(CALLS)[0]
    assert (first.key, first.name, first.email) == (
        "a-rohan-malhotra",
        "Rohan Malhotra",
        "rohan.malhotra@example.com",
    )
    assert first.phone == demo_phone(first.key)


def test_calls_are_seeded_oldest_first_so_follow_ups_come_later() -> None:
    ordered = oldest_first(CALLS)
    assert sorted(c.id for c in ordered) == sorted(c.id for c in CALLS)
    assert [c.days_ago for c in ordered] == sorted((c.days_ago for c in CALLS), reverse=True)
    # A customer's calls about one card fall on different days, so their
    # decision versions are numbered in the order the story happened.
    for key in {(c.customer_key, c.product_code) for c in CALLS}:
        days = [c.days_ago for c in CALLS if (c.customer_key, c.product_code) == key]
        assert len(set(days)) == len(days), key

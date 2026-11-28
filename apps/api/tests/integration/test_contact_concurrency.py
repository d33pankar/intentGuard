"""Concurrent imports (ADR-0020): two requests that both see the same events as new
store each once, and two that both see the same phone first create one customer;
neither ever answers 500."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from intentguard.catalog.models import Product
from intentguard.contacts import selectors as contact_selectors
from intentguard.contacts.models import ContactAttempt
from intentguard.customers import selectors as customer_selectors
from intentguard.customers.models import Customer
from intentguard.customers.services import CustomerRef, resolve_many
from intentguard.orgs.models import Membership, Organization
from support.contacts import import_file, row

if TYPE_CHECKING:
    from conftest import Race

pytestmark = pytest.mark.django_db(transaction=True)

PHONES = ["+91 98765 41001", "+91 98765 41002"]


def _owner(owner: Membership) -> Membership:
    """The owner, read again on the calling thread's own connection."""
    return Membership.objects.select_related("org", "user").get(pk=owner.pk)


def test_two_imports_of_the_same_new_events_store_each_once(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch, race: Race
) -> None:
    rows = [row("race-1", phone=PHONES[0], outcome="connected"), row("race-2", phone=PHONES[1])]
    stored_events = contact_selectors.stored_events

    def read_once_both_have_started(org: Organization, event_ids: list[str]) -> object:
        race.hold()  # both pass the replay lookup before either writes
        return stored_events(org, event_ids)

    monkeypatch.setattr(contact_selectors, "stored_events", read_once_both_have_started)

    outcomes = race.run(
        lambda: import_file(_owner(owner), rows), lambda: import_file(_owner(owner), rows)
    )

    for outcome in outcomes:
        assert not isinstance(outcome, BaseException), outcome
    reports = outcomes
    assert sum(r.created for r in reports) == 2  # type: ignore[attr-defined]
    assert sum(r.duplicates for r in reports) == 2  # type: ignore[attr-defined]
    assert ContactAttempt.objects.filter(org=owner.org).count() == 2
    assert Customer.objects.filter(org=owner.org).count() == 2
    assert sorted(Customer.objects.values_list("mid", flat=True)) == ["MID-000001", "MID-000002"]


def test_two_batches_seeing_the_same_phone_first_create_one_customer(
    owner: Membership, monkeypatch: pytest.MonkeyPatch, race: Race
) -> None:
    owner_index = customer_selectors.owner_index

    def read_then_wait(org: Organization, **kinds: object) -> object:
        index = owner_index(org, **kinds)  # type: ignore[arg-type]
        race.hold()  # both looked the phone up and found nobody
        return index

    monkeypatch.setattr(customer_selectors, "owner_index", read_then_wait)
    refs = [CustomerRef(phone=PHONES[0], full_name="Asha")]

    outcomes = race.run(
        lambda: resolve_many(actor=_owner(owner), refs=refs, source="contact_attempt"),
        lambda: resolve_many(actor=_owner(owner), refs=refs, source="contact_attempt"),
    )

    for outcome in outcomes:
        assert not isinstance(outcome, BaseException), outcome
    statuses = sorted(batch[0].status for batch in outcomes)  # type: ignore[index]
    assert statuses == ["matched", "new"]
    [customer] = Customer.objects.filter(org=owner.org)
    assert customer.mid == "MID-000001"
    owner.org.refresh_from_db()
    assert owner.org.mid_sequence == 1  # the loser's block rolled back with its insert

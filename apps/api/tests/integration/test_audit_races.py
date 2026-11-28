"""Overlapping writes leave a true trail (ADR-0016).

Each service reads the row it changes under a row lock, inside its transaction, and
computes the event's change set from that read. So a second write that waited for the
first records what it changed against what the first left: a second identical update
records nothing, and two revokes of one key record one revoke. Each test holds the
first call right before it records its event, with its row lock held, and starts the
second call meanwhile.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest

from intentguard.audit.models import AuditEvent
from intentguard.catalog import services as catalog_services
from intentguard.catalog.models import Campaign, Product
from intentguard.customers import services as customer_services
from intentguard.customers.models import Customer
from intentguard.customers.services import resolve_customer
from intentguard.orgs import services as org_services
from intentguard.orgs.models import ApiKey, Membership

if TYPE_CHECKING:
    from conftest import Race

pytestmark = pytest.mark.django_db(transaction=True)


def _hold_before_recording(monkeypatch: pytest.MonkeyPatch, race: Race, module: object) -> None:
    record = module.record  # type: ignore[attr-defined]

    def hold_then_record(**fields: object) -> object:
        race.hold()
        return record(**fields)

    monkeypatch.setattr(module, "record", hold_then_record)


def _owner(owner: Membership) -> Membership:
    """The owner, read again on the calling thread's own connection."""
    return Membership.objects.select_related("org", "user").get(pk=owner.pk)


def _events(action: str) -> list[AuditEvent]:
    return list(AuditEvent.objects.filter(action=action).order_by("created_at", "id"))


def _run(race: Race, *calls: Callable[[], object]) -> list[object]:
    outcomes = race.run(*calls, in_turn=True)
    for outcome in outcomes:
        assert not isinstance(outcome, BaseException), outcome
    assert race.lock_waits == 1  # the second call waited for the first one's row lock
    return outcomes


def test_two_revokes_of_one_key_record_one_revoke(
    owner: Membership, monkeypatch: pytest.MonkeyPatch, race: Race
) -> None:
    key = org_services.create_api_key(actor=owner, name="crm", scopes=[]).api_key
    _hold_before_recording(monkeypatch, race, org_services)

    def revoke() -> object:
        return org_services.revoke_api_key_for(actor=_owner(owner), api_key_id=key.pk)

    _run(race, revoke, revoke)

    assert len(_events("api_key.revoked")) == 1
    assert ApiKey.objects.get(pk=key.pk).revoked_at is not None


def test_a_rename_meeting_another_records_the_name_it_replaced(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch, race: Race
) -> None:
    _hold_before_recording(monkeypatch, race, catalog_services)

    def rename(name: str) -> Callable[[], object]:
        return lambda: catalog_services.update_product(
            actor=_owner(owner), product=Product.objects.get(pk=product.pk), name=name
        )

    _run(race, rename("Renamed by A"), rename("Renamed by B"))

    first, second = (event.changes["name"] for event in _events("product.updated"))
    assert first == {"before": "Gold Card", "after": "Renamed by A"}
    assert second == {"before": "Renamed by A", "after": "Renamed by B"}


def test_the_same_campaign_change_twice_records_once(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch, race: Race
) -> None:
    campaign = Campaign.objects.get(product=product, is_default=True)
    _hold_before_recording(monkeypatch, race, catalog_services)

    def pause() -> object:
        return catalog_services.update_campaign(
            actor=_owner(owner), campaign=Campaign.objects.get(pk=campaign.pk), status="paused"
        )

    _run(race, pause, pause)

    assert [event.changes for event in _events("campaign.updated")] == [
        {"status": {"before": "active", "after": "paused"}}
    ]


def test_the_same_organization_change_twice_records_once(
    owner: Membership, monkeypatch: pytest.MonkeyPatch, race: Race
) -> None:
    _hold_before_recording(monkeypatch, race, org_services)

    def rename() -> object:
        return org_services.update_organization(membership=_owner(owner), name="Beta")

    _run(race, rename, rename)

    assert [event.changes for event in _events("org.updated")] == [
        {"name": {"before": "Acme", "after": "Beta"}}
    ]


def test_the_same_customer_change_twice_records_once(
    owner: Membership, monkeypatch: pytest.MonkeyPatch, race: Race
) -> None:
    customer = resolve_customer(actor=owner, phone="+91 98765 48888").customer
    _hold_before_recording(monkeypatch, race, customer_services)

    def rename() -> object:
        return customer_services.update_customer(
            actor=_owner(owner),
            customer=Customer.objects.get(pk=customer.pk),
            full_name="Asha Rao",
        )

    _run(race, rename, rename)

    assert [event.changes for event in _events("customer.updated")] == [
        {"full_name": {"changed": True}}
    ]


def test_a_policy_version_meeting_another_compares_with_its_true_predecessor(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch, race: Race
) -> None:
    campaign = Campaign.objects.get(product=product, is_default=True)
    _hold_before_recording(monkeypatch, race, catalog_services)

    def version(threshold: float) -> Callable[[], object]:
        return lambda: catalog_services.add_policy_version_for(
            actor=_owner(owner), campaign=Campaign.objects.get(pk=campaign.pk), threshold=threshold
        )

    _run(race, version(0.55), version(0.45))

    by_version = {
        event.context["version"]: event.changes for event in _events("policy.version_created")
    }
    assert by_version[2]["threshold"] == {"before": 0.5, "after": 0.55}
    assert by_version[3]["threshold"] == {"before": 0.55, "after": 0.45}

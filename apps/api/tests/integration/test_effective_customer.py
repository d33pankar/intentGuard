"""A merged customer's history stays where it was written, and its identity
resolves to the survivor (ADR-0017).

The effective customer is `COALESCE(merged_into_id, id)`. Identifier lookups,
ingest by MID, phone or email, and the list filters by MID all follow it;
`customers_list` hides merged customers, and their detail says where they went.
There is no merge service before slice 2.6, so the fixture redirects a customer
directly, as that service will.
"""

from __future__ import annotations

import pytest
from django.test import Client
from django.utils import timezone

from intentguard.catalog.models import Product
from intentguard.communications.models import Communication
from intentguard.communications.selectors import communications_of
from intentguard.communications.services import IngestRequest, ingest
from intentguard.core.errors import ConflictError, NotFoundError
from intentguard.customers.models import Customer
from intentguard.customers.selectors import (
    Identifiers,
    customer_or_404,
    customers_of,
    effective_customer,
    identify,
    merge_group_ids,
    owner_of_identifier,
)
from intentguard.customers.services import add_identifier, resolve_customer
from intentguard.decisions.models import CurrentDecision
from intentguard.decisions.selectors import decisions_of
from intentguard.decisions.services import process_communication
from intentguard.domain.identity import MatchOutcome
from intentguard.orgs.models import Membership

pytestmark = pytest.mark.django_db

SURVIVOR_PHONE, SURVIVOR_EMAIL = "+91 90000 00001", "asha@example.com"
MERGED_PHONE, MERGED_EMAIL = "+91 90000 00002", "asha.k@example.com"
INTERESTED = "Customer: Yes, I'm very interested! Please sign me up today."
NOT_INTERESTED = "Customer: No thanks, I'm not interested. Stop calling me."
LATER = "Customer: Call me back next quarter, maybe then."


@pytest.fixture
def pair(owner: Membership, product: Product) -> tuple[Customer, Customer]:
    """A survivor and a customer merged into it, each with a phone, an email and one
    scored call of its own."""
    survivor = resolve_customer(
        actor=owner, phone=SURVIVOR_PHONE, email=SURVIVOR_EMAIL, full_name="Asha"
    ).customer
    merged = resolve_customer(
        actor=owner, phone=MERGED_PHONE, email=MERGED_EMAIL, full_name="Asha K"
    ).customer
    for customer, text in ((survivor, INTERESTED), (merged, NOT_INTERESTED)):
        communication = ingest(
            actor=owner,
            request=IngestRequest(text=text, product_code="gold-card", mid=customer.mid),
        ).communication
        process_communication(communication.pk)
    Customer.objects.filter(pk=merged.pk).update(merged_into=survivor, merged_at=timezone.now())
    return survivor, Customer.objects.get(pk=merged.pk)


def test_identifiers_of_a_merged_customer_name_the_survivor(
    owner: Membership, pair: tuple[Customer, Customer]
) -> None:
    survivor, merged = pair
    org = owner.org

    assert owner_of_identifier(org, "phone", "+919000000002") == survivor
    assert owner_of_identifier(org, "email", MERGED_EMAIL) == survivor
    assert owner_of_identifier(org, "phone", "+919000000001") == survivor
    # The merged customer's phone with the survivor's email is one customer, not a conflict.
    identification = identify(org, Identifiers(phone="+919000000002", email=SURVIVOR_EMAIL))
    assert identification.outcome == MatchOutcome.MATCHED
    assert identification.customer == survivor and identification.owners == [survivor]
    resolution = resolve_customer(actor=owner, phone=MERGED_PHONE)
    assert resolution.status == "matched" and resolution.customer == survivor
    assert merged.merged_into_id == survivor.pk


def test_effective_customer_and_merge_group(
    owner: Membership, pair: tuple[Customer, Customer]
) -> None:
    survivor, merged = pair
    org = owner.org

    assert effective_customer(org, merged.mid) == survivor
    assert effective_customer(org, survivor.mid) == survivor
    with pytest.raises(NotFoundError):
        effective_customer(org, "MID-999999")
    assert set(merge_group_ids(merged)) == {survivor.pk, merged.pk}
    assert set(merge_group_ids(survivor)) == {survivor.pk, merged.pk}
    lone = resolve_customer(actor=owner, phone="+91 90000 00003").customer
    assert merge_group_ids(lone) == [lone.pk]


@pytest.mark.parametrize("named_by", ["mid", "phone", "email"])
def test_ingest_by_the_merged_customers_identity_attaches_to_the_survivor(
    owner: Membership, pair: tuple[Customer, Customer], named_by: str
) -> None:
    survivor, merged = pair
    identity = {"mid": merged.mid, "phone": MERGED_PHONE, "email": MERGED_EMAIL}[named_by]

    result = ingest(
        actor=owner,
        request=IngestRequest(text=LATER, product_code="gold-card", **{named_by: identity}),  # type: ignore[arg-type]
    )

    assert result.created and result.communication.customer_id == survivor.pk
    # Sent again, it is the same stored record (the derived key names the survivor).
    replay = ingest(
        actor=owner,
        request=IngestRequest(text=LATER, product_code="gold-card", **{named_by: identity}),  # type: ignore[arg-type]
    )
    assert not replay.created and replay.communication.pk == result.communication.pk


def test_list_filters_by_either_mid_cover_the_merge_group(
    owner: Membership, pair: tuple[Customer, Customer]
) -> None:
    survivor, merged = pair
    org = owner.org

    for mid in (survivor.mid, merged.mid):
        communications = communications_of(org, customer_mid=mid)
        assert {c.customer_id for c in communications} == {survivor.pk, merged.pk}, mid
        decisions = decisions_of(org, customer_mid=mid)
        assert {d.customer_id for d in decisions} == {survivor.pk, merged.pk}, mid
    assert not communications_of(org, customer_mid="MID-999999").exists()
    assert not decisions_of(org, customer_mid="MID-999999").exists()


def test_the_api_lists_hide_merged_customers_and_show_where_they_went(
    owner_client: Client, pair: tuple[Customer, Customer]
) -> None:
    survivor, merged = pair

    listed = owner_client.get("/api/v1/customers").json()["data"]["items"]
    assert [c["mid"] for c in listed] == [survivor.mid]
    assert owner_client.get("/api/v1/customers?q=Asha").json()["data"]["items"][0]["mid"] == (
        survivor.mid
    )
    assert [c.mid for c in customers_of(survivor.org)] == [survivor.mid]

    detail = owner_client.get(f"/api/v1/customers/{merged.mid}").json()["data"]
    assert detail["mid"] == merged.mid and detail["merged_into_mid"] == survivor.mid
    kept = owner_client.get(f"/api/v1/customers/{survivor.mid}").json()["data"]
    assert kept["merged_into_mid"] is None
    assert customer_or_404(survivor.org, merged.mid).merged_into_id == survivor.pk

    for mid in (survivor.mid, merged.mid):
        for path in ("communications", "decisions"):
            items = owner_client.get(f"/api/v1/{path}?customer={mid}").json()["data"]["items"]
            assert {i["customer"]["mid"] for i in items} == {survivor.mid, merged.mid}, (mid, path)


def test_a_call_scored_after_the_merge_stays_on_its_own_series(
    owner: Membership, product: Product
) -> None:
    """A communication ingested for a customer before it was merged keeps that customer:
    its decision joins the customer's own series and is current for the survivor."""
    survivor = resolve_customer(actor=owner, phone=SURVIVOR_PHONE).customer
    merged = resolve_customer(actor=owner, phone=MERGED_PHONE).customer
    pending = ingest(
        actor=owner, request=IngestRequest(text=LATER, product_code="gold-card", mid=merged.mid)
    ).communication
    earlier = ingest(
        actor=owner,
        request=IngestRequest(text=NOT_INTERESTED, product_code="gold-card", mid=merged.mid),
    ).communication
    process_communication(earlier.pk)
    Customer.objects.filter(pk=merged.pk).update(merged_into=survivor, merged_at=timezone.now())

    outcome = process_communication(pending.pk)

    decision = outcome.decision
    assert decision is not None and decision.customer_id == merged.pk and decision.version == 2
    assert Communication.objects.get(pk=pending.pk).customer_id == merged.pk
    (row,) = CurrentDecision.objects.for_org(owner.org)
    assert row.pk == decision.pk
    assert row.customer_id == survivor.pk and row.decided_customer_id == merged.pk


def test_a_merged_customers_identifier_is_refused_elsewhere_as_the_survivors(
    owner: Membership, pair: tuple[Customer, Customer]
) -> None:
    survivor, merged = pair
    third = resolve_customer(actor=owner, phone="+91 90000 00003").customer

    with pytest.raises(ConflictError) as elsewhere:
        add_identifier(actor=owner, customer=third, kind="phone", value=MERGED_PHONE)
    assert f"belongs to {survivor.mid}" in str(elsewhere.value)
    with pytest.raises(ConflictError) as on_the_survivor:
        add_identifier(actor=owner, customer=survivor, kind="phone", value=MERGED_PHONE)
    assert "already on this customer" in str(on_the_survivor.value)
    assert merged.identifiers.count() == 2  # nothing moved


def test_a_transcript_stored_before_the_merge_is_found_by_any_identity_of_the_group(
    owner: Membership, product: Product
) -> None:
    """The derived idempotency key embeds the customer, so the replay lookup tries the
    key of every member of the merge group: an old transcript is not stored and scored
    again after the merge."""
    survivor = resolve_customer(actor=owner, phone=SURVIVOR_PHONE).customer
    merged = resolve_customer(actor=owner, phone=MERGED_PHONE).customer
    stored = ingest(
        actor=owner, request=IngestRequest(text=LATER, product_code="gold-card", mid=merged.mid)
    )
    assert stored.created
    Customer.objects.filter(pk=merged.pk).update(merged_into=survivor, merged_at=timezone.now())

    for identity in (
        {"mid": merged.mid},
        {"mid": survivor.mid},
        {"phone": MERGED_PHONE},
        {"phone": SURVIVOR_PHONE},
    ):
        replay = ingest(
            actor=owner,
            request=IngestRequest(text=LATER, product_code="gold-card", **identity),  # type: ignore[arg-type]
        )
        assert not replay.created, identity
        assert replay.communication.pk == stored.communication.pk, identity
    assert Communication.objects.count() == 1

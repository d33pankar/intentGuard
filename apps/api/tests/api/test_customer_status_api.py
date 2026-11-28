"""`customer_status_list` and `customer_status_summary` (ADR-0021): the row shape,
the filters, keyed pagination, the counts, and a bound on the queries a page costs."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import create_campaign, create_product
from intentguard.communications.services import IngestRequest, ingest
from intentguard.customers.models import Customer
from intentguard.customers.services import resolve_customer
from intentguard.decisions.services import process_communication
from intentguard.orgs.models import Membership
from support.contacts import at, row, submit

pytestmark = pytest.mark.django_db

URL = "/api/v1/customer-status"


def _data(client: Client, url: str, **params: str | int) -> Any:
    res = client.get(url, params)
    assert res.status_code == 200, res.content
    return res.json()["data"]


def test_rows_filters_pages_and_summary(
    owner_client: Client, owner: Membership, product: Product
) -> None:
    other = create_campaign(actor=owner, product=product, name="Winback")
    silver = create_product(actor=owner, code="silver-card", name="Silver Card")
    survivor = resolve_customer(actor=owner, phone="+91 90000 00001", full_name="Asha").customer
    merged = resolve_customer(actor=owner, phone="+91 90000 00002").customer
    submit(
        owner,
        [
            row("s-1", phone="+91 98765 40001", occurred_at=at(1)),  # tries only
            row("s-2", phone="+91 98765 40002", outcome="connected", occurred_at=at(2)),
            row("s-3", phone="+91 98765 40002", campaign_id=str(other.pk), occurred_at=at(3)),
            row("s-4", mid=merged.mid, outcome="connected", occurred_at=at(4)),
            row("s-5", phone="+91 98765 40005", product_code="silver-card", occurred_at=at(5)),
        ],
    )
    Customer.objects.filter(pk=merged.pk).update(merged_into=survivor, merged_at=timezone.now())
    scored = ingest(
        actor=owner,
        request=IngestRequest(
            text="Customer: Yes, send me the details.",
            product_code="gold-card",
            phone="+91 98765 40006",
        ),
    ).communication
    process_communication(scored.pk)

    page = _data(owner_client, URL)
    assert page["next_cursor"] is None and len(page["items"]) == 6
    by_phone = {}
    for item in page["items"]:
        assert set(item) >= {"status", "resolution", "customer", "campaign", "attempts_total"}
        by_phone[(item["customer"]["mid"], item["campaign"]["name"])] = item
    reached = by_phone[(survivor.mid, "Default")]
    assert (
        reached["status"],
        reached["attempts_successful"],
        reached["customer"]["full_name"],
    ) == (
        "contacted",
        1,
        "Asha",
    )
    decided = [i for i in page["items"] if i["decision_id"]]
    assert len(decided) == 1 and decided[0]["status"] == "interested"
    assert decided[0]["resolution"] == "Interested" and decided[0]["decision_source"] == "engine"
    assert decided[0]["campaign"]["product_name"] == "Gold Card"

    not_contacted = _data(owner_client, URL, status="not_contacted")["items"]
    assert {i["campaign"]["name"] for i in not_contacted} == {"Default", "Winback"}
    assert all(i["resolution"] == "Not contacted" for i in not_contacted)
    assert len(_data(owner_client, URL, campaign_id=str(other.pk))["items"]) == 1
    assert len(_data(owner_client, URL, product_id=str(silver.pk))["items"]) == 1
    assert [
        i["customer"]["mid"] for i in _data(owner_client, URL, customer=merged.mid)["items"]
    ] == [survivor.mid]
    assert owner_client.get(URL, {"status": "nope"}).status_code == 422

    first = _data(owner_client, URL, limit=4)
    rest = _data(owner_client, URL, limit=4, cursor=first["next_cursor"])
    assert len(first["items"]) == 4 and len(rest["items"]) == 2 and rest["next_cursor"] is None
    stamps = [i["updated_at"] for i in first["items"] + rest["items"]]
    assert stamps == sorted(stamps, reverse=True)  # newest activity first

    summary = _data(owner_client, f"{URL}/summary")
    assert summary == {
        "total": 6,
        "needs_review": 0,
        "interested": 1,
        "not_interested": 0,
        "awaiting_decision": 0,
        "contacted": 2,
        "not_contacted": 3,
    }
    assert _data(owner_client, f"{URL}/summary", campaign_id=str(other.pk))["total"] == 1
    dashboard = _data(owner_client, "/api/v1/dashboard/summary")
    assert (dashboard["not_contacted"], dashboard["contacted"], dashboard["awaiting_decision"]) == (
        3,
        2,
        0,
    )


def test_a_page_costs_a_bounded_number_of_queries(
    owner_client: Client,
    owner: Membership,
    product: Product,
    django_assert_max_num_queries: Callable[..., Any],
) -> None:
    submit(
        owner,
        [row(f"q-{i}", phone=f"+91 98765 4{i:04d}", outcome="connected") for i in range(12)],
    )
    owner_client.get(URL)  # the session's first request primes nothing we count

    with django_assert_max_num_queries(8):
        res = owner_client.get(URL, {"limit": 10})

    assert res.status_code == 200 and len(res.json()["data"]["items"]) == 10


def test_an_unknown_customer_filter_matches_nothing(owner_client: Client, product: Product) -> None:
    assert _data(owner_client, URL, customer="MID-999999")["items"] == []
    assert _data(owner_client, URL, campaign_id=str(uuid.uuid4()))["items"] == []
    assert Campaign.objects.count() == 1

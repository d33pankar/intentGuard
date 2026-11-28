"""Every product starts with a campaign called "Default", so a campaign's name
alone only tells campaigns apart inside one product. Every campaign the web app
shows therefore carries its product's name, and reading it costs no query per
row."""

import uuid

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from pytest_django import DjangoAssertNumQueries

from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import create_campaign, create_product
from intentguard.communications.services import IngestRequest, ingest
from intentguard.orgs.models import Membership

pytestmark = pytest.mark.django_db
JSON = "application/json"
COMMUNICATIONS = "/api/v1/communications"
TEXT = "Agent: Hello, this is about our card offer.\nCustomer: Yes, send me the details please."


def _default_campaign(product: Product) -> Campaign:
    return Campaign.objects.get(product=product, is_default=True)


def _call(owner: Membership, campaign: Campaign, phone: str) -> uuid.UUID:
    """One call from the customer with this phone, to this campaign."""
    request = IngestRequest(text=TEXT, campaign_id=campaign.pk, phone=phone)
    return ingest(actor=owner, request=request).communication.pk


def test_campaigns_name_their_product(owner_client: Client, owner: Membership) -> None:
    gold = create_product(actor=owner, code="gold-card", name="Gold Card")
    create_product(actor=owner, code="platinum-card", name="Platinum Card")
    res = owner_client.post(
        "/api/v1/campaigns", {"product_id": str(gold.pk), "name": "Q4 push"}, content_type=JSON
    )
    assert res.status_code == 201, res.json()
    q4 = res.json()["data"]
    assert q4["product_name"] == "Gold Card"

    listed = owner_client.get("/api/v1/campaigns").json()["data"]
    assert [(c["product_name"], c["name"]) for c in listed] == [
        ("Gold Card", "Default"),
        ("Gold Card", "Q4 push"),
        ("Platinum Card", "Default"),
    ]
    url = f"/api/v1/campaigns/{q4['id']}"
    assert owner_client.get(url).json()["data"]["product_name"] == "Gold Card"
    paused = owner_client.patch(url, {"status": "paused"}, content_type=JSON).json()["data"]
    assert (paused["status"], paused["product_name"]) == ("paused", "Gold Card")

    # The name is read from the product, so a renamed product renames its campaigns.
    owner_client.patch(f"/api/v1/products/{gold.pk}", {"name": "Gold Plus"}, content_type=JSON)
    assert owner_client.get(url).json()["data"]["product_name"] == "Gold Plus"


def test_communications_name_the_product_of_their_campaign(
    owner_client: Client, owner: Membership
) -> None:
    gold = create_product(actor=owner, code="gold-card", name="Gold Card")
    platinum = create_product(actor=owner, code="platinum-card", name="Platinum Card")
    q4 = create_campaign(actor=owner, product=gold, name="Q4 push")
    expected = {
        _call(owner, _default_campaign(gold), "9100000001"): ("Gold Card", "Default"),
        _call(owner, q4, "9100000002"): ("Gold Card", "Q4 push"),
        _call(owner, _default_campaign(platinum), "9100000003"): ("Platinum Card", "Default"),
    }

    items = owner_client.get(COMMUNICATIONS).json()["data"]["items"]
    listed = {
        uuid.UUID(i["id"]): (i["campaign"]["product_name"], i["campaign"]["name"]) for i in items
    }
    assert listed == expected
    for pk, names in expected.items():
        campaign = owner_client.get(f"{COMMUNICATIONS}/{pk}").json()["data"]["communication"][
            "campaign"
        ]
        assert (campaign["product_name"], campaign["name"]) == names

    created = owner_client.post(
        COMMUNICATIONS,
        {"text": TEXT, "product_code": "platinum-card", "customer": {"phone": "9100000004"}},
        content_type=JSON,
    )
    assert created.status_code == 202, created.json()
    campaign = created.json()["data"]["communication"]["campaign"]
    assert (campaign["product_name"], campaign["name"]) == ("Platinum Card", "Default")


def test_listing_communications_costs_no_query_per_row(
    owner_client: Client,
    owner: Membership,
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    products = [create_product(actor=owner, code=f"card-{n}", name=f"Card {n}") for n in range(4)]
    _call(owner, _default_campaign(products[0]), "9100000010")
    owner_client.get(COMMUNICATIONS)  # warm-up: once-per-process work is not per row
    with CaptureQueriesContext(connection) as one_row:
        assert len(owner_client.get(COMMUNICATIONS).json()["data"]["items"]) == 1

    for n, product in enumerate(products[1:], start=1):
        _call(owner, _default_campaign(product), f"91000000{10 + n}")
    with django_assert_num_queries(len(one_row)):
        items = owner_client.get(COMMUNICATIONS).json()["data"]["items"]
    assert sorted(i["campaign"]["product_name"] for i in items) == [
        "Card 0",
        "Card 1",
        "Card 2",
        "Card 3",
    ]

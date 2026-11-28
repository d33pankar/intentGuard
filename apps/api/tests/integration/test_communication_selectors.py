"""The selectors behind the communication payloads load each campaign's product
with the communication: the payload names the product, and fetching it row by
row would cost a query per communication."""

import pytest
from pytest_django import DjangoAssertNumQueries

from intentguard.catalog.models import Campaign
from intentguard.catalog.services import create_product
from intentguard.communications.selectors import communications_of
from intentguard.communications.services import IngestRequest, ingest
from intentguard.decisions.selectors import communication_detail
from intentguard.orgs.models import Membership

pytestmark = pytest.mark.django_db
TEXT = "Agent: Hello, this is about our card offer.\nCustomer: Yes, send me the details please."


def test_list_and_detail_load_the_campaign_product_with_the_row(
    owner: Membership, django_assert_num_queries: DjangoAssertNumQueries
) -> None:
    ids = []
    for n, name in enumerate(["Gold Card", "Platinum Card"]):
        product = create_product(actor=owner, code=f"card-{n}", name=name)
        campaign = Campaign.objects.get(product=product, is_default=True)
        request = IngestRequest(text=TEXT, campaign_id=campaign.pk, phone=f"910000002{n}")
        ids.append(ingest(actor=owner, request=request).communication.pk)

    rows = list(communications_of(owner.org))
    detail = communication_detail(owner.org, ids[0])
    with django_assert_num_queries(0):
        assert sorted(r.campaign.product_name for r in rows) == ["Gold Card", "Platinum Card"]
        assert detail.communication.campaign.product_name == "Gold Card"

import pytest
from django.test import Client

from intentguard.core.errors import InvalidInputError
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import update_organization

pytestmark = pytest.mark.django_db
JSON = "application/json"


def test_default_region_is_exposed_and_updatable(owner_client: Client, org: Organization) -> None:
    assert owner_client.get("/api/v1/orgs/current").json()["data"]["default_region"] == "IN"
    res = owner_client.patch("/api/v1/orgs/current", {"default_region": "GB"}, content_type=JSON)
    assert res.status_code == 200 and res.json()["data"]["default_region"] == "GB"
    org.refresh_from_db()
    assert org.default_region == "GB"
    # shape errors are 422 from the schema, unknown regions 422 from the service
    assert (
        owner_client.patch("/api/v1/orgs/current", {"default_region": "gb"}, content_type=JSON)
    ).status_code == 422
    res = owner_client.patch("/api/v1/orgs/current", {"default_region": "XX"}, content_type=JSON)
    assert res.status_code == 422 and res.json()["error"]["code"] == "invalid_input"


def test_region_is_validated_in_the_service(owner: Membership) -> None:
    with pytest.raises(InvalidInputError):
        update_organization(membership=owner, default_region="ZZ")


def test_create_org_accepts_a_region(owner_client: Client) -> None:
    res = owner_client.post(
        "/api/v1/orgs",
        {"name": "Brit Co", "slug": "brit", "default_region": "GB"},
        content_type=JSON,
    )
    assert res.status_code == 201, res.json()
    assert res.json()["data"]["default_region"] == "GB"

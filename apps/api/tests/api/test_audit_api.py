"""GET /api/v1/orgs/current/audit-events (`audit_events_list`): owners and admins read
their organization's trail; no other role, and no API key, may (ADR-0016)."""

from __future__ import annotations

import pytest
from django.core.cache import cache
from django.test import Client, override_settings

from intentguard.accounts.models import User
from intentguard.catalog.models import Product
from intentguard.catalog.services import create_product, update_product
from intentguard.orgs.models import Membership, Organization, Role
from intentguard.orgs.services import create_api_key

pytestmark = pytest.mark.django_db

URL = "/api/v1/orgs/current/audit-events"


def _member_client(org: Organization, role: str) -> Client:
    user = User.objects.create_user(email=f"{role}@example.com", password="x" * 12)
    Membership.objects.create(org=org, user=user, role=role)
    client = Client()
    client.force_login(user)
    return client


def _items(response: object) -> list[dict[str, object]]:
    assert response.status_code == 200, response.content  # type: ignore[attr-defined]
    return response.json()["data"]["items"]  # type: ignore[attr-defined,no-any-return]


@pytest.mark.parametrize("role", [Role.ADMIN, Role.OWNER])
def test_owners_and_admins_read_the_trail(org: Organization, product: Product, role: str) -> None:
    client = _member_client(org, role) if role != Role.OWNER else None
    if client is None:
        owner = Membership.objects.get(org=org, role=Role.OWNER)
        client = Client()
        client.force_login(owner.user)

    actions = [item["action"] for item in _items(client.get(URL))]

    assert "product.created" in actions and "org.created" in actions


@pytest.mark.parametrize("role", [Role.ANALYST, Role.REVIEWER, Role.RESEARCHER])
def test_other_roles_are_refused(org: Organization, role: str) -> None:
    response = _member_client(org, role).get(URL)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


def test_an_api_key_is_refused(owner: Membership) -> None:
    """Session only: a key, whatever its scopes, is not a reader of the trail."""
    secret = create_api_key(actor=owner, name="crm", scopes=["org.view"]).secret

    response = Client(HTTP_AUTHORIZATION=f"Bearer {secret}").get(URL)

    assert response.status_code == 401


def test_newest_first_with_the_actor_and_the_changes(
    owner_client: Client, owner: Membership, product: Product
) -> None:
    update_product(actor=owner, product=product, name="Gold Card Plus")

    [newest, *_] = _items(owner_client.get(URL))

    assert newest["action"] == "product.updated"
    assert (newest["subject_type"], newest["subject_id"], newest["subject_label"]) == (
        "product",
        str(product.pk),
        "gold-card",
    )
    assert (newest["actor_kind"], newest["actor_display"], newest["actor_role"]) == (
        "member",
        owner.user.email,
        "owner",
    )
    assert newest["changes"] == {"name": {"before": "Gold Card", "after": "Gold Card Plus"}}


def test_filters(owner_client: Client, owner: Membership, product: Product) -> None:
    other = create_product(actor=owner, code="silver-card", name="Silver Card")

    by_action = _items(owner_client.get(URL, {"action": "product.created"}))
    by_subject = _items(
        owner_client.get(URL, {"subject_type": "product", "subject_id": str(other.pk)})
    )
    by_actor = _items(
        owner_client.get(URL, {"actor_kind": "member", "actor_user_id": str(owner.user_id)})
    )
    by_kind = _items(owner_client.get(URL, {"actor_kind": "api_key"}))

    assert {item["subject_label"] for item in by_action} == {"gold-card", "silver-card"}
    assert [item["action"] for item in by_subject] == ["product.created"]
    assert by_actor and {item["actor_user_id"] for item in by_actor} == {str(owner.user_id)}
    assert by_kind == []


def test_an_unknown_action_filter_is_refused(owner_client: Client) -> None:
    assert owner_client.get(URL, {"action": "nothing.happened"}).status_code == 422


def test_pages(owner_client: Client, owner: Membership, product: Product) -> None:
    first = owner_client.get(URL, {"limit": 1}).json()["data"]
    second = owner_client.get(URL, {"limit": 1, "cursor": first["next_cursor"]}).json()["data"]

    assert len(first["items"]) == len(second["items"]) == 1
    assert first["next_cursor"] and first["items"][0]["id"] != second["items"][0]["id"]


@override_settings(THROTTLE_RATES={"read": "2/min", "write": "2/min", "export": "2/min"})
def test_a_caller_over_the_read_rate_gets_429(owner_client: Client) -> None:
    cache.clear()
    try:
        assert owner_client.get(URL).status_code == 200
        assert owner_client.get(URL).status_code == 200

        refused = owner_client.get(URL)
    finally:
        cache.clear()

    assert refused.status_code == 429
    assert refused.json()["error"]["code"] == "rate_limited"
    assert int(refused["Retry-After"]) >= 1

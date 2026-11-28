import pytest
from django.test import Client

from intentguard.orgs.models import ApiKey, Membership, Organization
from intentguard.orgs.services import issue_api_key

pytestmark = pytest.mark.django_db

JSON = "application/json"


def test_me_requires_a_session(client: Client) -> None:
    res = client.get("/api/v1/me")
    assert res.status_code == 401
    assert res.json()["error"]["code"] == "unauthorized"


def test_me_lists_memberships_and_active_org(
    owner_client: Client, org: Organization, owner: Membership
) -> None:
    body = owner_client.get("/api/v1/me").json()["data"]
    assert body["user"]["email"] == "owner@example.com"
    assert [m["org"]["slug"] for m in body["memberships"]] == ["acme"]
    assert body["active_membership_id"] == str(owner.pk)


def test_create_org_and_switch(owner_client: Client, user: object) -> None:
    res = owner_client.post(
        "/api/v1/orgs", {"name": "Beta Corp", "slug": "beta"}, content_type=JSON
    )
    assert res.status_code == 201, res.json()
    beta_id = res.json()["data"]["id"]
    me = owner_client.get("/api/v1/me").json()["data"]
    assert len(me["memberships"]) == 2
    active = next(m for m in me["memberships"] if m["id"] == me["active_membership_id"])
    assert active["org"]["id"] == beta_id  # creating switches to the new org
    res = owner_client.post(
        "/api/v1/me/active-org",
        {"org_id": str(Organization.objects.get(slug="acme").pk)},
        content_type=JSON,
    )
    assert res.status_code == 200
    assert owner_client.get("/api/v1/orgs/current").json()["data"]["slug"] == "acme"
    res = owner_client.post("/api/v1/orgs", {"name": "Dup", "slug": "acme"}, content_type=JSON)
    assert res.status_code == 409


def test_members_invitations_and_keys(owner_client: Client, analyst: Membership) -> None:
    members = owner_client.get("/api/v1/orgs/current/members").json()["data"]
    assert {m["user"]["email"] for m in members} == {"owner@example.com", "analyst@example.com"}

    res = owner_client.post(
        "/api/v1/orgs/current/invitations",
        {"email": "new@example.com", "role": "reviewer"},
        content_type=JSON,
    )
    assert res.status_code == 201, res.json()
    invitation_id = res.json()["data"]["id"]
    assert [
        i["email"] for i in owner_client.get("/api/v1/orgs/current/invitations").json()["data"]
    ] == ["new@example.com"]
    assert (
        owner_client.delete(f"/api/v1/orgs/current/invitations/{invitation_id}").status_code == 204
    )
    assert owner_client.get("/api/v1/orgs/current/invitations").json()["data"] == []

    res = owner_client.post(
        "/api/v1/orgs/current/api-keys", {"name": "ci", "scopes": ["org.view"]}, content_type=JSON
    )
    assert res.status_code == 201, res.json()
    created = res.json()["data"]
    assert created["secret"].startswith("ig_")
    listed = owner_client.get("/api/v1/orgs/current/api-keys").json()["data"]
    assert listed[0]["prefix"] == created["prefix"]
    assert "secret" not in listed[0]
    assert owner_client.delete(f"/api/v1/orgs/current/api-keys/{created['id']}").status_code == 204
    assert ApiKey.objects.get(pk=created["id"]).revoked_at is not None

    res = owner_client.patch(
        f"/api/v1/orgs/current/members/{analyst.pk}", {"role": "admin"}, content_type=JSON
    )
    assert res.status_code == 200 and res.json()["data"]["role"] == "admin"
    assert owner_client.delete(f"/api/v1/orgs/current/members/{analyst.pk}").status_code == 204


def test_analyst_is_read_only(analyst_client: Client) -> None:
    assert analyst_client.get("/api/v1/orgs/current/members").status_code == 200
    res = analyst_client.post(
        "/api/v1/orgs/current/invitations", {"email": "n@example.com"}, content_type=JSON
    )
    assert res.status_code == 403
    assert res.json()["error"]["code"] == "forbidden"
    res = analyst_client.post("/api/v1/orgs/current/api-keys", {"name": "x"}, content_type=JSON)
    assert res.status_code == 403


def test_api_key_reaches_org_endpoints_but_not_me(client: Client, org: Organization) -> None:
    issued = issue_api_key(org=org, name="sdk", scopes=[], created_by=None)
    headers = {"Authorization": f"Bearer {issued.secret}"}
    res = client.get("/api/v1/orgs/current", headers=headers)
    assert res.status_code == 200 and res.json()["data"]["slug"] == "acme"
    assert client.get("/api/v1/me", headers=headers).status_code == 401
    assert (
        client.get(
            "/api/v1/orgs/current", headers={"Authorization": "Bearer ig_bad_key"}
        ).status_code
        == 401
    )


def test_user_without_org_gets_403_on_org_endpoints(client: Client, db: None) -> None:
    from intentguard.accounts.models import User

    lonely = User.objects.create_user(email="lonely@example.com", password="x" * 12)
    client.force_login(lonely)
    assert client.get("/api/v1/me").json()["data"]["active_membership_id"] is None
    res = client.get("/api/v1/orgs/current")
    assert res.status_code == 403

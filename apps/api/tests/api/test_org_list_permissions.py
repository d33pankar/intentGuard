"""Least privilege for the organization's sensitive lists.

Pending invitations name each invitee's email, and API keys are the organization's
integration credentials. Listing either takes the permission that manages them
(members.manage, api_keys.manage), like the writes do: owners and admins hold it;
analysts, reviewers, researchers and every API key (KEY_ALLOWED_PERMISSIONS) do not.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from django.test import Client

from intentguard.accounts.models import User
from intentguard.core.errors import ForbiddenError
from intentguard.domain.auth import KEY_ALLOWED_PERMISSIONS, Permission
from intentguard.orgs.context import ApiKeyActor
from intentguard.orgs.models import ApiKey, Membership, Organization, Role
from intentguard.orgs.services import (
    api_keys_for,
    create_organization,
    invite_member,
    issue_api_key,
    pending_invitations_for,
)

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedWSGIResponse as Response

pytestmark = pytest.mark.django_db

INVITEE = "invitee@example.com"
INVITATIONS = "/api/v1/orgs/current/invitations"
API_KEYS = "/api/v1/orgs/current/api-keys"
LISTS = {INVITATIONS: Permission.MEMBERS_MANAGE, API_KEYS: Permission.API_KEYS_MANAGE}
KEY_SCOPES = {
    "default scopes": [],
    "every scope a key may hold": sorted(p.value for p in KEY_ALLOWED_PERMISSIONS),
}


@pytest.fixture
def listed(owner: Membership) -> None:
    """A pending invitation and an API key, so a refused list has something to hide."""
    invite_member(actor=owner, email=INVITEE, role="analyst")
    issue_api_key(org=owner.org, name="ci", scopes=[], created_by=owner.user)


def member_client(org: Organization, role: Role) -> Client:
    user = User.objects.create_user(email=f"{role.value}.member@example.com", password="x" * 12)
    Membership.objects.create(org=org, user=user, role=role)
    client = Client()
    client.force_login(user)
    return client


def key_headers(org: Organization, scopes: list[str]) -> dict[str, str]:
    issued = issue_api_key(org=org, name="sdk", scopes=scopes, created_by=None)
    return {"Authorization": f"Bearer {issued.secret}"}


def assert_refused(res: Response, permission: Permission) -> None:
    assert res.status_code == 403
    body = res.json()
    assert body["data"] is None
    assert body["error"]["code"] == "forbidden"
    assert body["error"]["detail"] == f"Requires {permission.value}"


@pytest.mark.usefixtures("listed")
@pytest.mark.parametrize("role", [Role.OWNER, Role.ADMIN])
def test_owners_and_admins_list_pending_invitations_and_api_keys(
    org: Organization, role: Role
) -> None:
    client = member_client(org, role)

    invitations = client.get(INVITATIONS)
    keys = client.get(API_KEYS)

    assert invitations.status_code == 200, invitations.json()
    assert [i["email"] for i in invitations.json()["data"]] == [INVITEE]
    assert keys.status_code == 200, keys.json()
    assert [k["name"] for k in keys.json()["data"]] == ["ci"]


@pytest.mark.usefixtures("listed")
@pytest.mark.parametrize("role", [Role.ANALYST, Role.REVIEWER, Role.RESEARCHER])
@pytest.mark.parametrize(("url", "permission"), list(LISTS.items()), ids=["invitations", "keys"])
def test_other_roles_are_refused(
    org: Organization, role: Role, url: str, permission: Permission
) -> None:
    res = member_client(org, role).get(url)

    assert_refused(res, permission)
    assert INVITEE not in res.content.decode()


@pytest.mark.usefixtures("listed")
@pytest.mark.parametrize("scopes", list(KEY_SCOPES.values()), ids=list(KEY_SCOPES))
@pytest.mark.parametrize(("url", "permission"), list(LISTS.items()), ids=["invitations", "keys"])
def test_api_keys_are_refused(
    client: Client, org: Organization, scopes: list[str], url: str, permission: Permission
) -> None:
    res = client.get(url, headers=key_headers(org, scopes))

    assert_refused(res, permission)
    assert INVITEE not in res.content.decode()


@pytest.mark.usefixtures("listed")
def test_a_key_stored_with_every_scope_is_still_refused(client: Client, org: Organization) -> None:
    """Keys never hold these permissions: `key_can` grants only KEY_ALLOWED_PERMISSIONS,
    whatever the stored scopes say (`issue_api_key` checks them; the admin does not)."""
    assert {Permission.MEMBERS_MANAGE, Permission.API_KEYS_MANAGE}.isdisjoint(
        KEY_ALLOWED_PERMISSIONS
    )
    headers = key_headers(org, [])
    ApiKey.objects.filter(name="sdk").update(scopes=[p.value for p in Permission])

    for url, permission in LISTS.items():
        assert_refused(client.get(url, headers=headers), permission)


@pytest.mark.usefixtures("listed")
def test_the_services_require_the_manage_permissions(
    org: Organization, owner: Membership, analyst: Membership
) -> None:
    assert [i.email for i in pending_invitations_for(actor=owner)] == [INVITEE]
    assert [k.name for k in api_keys_for(actor=owner)] == ["ci"]
    every_scope = issue_api_key(
        org=org, name="sdk", scopes=KEY_SCOPES["every scope a key may hold"], created_by=None
    )
    for actor in (analyst, ApiKeyActor(every_scope.api_key)):
        with pytest.raises(ForbiddenError, match=r"^Requires members\.manage$"):
            pending_invitations_for(actor=actor)
        with pytest.raises(ForbiddenError, match=r"^Requires api_keys\.manage$"):
            api_keys_for(actor=actor)


@pytest.mark.usefixtures("listed")
def test_each_organization_lists_only_its_own(db: None) -> None:
    outsider = User.objects.create_user(email="outsider@example.com", password="x" * 12)
    create_organization(name="Elsewhere", slug="elsewhere", owner=outsider)
    client = Client()
    client.force_login(outsider)

    for url in LISTS:
        res = client.get(url)
        assert res.status_code == 200, url
        assert res.json()["data"] == [], url

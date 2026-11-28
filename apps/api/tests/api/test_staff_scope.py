"""The admin's system scope needs the path and the staff user, never the user alone
(ADR-0039).

The journeys' owner is a staff superuser (`bootstrap` makes it with `create_superuser`),
so a scope given to staff would be every journey's, and every staff member's ordinary
request would read every tenant. Here the selectors' filter is switched off, so only the
session's scope stands between the organizations: a staff superuser's `/api/v1/*` request
still sees its own organization only; the same user under `/internal/admin/` sees every
organization; and a user who is not staff gets no scope from that path."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from django.http import HttpRequest, HttpResponse
from django.test import Client, RequestFactory

from intentguard.accounts.models import User
from intentguard.communications.models import Communication
from intentguard.core import tenancy
from intentguard.core.models import OrgScopedQuerySet
from intentguard.orgs.middleware import ADMIN_PREFIX, OrgContextMiddleware
from support import tenancy as scopes

pytestmark = pytest.mark.django_db

ADMIN_LIST = f"{ADMIN_PREFIX}communications/communication/"


@pytest.fixture
def tenants() -> tuple[scopes.Tenant, scopes.Tenant]:
    return scopes.two_tenants()


@pytest.fixture
def staff(tenants: tuple[scopes.Tenant, scopes.Tenant]) -> User:
    """Alpha's owner, made what `bootstrap` makes: a staff superuser."""
    user = tenants[0].owner.user
    user.is_staff = True
    user.is_superuser = True
    user.save(update_fields=["is_staff", "is_superuser"])
    return user


@pytest.fixture
def unfiltered(
    monkeypatch: pytest.MonkeyPatch, tenants: tuple[scopes.Tenant, scopes.Tenant]
) -> None:
    """`.for_org(org)` returns its queryset unchanged: the forgotten filter. Switched off
    once the two organizations exist (their own set-up relies on it)."""
    monkeypatch.setattr(OrgScopedQuerySet, "for_org", lambda self, org: self)


def _listed(client: Client) -> set[uuid.UUID]:
    response = client.get("/api/v1/communications")
    assert response.status_code == 200, response.json()
    return {uuid.UUID(item["id"]) for item in response.json()["data"]["items"]}


@pytest.mark.usefixtures("unfiltered")
def test_a_staff_superusers_api_request_sees_its_own_organization_only(
    tenants: tuple[scopes.Tenant, scopes.Tenant], staff: User
) -> None:
    alpha, bravo = tenants
    # The switch works: with the filter off and every row in sight, both would be listed.
    assert Communication.objects.for_org(alpha.org).count() == 2
    client = Client()
    client.force_login(staff)
    assert _listed(client) == {alpha.communication.pk}
    detail = client.get(f"/api/v1/communications/{bravo.communication.pk}")
    assert detail.status_code == 404  # another organization's, and not there to be found


# Unfold's changelist overrides a method with a signature Django 6.1 deprecates; the
# warning is the admin theme's and says nothing about the scope.
@pytest.mark.filterwarnings("ignore::django.utils.deprecation.RemovedInDjango2028Warning")
def test_the_same_user_under_the_admin_sees_every_organization(
    tenants: tuple[scopes.Tenant, scopes.Tenant], staff: User
) -> None:
    alpha, bravo = tenants
    client = Client()
    client.force_login(staff)
    with tenancy.no_scope():  # the server's thread holds no scope of its own
        response = client.get(ADMIN_LIST)
    assert response.status_code == 200
    listed = {row.pk for row in response.context["cl"].result_list}
    assert listed == {alpha.communication.pk, bravo.communication.pk}


def test_a_user_who_is_not_staff_gets_no_scope_from_the_admins_path(
    tenants: tuple[scopes.Tenant, scopes.Tenant],
) -> None:
    alpha, _ = tenants
    client = Client()
    client.force_login(alpha.owner.user)  # a member, not staff
    with tenancy.no_scope():
        response = client.get(ADMIN_LIST)
    assert response.status_code == 302  # the admin sends them to its login


def _scope_during(path: str, user: Any, session: dict[str, str] | None = None) -> tenancy.Scope:
    """The scope `OrgContextMiddleware` gives a request for `path` from `user`."""
    seen: list[tuple[tenancy.Scope, tuple[str, str]]] = []

    def view(request: HttpRequest) -> HttpResponse:
        seen.append((tenancy.current_scope(), scopes.session_scope()))
        return HttpResponse()

    request = RequestFactory().get(path)
    request.user = user
    request.session = session or {}  # type: ignore[assignment]
    with tenancy.no_scope():
        OrgContextMiddleware(view)(request)
        assert tenancy.current_scope() == tenancy.NO_SCOPE  # left when the request ends
        assert scopes.session_scope() == ("", "")
    [(scope, held)] = seen
    assert held == scope.settings  # the session holds what the thread is in
    return scope


def test_the_scope_a_request_runs_in(
    tenants: tuple[scopes.Tenant, scopes.Tenant], staff: User
) -> None:
    from django.contrib.auth.models import AnonymousUser

    alpha, bravo = tenants
    member = bravo.owner.user
    assert _scope_during(ADMIN_LIST, staff).kind == tenancy.SYSTEM
    assert _scope_during(ADMIN_PREFIX, staff).kind == tenancy.SYSTEM
    # The user alone gives nothing: outside the admin a staff superuser is a member.
    for path in ("/api/v1/communications", "/internal/static/x.css", "/internal/adminx/"):
        scope = _scope_during(path, staff)
        assert (scope.kind, scope.org_id) == (tenancy.ORG, alpha.org.pk), path
    # The path alone gives nothing: a member who is not staff keeps their organization's.
    scope = _scope_during(ADMIN_LIST, member)
    assert (scope.kind, scope.org_id) == (tenancy.ORG, bravo.org.pk)
    assert _scope_during(ADMIN_LIST, AnonymousUser()) == tenancy.NO_SCOPE
    assert _scope_during("/api/v1/communications", AnonymousUser()) == tenancy.NO_SCOPE


def test_the_admins_prefix_is_where_the_admin_is_mounted() -> None:
    """The middleware names the path itself: were the admin mounted elsewhere, its pages
    would run in the member's scope (which fails closed) and this would say why."""
    from django.urls import reverse

    assert reverse("admin:index") == ADMIN_PREFIX


def test_an_anonymous_request_does_not_borrow_the_scope_its_thread_held(
    tenants: tuple[scopes.Tenant, scopes.Tenant],
) -> None:
    """A request with no organization runs in no scope even when the thread that serves it
    held one: here the test's own system scope, in a deployment whatever a bug left."""
    from django.contrib.auth.models import AnonymousUser

    seen: list[tuple[tenancy.Scope, set[uuid.UUID]]] = []

    def view(request: HttpRequest) -> HttpResponse:
        seen.append((tenancy.current_scope(), scopes.seen()))
        return HttpResponse()

    request = RequestFactory().get("/api/v1/communications")
    request.user = AnonymousUser()
    request.session = {}  # type: ignore[assignment]
    assert tenancy.current_scope().kind == tenancy.SYSTEM and len(scopes.seen()) == 2
    OrgContextMiddleware(view)(request)
    assert seen == [(tenancy.NO_SCOPE, set())]
    assert tenancy.current_scope().kind == tenancy.SYSTEM  # and the thread's is given back


def test_a_staff_user_with_no_organization_has_no_scope_outside_the_admin(
    tenants: tuple[scopes.Tenant, scopes.Tenant],
) -> None:
    operator = User.objects.create_superuser(email="operator@example.com", password=scopes.PASSWORD)
    assert _scope_during("/api/v1/communications", operator) == tenancy.NO_SCOPE
    assert _scope_during(ADMIN_LIST, operator).kind == tenancy.SYSTEM
    client = Client()
    client.force_login(operator)
    with tenancy.no_scope():
        listed = client.get("/api/v1/communications")
    assert listed.status_code == 403  # no organization: nothing is theirs to list

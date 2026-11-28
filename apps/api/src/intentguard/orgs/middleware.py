"""Resolve the caller's active organization once per request, and enter its scope.

Sets `request.org` and `request.membership` for session users (the active
org is remembered in the session; the first membership is the default).
API-key callers get `request.org` from the key itself (see `orgs.auth`).

The request then runs in a tenancy scope (ADR-0039), left when it ends:
- a member's request in their active organization's scope;
- a signed-in staff user's request under `/internal/admin/` in system scope: the path and the
  user together, never the user alone, so a staff user's `/api/v1/*` request runs in its
  organization's scope like anyone's;
- any other request in none, entered explicitly (a thread that already held a scope does
  not lend it to an anonymous request), until `ApiKeyAuth` enters the key's organization's.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import cast

from django.http import HttpRequest, HttpResponse

from intentguard.accounts.models import User
from intentguard.core.tenancy import no_scope, org_scope, request_boundary, system_scope
from intentguard.orgs.models import Membership
from intentguard.orgs.selectors import memberships_for_user
from intentguard.orgs.services import ACTIVE_ORG_SESSION_KEY

ADMIN_PREFIX = "/internal/admin/"  # where `config/urls.py` mounts the admin
ADMIN_REASON = "the admin: a signed-in staff user under /internal/admin/"


def resolve_active_membership(request: HttpRequest) -> Membership | None:
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return None
    memberships = memberships_for_user(cast(User, user))
    active_id = request.session.get(ACTIVE_ORG_SESSION_KEY)
    if active_id:
        for membership in memberships:
            if str(membership.org_id) == active_id:
                return membership
    first = memberships[0] if memberships else None
    if first is not None:
        request.session[ACTIVE_ORG_SESSION_KEY] = str(first.org_id)
    return first


def is_admin_request(request: HttpRequest) -> bool:
    """A signed-in staff user asking for a page of the admin. The path is the one the URL
    resolver reads, so what it routes to the API is never the admin's."""
    user = getattr(request, "user", None)
    return bool(
        request.path_info.startswith(ADMIN_PREFIX)
        and user is not None
        and user.is_authenticated
        and user.is_staff
    )


def request_scope(
    request: HttpRequest, membership: Membership | None
) -> AbstractContextManager[None]:
    if is_admin_request(request):
        return system_scope(ADMIN_REASON)
    if membership is not None:
        return org_scope(membership.org_id)
    return no_scope()


class OrgContextMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        membership = resolve_active_membership(request)
        request.membership = membership  # type: ignore[attr-defined]
        request.org = membership.org if membership else None  # type: ignore[attr-defined]
        with request_boundary(), request_scope(request, membership):
            return self.get_response(request)

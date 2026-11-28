"""Accessors for what auth and middleware attached to the request.

Two kinds of caller act on an organization: a signed-in member (session) and
an integration (API key). Services that both may call take an `Actor`; so may the
system, when it acts for an organization on no one's behalf (inbox discovery,
ADR-0027), with only the permissions it was given.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from django.http import HttpRequest

from intentguard.accounts.models import User
from intentguard.core.errors import ForbiddenError
from intentguard.domain.audit import ActorKind, AuditActor
from intentguard.domain.auth import Permission, can, key_can
from intentguard.orgs.models import KEY_PREFIX, ApiKey, Membership, Organization


@dataclass(frozen=True, slots=True)
class ApiKeyActor:
    """An integration calling with `Authorization: Bearer ig_…`."""

    api_key: ApiKey

    @property
    def org(self) -> Organization:
        return self.api_key.org

    @property
    def user(self) -> None:
        return None

    def allows(self, permission: Permission) -> bool:
        return key_can(list(self.api_key.scopes or []), permission)


@dataclass(frozen=True, slots=True)
class SystemActor:
    """The system acting for an organization, such as inbox discovery: no user or key
    stands behind it, it holds only `permissions`, and the audit trail names it."""

    org: Organization
    name: str
    permissions: frozenset[Permission]

    @property
    def user(self) -> None:
        return None

    def allows(self, permission: Permission) -> bool:
        return permission in self.permissions


# Who a request acts as; services may also be called by the system.
type RequestActor = Membership | ApiKeyActor
type Actor = Membership | ApiKeyActor | SystemActor


def actor_allows(actor: Actor, permission: Permission) -> bool:
    if isinstance(actor, Membership):
        return can(actor.role, permission)
    return actor.allows(permission)


def audit_actor(actor: Actor) -> AuditActor:
    """Who the audit trail names for `actor`: a member by their user, email and role; an
    API key, which acts for no user, by its name and prefix ("crm (ig_1a2b3c4d)"); the
    system by its name."""
    if isinstance(actor, Membership):
        return AuditActor(
            kind=ActorKind.MEMBER, user_id=actor.user_id, display=actor.user.email, role=actor.role
        )
    if isinstance(actor, SystemActor):
        return AuditActor.system(actor.name)
    key = actor.api_key
    return AuditActor(
        kind=ActorKind.API_KEY, api_key_id=key.pk, display=f"{key.name} ({KEY_PREFIX}_{key.prefix})"
    )


def current_user(request: HttpRequest) -> User:
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        raise ForbiddenError("A signed-in user is required")
    return cast(User, user)


def current_membership(request: HttpRequest) -> Membership:
    membership = getattr(request, "membership", None)
    if membership is None:
        raise ForbiddenError("No active organization; create or join one first")
    return cast(Membership, membership)


def current_actor(request: HttpRequest) -> RequestActor:
    """The member or the API key behind this request."""
    membership = getattr(request, "membership", None)
    if membership is not None:
        return cast(Membership, membership)
    api_key = getattr(request, "api_key", None)
    if api_key is not None:
        return ApiKeyActor(cast(ApiKey, api_key))
    raise ForbiddenError("No active organization; create or join one first")


def current_org(request: HttpRequest) -> Organization:
    org = getattr(request, "org", None)
    if org is None:
        raise ForbiddenError("No active organization")
    return cast(Organization, org)

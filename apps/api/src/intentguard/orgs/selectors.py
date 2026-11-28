"""Read-side queries for organizations. Every query is scoped to an org or a user.

Three lookups find the organization a caller works for before any scope can be entered,
and read memberships, keys and invitations of organizations other than the request's: they
enter the read-only `auth` scope themselves (ADR-0039) and return rows already read, never
a queryset that would run after the scope was left."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterable

from django.db.models import QuerySet

from intentguard.accounts.models import User
from intentguard.core.tenancy import auth_scope
from intentguard.orgs.context import ApiKeyActor, RequestActor
from intentguard.orgs.models import (
    ApiKey,
    CredentialStatus,
    EgressConsent,
    Invitation,
    Membership,
    Organization,
    ProviderCredential,
    Role,
)


def organization_by_slug(slug: str) -> Organization | None:
    return Organization.objects.filter(slug=slug).first()


def first_owner(org: Organization) -> Membership | None:
    """The longest-standing owner: who operator commands act as."""
    return (
        Membership.objects.select_related("org", "user")
        .filter(org=org, role=Role.OWNER)
        .order_by("created_at")
        .first()
    )


def memberships_for_user(user: User) -> list[Membership]:
    """Every organization the user belongs to, oldest first, read in `auth` scope: the
    middleware's lookup and `/me` list memberships of organizations other than the
    request's."""
    with auth_scope():
        return list(
            Membership.objects.filter(user=user).select_related("org").order_by("created_at")
        )


def membership_for(user: User, org: Organization | uuid.UUID) -> Membership | None:
    """The user's membership of `org`, read in `auth` scope: the organization may not be
    the request's (a switch, or one just created)."""
    org_id = org if isinstance(org, uuid.UUID) else org.pk
    with auth_scope():
        return Membership.objects.select_related("org").filter(user=user, org_id=org_id).first()


def api_key_by_prefix(prefix: str) -> ApiKey | None:
    """The active key a presented prefix names, with its organization, read in `auth`
    scope: the key is what says whose request this is."""
    with auth_scope():
        return (
            ApiKey.objects.select_related("org")
            .filter(prefix=prefix, revoked_at__isnull=True)
            .first()
        )


def membership_of_user(user_id: uuid.UUID, org: Organization | uuid.UUID) -> Membership | None:
    """A user's membership with what an actor needs loaded: the user (audit rows name
    them) and the organization."""
    org_id = org if isinstance(org, uuid.UUID) else org.pk
    return (
        Membership.objects.select_related("user", "org")
        .filter(user_id=user_id, org_id=org_id)
        .first()
    )


def still_active(actor: RequestActor) -> bool:
    """Whether a caller may still act, for a long-lived read: the member still belongs
    and their account is active, or the key is not revoked."""
    if isinstance(actor, ApiKeyActor):
        return ApiKey.objects.filter(pk=actor.api_key.pk, revoked_at__isnull=True).exists()
    return Membership.objects.filter(pk=actor.pk, user__is_active=True).exists()


def members_of(org: Organization) -> QuerySet[Membership]:
    return Membership.objects.filter(org=org).select_related("user").order_by("created_at")


def pending_invitations_of(org: Organization) -> QuerySet[Invitation]:
    return Invitation.objects.filter(org=org, accepted_at__isnull=True, revoked_at__isnull=True)


def api_keys_of(org: Organization) -> QuerySet[ApiKey]:
    return ApiKey.objects.filter(org=org).select_related("created_by")


def owner_count(org: Organization) -> int:
    return Membership.objects.filter(org=org, role="owner").count()


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def invitation_by_token(raw: str, *, for_update: bool = False) -> Invitation | None:
    """The invitation a token names, with its organization.

    Without a lock it is read in `auth` scope: the token is what says which organization
    this is. `for_update` locks the invitation's row, not its organization's, until the
    caller's transaction ends: the caller checks that it is still pending under the
    lock, and a concurrent accept, revoke or superseding invitation waits for it. A row
    lock is a write as far as row security goes, which `auth` scope never makes, so the
    locked read runs in the scope the caller entered: the invitation's organization's.
    """
    invitations = Invitation.objects.select_related("org").filter(token_hash=hash_token(raw))
    if for_update:
        return invitations.select_for_update(of=("self",)).first()
    with auth_scope():
        return invitations.first()


def organizations_with_retention(*, only: Organization | None = None) -> QuerySet[Organization]:
    """The organizations whose window the retention purge applies, by slug."""
    orgs = Organization.objects.filter(retention_days__isnull=False).order_by("slug")
    return orgs.filter(pk=only.pk) if only is not None else orgs


def inbox_organizations(*, only: Organization | None = None) -> QuerySet[Organization]:
    """The organizations whose inbox discovery reads (ADR-0027), by slug."""
    orgs = Organization.objects.filter(inbox_enabled=True).order_by("slug")
    return orgs.filter(pk=only.pk) if only is not None else orgs


def organization(org_id: uuid.UUID) -> Organization | None:
    return Organization.objects.filter(pk=org_id).first()


def organizations_among(
    ids: Iterable[uuid.UUID], *, only: Organization | None = None
) -> QuerySet[Organization]:
    orgs = Organization.objects.filter(pk__in=list(ids)).order_by("slug")
    return orgs.filter(pk=only.pk) if only is not None else orgs


# ---- LLM providers and egress consent (ADR-0036) ------------------------------------------


def credentials_of(org: Organization | uuid.UUID) -> QuerySet[ProviderCredential]:
    """The organization's credentials, revoked ones included, by label."""
    return ProviderCredential.objects.for_org(org).order_by("label", "id")


def credential_of(
    org: Organization | uuid.UUID, credential_id: uuid.UUID
) -> ProviderCredential | None:
    return ProviderCredential.objects.for_org(org).filter(pk=credential_id).first()


def active_credential_of(
    org: Organization | uuid.UUID, credential_id: uuid.UUID
) -> ProviderCredential | None:
    return credentials_of(org).filter(pk=credential_id, status=CredentialStatus.ACTIVE).first()


def credential_by_id(credential_id: uuid.UUID) -> ProviderCredential | None:
    """A credential read afresh, for the call path's checks."""
    return ProviderCredential.objects.filter(pk=credential_id).first()


def credentials_to_reseal(current_key_id: str) -> list[uuid.UUID]:
    """The credentials holding a secret sealed under another key than `current_key_id`."""
    return list(
        ProviderCredential.objects.exclude(ciphertext="")
        .exclude(key_id=current_key_id)
        .order_by("pk")
        .values_list("pk", flat=True)
    )


def consent_state(org_id: uuid.UUID, host: str) -> EgressConsent | None:
    """The newest consent row for the organization and `host`: the state."""
    return (
        EgressConsent.objects.for_org(org_id)
        .filter(host=host)
        .order_by("-created_at", "-id")
        .first()
    )


def consent_granted(org_id: uuid.UUID, host: str) -> bool:
    """Whether an owner's consent for `host` stands: its newest row grants it, under the
    current statement (a consent to an older statement no longer counts)."""
    current = consent_state(org_id, host)
    return current is not None and current.stands


def consents_of(org: Organization | uuid.UUID) -> list[EgressConsent]:
    """Each host's newest consent row (granted or revoked), by host."""
    return list(
        EgressConsent.objects.for_org(org)
        .select_related("actor")
        .order_by("host", "-created_at", "-id")
        .distinct("host")
    )


def consent_row(row: EgressConsent) -> EgressConsent:
    """A consent row read back with its actor, as the list shows it."""
    return EgressConsent.objects.select_related("actor").get(pk=row.pk)

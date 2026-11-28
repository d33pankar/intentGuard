"""Write-side operations for organizations, members, invitations and API keys, and (in
`llm`, ADR-0036) LLM provider credentials and egress consent.

Every mutation checks the caller's permission through `domain.auth`, records an
audit event in its transaction (ADR-0016), and raises a typed error the API maps to
a problem response. The two lists that
reveal what those writes manage live here too, behind the same permissions:
pending invitations name each invitee's email, and API keys are the
organization's credentials.
"""

from __future__ import annotations

import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import structlog
from allauth.account.models import EmailAddress
from django.conf import settings
from django.contrib.auth import authenticate
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from intentguard.accounts.models import User
from intentguard.audit.selectors import AuditFilters, audit_events_of
from intentguard.audit.services import record
from intentguard.core.db import violated_constraint
from intentguard.core.errors import ConflictError, ForbiddenError, InvalidInputError, NotFoundError
from intentguard.core.mail import smtp_code
from intentguard.core.tenancy import org_scope, system_scope
from intentguard.domain.audit import AuditAction, AuditActor, changes_between
from intentguard.domain.auth import KEY_ALLOWED_PERMISSIONS, Permission
from intentguard.domain.identity import is_supported_region
from intentguard.orgs.context import Actor, ApiKeyActor, SystemActor, actor_allows, audit_actor
from intentguard.orgs.models import (
    KEY_PREFIX,
    ApiKey,
    DataOrigin,
    Invitation,
    Membership,
    Organization,
    Role,
    ValidationPolicy,
)
from intentguard.orgs.selectors import (
    api_key_by_prefix,
    api_keys_of,
    hash_token,
    invitation_by_token,
    membership_for,
    organization_by_slug,
    owner_count,
    pending_invitations_of,
)

if TYPE_CHECKING:
    from intentguard.audit.models import AuditEvent

log = structlog.get_logger(__name__)

INVITATION_TTL = timedelta(days=7)
BOOTSTRAP_ACTOR = AuditActor.system("bootstrap")
ACTIVE_ORG_SESSION_KEY = "active_org_id"
# Two creates with one slug both pass the check; the later insert hits this
# (Postgres' name for the constraint `Organization.slug`'s unique=True makes).
SLUG_TAKEN = "orgs_organization_slug_key"
# Two accepts that both find no account for one email both create it; the later
# insert hits this (the constraint `User.email`'s unique=True makes).
USER_EMAIL_TAKEN = "accounts_user_email_key"


def require[A: Membership | ApiKeyActor | SystemActor](
    actor: A | None, permission: Permission
) -> A:
    """The actor (a member, an API key or the system) if it holds the permission."""
    if actor is None or not actor_allows(actor, permission):
        raise ForbiddenError(f"Requires {permission.value}")
    return actor


# ---- organizations ------------------------------------------------------------


def _check_region(code: str) -> str:
    if not is_supported_region(code):
        raise InvalidInputError(f"{code!r} is not a supported phone region (ISO 3166-1 alpha-2)")
    return code


def _slug_taken(slug: str) -> ConflictError:
    return ConflictError(f"An organization with slug {slug!r} already exists")


def create_organization(
    *,
    name: str,
    slug: str,
    owner: User,
    default_region: str = "IN",
    audit_as: AuditActor | None = None,
) -> Organization:
    """The organization, its owner's membership and its `org.created` event, written in
    one transaction. The event names the new owner, or `audit_as` (the bootstrap
    command names the system).

    A slug that another request took after the check is refused exactly like a
    slug taken before it.
    """
    # No organization's scope can hold this: the organization does not exist yet, and the
    # slug check reads every organization's (ADR-0039).
    with system_scope("creating an organization: none exists yet to scope the writes to"):
        if organization_by_slug(slug) is not None:
            raise _slug_taken(slug)
        try:
            return _insert_organization(
                name=name,
                slug=slug,
                owner=owner,
                default_region=default_region,
                audit_as=audit_as,
            )
        except IntegrityError as exc:
            if violated_constraint(exc) != SLUG_TAKEN:
                raise
    # Another request created this slug after the check above; this attempt rolled back.
    raise _slug_taken(slug)


@transaction.atomic
def _insert_organization(
    *, name: str, slug: str, owner: User, default_region: str, audit_as: AuditActor | None
) -> Organization:
    org = Organization.objects.create(
        name=name, slug=slug, default_region=_check_region(default_region)
    )
    membership = Membership.objects.create(org=org, user=owner, role=Role.OWNER)
    record(
        org=org,
        actor=audit_as or audit_actor(membership),
        action=AuditAction.ORG_CREATED,
        subject_type="organization",
        subject_id=org.pk,
        subject_label=org.slug,
        context={"default_region": org.default_region, "owner_user_id": str(owner.pk)},
    )
    return org


def _org_settings(org: Organization) -> dict[str, object]:
    return {
        "name": org.name,
        "default_region": org.default_region,
        "validation_policy": org.validation_policy,
        "retention_days": org.retention_days,
        "review_sla_hours": org.review_sla_hours,
        "training_consent": org.training_consent,
        "data_origin": org.data_origin,
        "mask_pii": org.mask_pii,
        "inbox_enabled": org.inbox_enabled,
    }


@transaction.atomic
def update_organization(
    *,
    membership: Membership,
    name: str | None = None,
    default_region: str | None = None,
    validation_policy: str | None = None,
    retention_days: int | None = None,
    review_sla_hours: int | None = None,
    training_consent: bool | None = None,
    data_origin: str | None = None,
    mask_pii: bool | None = None,
    inbox_enabled: bool | None = None,
) -> Organization:
    """The organization's new settings and their `org.updated` event. The row is read
    again under its lock, so the event records what this update changed against what
    any update before it left; a request that changes nothing writes nothing."""
    require(membership, Permission.ORG_UPDATE)
    if validation_policy is not None and validation_policy not in ValidationPolicy.values:
        raise InvalidInputError(f"Unknown validation policy {validation_policy!r}")
    if data_origin is not None and data_origin not in DataOrigin.values:
        raise InvalidInputError(f"Unknown data origin {data_origin!r}")
    given = {
        "name": name,
        "validation_policy": validation_policy,
        "training_consent": training_consent,
        "data_origin": data_origin,
        "mask_pii": mask_pii,  # forward-only: stored text is never rewritten
        "inbox_enabled": inbox_enabled,
    }
    requested: dict[str, object] = {f: value for f, value in given.items() if value is not None}
    if default_region is not None:
        requested["default_region"] = _check_region(default_region)
    if retention_days is not None:
        requested["retention_days"] = retention_days or None  # 0 clears the window
    if review_sla_hours is not None:
        requested["review_sla_hours"] = review_sla_hours or None  # 0 disables the SLA
    org = Organization.objects.select_for_update(no_key=True).get(pk=membership.org_id)
    before = _org_settings(org)
    changes = changes_between(before, {**before, **requested})
    if not changes:
        return org
    for field in changes:
        setattr(org, field, requested[field])
    org.save(update_fields=[*changes, "updated_at"])
    record(
        org=org,
        actor=audit_actor(membership),
        action=AuditAction.ORG_UPDATED,
        subject_type="organization",
        subject_id=org.pk,
        subject_label=org.slug,
        changes=changes,
    )
    return org


def record_inbox_scan(org_id: uuid.UUID, at: datetime) -> None:
    """When discovery last read the organization's inbox (ADR-0027): bookkeeping the
    Inbox card shows, not a setting, so no event. A later scan's time is never
    overwritten by an earlier one's."""
    Organization.objects.filter(pk=org_id).filter(
        Q(inbox_scanned_at__isnull=True) | Q(inbox_scanned_at__lt=at)
    ).update(inbox_scanned_at=at, updated_at=timezone.now())


# ---- members ------------------------------------------------------------------


def _lock_organization(org_id: uuid.UUID) -> None:
    """Lock the organization's row FOR NO KEY UPDATE until the transaction ends.

    A change that must leave the organization an owner takes this lock before it reads
    the members, and an invitation takes it before it supersedes the address's pending
    invitations. Two such writes then run one after the other, and the second reads
    what the first committed (READ COMMITTED reads afresh at every statement): the
    owners the first change left, or the invitation the first one issued, which the
    second supersedes. Nothing else orders two invitations to one address: no
    constraint makes a pending (organization, email) unique, and a supersede that
    starts before the other invitation's insert commits never sees that invitation.

    NO KEY UPDATE, not UPDATE: it does not conflict with the KEY SHARE lock that an
    insert of an org-scoped row takes on the organization when its deferred foreign
    key is checked at commit, so such inserts neither wait for it nor deadlock with it.
    An accept's membership insert is one of them: an invitation that holds this lock
    while it waits for the invitation row an accept holds lets that accept commit, so
    the two cannot deadlock.
    """
    Organization.objects.select_for_update(no_key=True).filter(pk=org_id).exists()


def _target_member(org_id: uuid.UUID, membership_id: uuid.UUID) -> Membership:
    target = (
        Membership.objects.select_related("user", "org")
        .filter(org_id=org_id, pk=membership_id)
        .first()
    )
    if target is None:
        raise NotFoundError("Member not found")
    return target


@transaction.atomic
def change_member_role(*, actor: Membership, membership_id: uuid.UUID, role: str) -> Membership:
    require(actor, Permission.MEMBERS_MANAGE)
    if role not in Role.values:
        raise InvalidInputError(f"Unknown role {role!r}")
    _lock_organization(actor.org_id)  # before the target and the owners are read
    target = _target_member(actor.org_id, membership_id)
    if Role.OWNER in (role, target.role) and actor.role != Role.OWNER:
        raise ForbiddenError("Only an owner can grant or remove the owner role")
    if target.role == Role.OWNER and role != Role.OWNER and owner_count(target.org) <= 1:
        raise ConflictError("An organization must keep at least one owner")
    if target.role == role:
        return target
    changes = changes_between({"role": target.role}, {"role": role})
    target.role = role
    target.save(update_fields=["role", "updated_at"])
    _record_member(actor, target, AuditAction.MEMBER_ROLE_CHANGED, changes=changes)
    return target


@transaction.atomic
def remove_member(*, actor: Membership, membership_id: uuid.UUID) -> None:
    require(actor, Permission.MEMBERS_MANAGE)
    _lock_organization(actor.org_id)  # before the target and the owners are read
    target = _target_member(actor.org_id, membership_id)
    if target.role == Role.OWNER and actor.role != Role.OWNER:
        raise ForbiddenError("Only an owner can remove an owner")
    if target.role == Role.OWNER and owner_count(target.org) <= 1:
        raise ConflictError("An organization must keep at least one owner")
    target_id = target.pk
    target.delete()
    _record_member(actor, target, AuditAction.MEMBER_REMOVED, subject_id=target_id)


def _record_member(
    actor: Membership,
    target: Membership,
    action: AuditAction,
    *,
    changes: dict[str, dict[str, object]] | None = None,
    subject_id: uuid.UUID | None = None,
) -> None:
    """A membership's event, labelled with the member's email: the organization's own
    users appear by email in the trail, its customers never do."""
    record(
        org=actor.org,
        actor=audit_actor(actor),
        action=action,
        subject_type="membership",
        subject_id=subject_id or target.pk,
        subject_label=target.user.email,
        changes=changes,
        context={"role": target.role},
    )


def set_active_org(*, session: object, membership: Membership) -> None:
    """Remember the active organization in the Django session (a dict-like)."""
    session[ACTIVE_ORG_SESSION_KEY] = str(membership.org_id)  # type: ignore[index]


# ---- invitations --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class IssuedInvitation:
    invitation: Invitation
    token: str  # shown once, embedded in the email link


def invitation_link(token: str) -> str:
    frontend = str(settings.HEADLESS_FRONTEND_URLS["account_signup"]).rsplit("/signup", 1)[0]
    return f"{frontend}/signup?token={token}"


def _send_invitation_email(invitation: Invitation, token: str) -> None:
    link = invitation_link(token)
    try:
        send_mail(
            subject=f"You are invited to {invitation.org.name} on IntentGuard",
            message=(
                f"You have been invited to join {invitation.org.name} as {invitation.role}.\n\n"
                f"Accept the invitation: {link}\n\nThe link expires in 7 days."
            ),
            from_email=None,
            recipient_list=[invitation.email],
        )
    except Exception as exc:
        # SMTP errors quote the recipient's address in their message and args, so the
        # log names the error's type and reply code and never renders the exception.
        log.error(
            "invitation_email_failed",
            invitation_id=str(invitation.pk),
            error_type=type(exc).__name__,
            smtp_code=smtp_code(exc),
        )


def _revoke_pending(org: Organization, **lookups: object) -> int:
    """Revoke the organization's matching invitations that are still pending when the
    UPDATE reaches them; how many it revoked.

    One UPDATE filtered on pending: a row that an accept holds is updated only once the
    accept commits, and Postgres then checks the filter again against the accepted row
    and leaves it alone, so no invitation ends up both accepted and revoked.
    """
    now = timezone.now()
    return pending_invitations_of(org).filter(**lookups).update(revoked_at=now, updated_at=now)


@transaction.atomic
def invite_member(*, actor: Membership, email: str, role: str) -> IssuedInvitation:
    require(actor, Permission.MEMBERS_MANAGE)
    email = email.strip().lower()
    if role not in Role.values:
        raise InvalidInputError(f"Unknown role {role!r}")
    if role == Role.OWNER and actor.role != Role.OWNER:
        raise ForbiddenError("Only an owner can invite an owner")
    # One live invitation per email. The organization's lock comes first: a second
    # invitation to the address waits for this one to commit, then supersedes its
    # invitation too (unlocked, it superseded what it read before this one's insert, and
    # both stayed pending). The lock lets an accept commit, so waiting below for an
    # accept in flight cannot deadlock (see _lock_organization).
    # The pending ones are superseded before the member check: superseding waits for an
    # accept in flight and skips its invitation, so the check then sees the member that
    # accept made, and refusing rolls the superseding back. Checked first, a member
    # joining meanwhile would keep the old invitation's role while the new invitation
    # stayed pending.
    _lock_organization(actor.org_id)
    superseded = _revoke_pending(actor.org, email=email)
    if Membership.objects.filter(org=actor.org, user__email__iexact=email).exists():
        raise ConflictError("This person is already a member")
    token = secrets.token_urlsafe(32)
    invitation = Invitation.objects.create(
        org=actor.org,
        email=email,
        role=role,
        token_hash=hash_token(token),
        invited_by=actor.user,
        expires_at=timezone.now() + INVITATION_TTL,
    )
    _record_invitation(
        audit_actor(actor),
        invitation,
        AuditAction.INVITATION_CREATED,
        context={"role": role, "superseded": superseded},
    )
    transaction.on_commit(lambda: _send_invitation_email(invitation, token))
    return IssuedInvitation(invitation=invitation, token=token)


def audit_events_for(*, actor: Membership, filters: AuditFilters) -> QuerySet[AuditEvent]:
    """The organization's audit trail, for owners and admins (`audit.view`, which no API
    key holds)."""
    require(actor, Permission.AUDIT_VIEW)
    return audit_events_of(actor.org, filters)


def pending_invitations_for(*, actor: Actor) -> QuerySet[Invitation]:
    """The organization's pending invitations, for whoever may issue and revoke them.

    Each names the invitee's email, so listing them takes members.manage like those
    writes do; no API key holds it (`KEY_ALLOWED_PERMISSIONS`).
    """
    require(actor, Permission.MEMBERS_MANAGE)
    return pending_invitations_of(actor.org)


@transaction.atomic
def revoke_invitation(*, actor: Membership, invitation_id: uuid.UUID) -> Invitation:
    """Revoke a pending invitation. One no longer pending (accepted, revoked or
    superseded) is left as it is, and the answer is the same. An accept that holds the
    invitation commits first, and the revoke then finds it accepted."""
    require(actor, Permission.MEMBERS_MANAGE)
    revoked = _revoke_pending(actor.org, pk=invitation_id)
    invitation = Invitation.objects.filter(org=actor.org, pk=invitation_id).first()
    if invitation is None:
        raise NotFoundError("Invitation not found")
    if revoked:
        _record_invitation(audit_actor(actor), invitation, AuditAction.INVITATION_REVOKED)
    return invitation


def _record_invitation(
    actor: AuditActor,
    invitation: Invitation,
    action: AuditAction,
    *,
    context: dict[str, object] | None = None,
) -> None:
    """An invitation's event, labelled with the invitee's email (a user to be, not a
    customer)."""
    record(
        org=invitation.org,
        actor=actor,
        action=action,
        subject_type="invitation",
        subject_id=invitation.pk,
        subject_label=invitation.email,
        context=context,
    )


def _still_pending(invitation: Invitation | None) -> Invitation:
    """The invitation, if it can still be accepted. Unknown, used, revoked and
    superseded tokens are refused alike; an expired one says it expired."""
    if invitation is None or not invitation.is_pending:
        raise NotFoundError("This invitation is no longer valid")
    if invitation.expires_at < timezone.now():
        raise NotFoundError("This invitation has expired")
    return invitation


def pending_invitation_for_token(raw: str) -> Invitation:
    """The pending invitation a token names, read without a lock: looking an
    invitation up writes nothing."""
    return _still_pending(invitation_by_token(raw))


@dataclass(frozen=True, slots=True)
class AcceptedInvitation:
    user: User
    membership: Membership
    created_account: bool


def accept_invitation(*, token: str, password: str, display_name: str = "") -> AcceptedInvitation:
    """Join the invitation's organization, with a new account if its email has none.

    The invitation's row is locked before it is checked and stays locked until the
    transaction ends, so a token is used once. A concurrent accept, revoke or
    superseding invitation either commits first, and this accept is refused as for a
    used, revoked or superseded token, or waits for this one and finds the invitation
    accepted.

    An account that another request created for the email after the check (an
    invitation to another organization, accepted at the same moment) is met as the
    check would have met it: this attempt rolls back, and accepting once more joins
    with that account if the password is its password.

    The token is looked up in `auth` scope, which finds the organization; everything
    after it, the locked read included, runs in that organization's scope (ADR-0039).
    """
    invitation = _still_pending(invitation_by_token(token))
    with org_scope(invitation.org_id):
        try:
            return _accept_invitation(token=token, password=password, display_name=display_name)
        except IntegrityError as exc:
            if violated_constraint(exc) != USER_EMAIL_TAKEN:
                raise
        return _accept_invitation(token=token, password=password, display_name=display_name)


@transaction.atomic
def _accept_invitation(*, token: str, password: str, display_name: str) -> AcceptedInvitation:
    invitation = _still_pending(invitation_by_token(token, for_update=True))
    existing = User.objects.filter(email__iexact=invitation.email).first()
    created = False
    if existing is None:
        user = User.objects.create_user(
            email=invitation.email, password=password, display_name=display_name.strip()
        )
        EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
        created = True
    else:
        if authenticate(username=existing.email, password=password) is None:
            raise InvalidInputError("This email already has an account; use its password to accept")
        user = existing
    membership, _ = Membership.objects.get_or_create(
        org=invitation.org, user=user, defaults={"role": invitation.role}
    )
    invitation.accepted_at = timezone.now()
    invitation.accepted_by = user
    invitation.save(update_fields=["accepted_at", "accepted_by", "updated_at"])
    _record_invitation(
        audit_actor(membership),
        invitation,
        AuditAction.INVITATION_ACCEPTED,
        context={
            "membership_id": str(membership.pk),
            "role": membership.role,
            "created_account": created,
        },
    )
    return AcceptedInvitation(user=user, membership=membership, created_account=created)


# ---- api keys -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class IssuedApiKey:
    api_key: ApiKey
    secret: str  # full "ig_<prefix>_<secret>" shown once


@transaction.atomic
def issue_api_key(
    *, org: Organization, name: str, scopes: list[str], created_by: User | None
) -> IssuedApiKey:
    allowed = {p.value for p in KEY_ALLOWED_PERMISSIONS}
    unknown = [s for s in scopes if s not in allowed]
    if unknown:
        raise InvalidInputError(f"Unknown or disallowed scopes: {', '.join(sorted(unknown))}")
    prefix = secrets.token_hex(4)
    secret = secrets.token_urlsafe(32)
    full = f"{KEY_PREFIX}_{prefix}_{secret}"
    api_key = ApiKey.objects.create(
        org=org,
        name=name,
        prefix=prefix,
        key_hash=hash_token(full),
        scopes=scopes,
        created_by=created_by,
    )
    return IssuedApiKey(api_key=api_key, secret=full)


def api_keys_for(*, actor: Actor) -> QuerySet[ApiKey]:
    """The organization's API keys (revoked ones too), for whoever may create and revoke
    them: api_keys.manage, which no API key holds (`KEY_ALLOWED_PERMISSIONS`)."""
    require(actor, Permission.API_KEYS_MANAGE)
    return api_keys_of(actor.org)


@transaction.atomic
def create_api_key(*, actor: Membership, name: str, scopes: list[str]) -> IssuedApiKey:
    require(actor, Permission.API_KEYS_MANAGE)
    issued = issue_api_key(org=actor.org, name=name, scopes=scopes, created_by=actor.user)
    _record_api_key(
        actor,
        issued.api_key,
        AuditAction.API_KEY_CREATED,
        context={"name": name, "scopes": list(scopes)},
    )
    return issued


def _record_api_key(
    actor: Membership,
    api_key: ApiKey,
    action: AuditAction,
    *,
    context: dict[str, object] | None = None,
) -> None:
    """A key's event, labelled with its prefix, which names it without its secret."""
    record(
        org=actor.org,
        actor=audit_actor(actor),
        action=action,
        subject_type="api_key",
        subject_id=api_key.pk,
        subject_label=f"{KEY_PREFIX}_{api_key.prefix}",
        context=context,
    )


def find_api_key(raw: str) -> ApiKey | None:
    """The active key a presented secret is, or None: the lookup, in `auth` scope
    (`api_key_by_prefix`), then a constant-time compare. It writes nothing: `auth` scope
    never does, and the caller records the use once it is in the key's organization's
    scope (`record_api_key_use`)."""
    parts = raw.split("_", 2)
    if len(parts) != 3 or parts[0] != KEY_PREFIX:
        return None
    candidate = api_key_by_prefix(parts[1])
    if candidate is None or not hmac.compare_digest(candidate.key_hash, hash_token(raw)):
        return None
    return candidate


def record_api_key_use(api_key: ApiKey) -> None:
    """`last_used_at`, written in the scope of the key's organization, which the caller
    has entered."""
    ApiKey.objects.filter(pk=api_key.pk).update(last_used_at=timezone.now())


def revoke_api_key(api_key: ApiKey) -> ApiKey:
    if api_key.revoked_at is None:
        api_key.revoked_at = timezone.now()
        api_key.save(update_fields=["revoked_at", "updated_at"])
    return api_key


@transaction.atomic
def revoke_api_key_for(*, actor: Membership, api_key_id: uuid.UUID) -> ApiKey:
    """Revoke an active key, with its `api_key.revoked` event. One UPDATE filtered on
    active keys: a revoke that meets another waits for it, then finds the key revoked
    and records nothing, as for a key revoked before."""
    require(actor, Permission.API_KEYS_MANAGE)
    keys = ApiKey.objects.filter(org=actor.org, pk=api_key_id)
    now = timezone.now()
    revoked = keys.filter(revoked_at__isnull=True).update(revoked_at=now, updated_at=now)
    api_key = keys.first()
    if api_key is None:
        raise NotFoundError("API key not found")
    if revoked:
        _record_api_key(actor, api_key, AuditAction.API_KEY_REVOKED)
    return api_key


def bootstrap(
    *,
    email: str,
    password: str,
    org_name: str,
    org_slug: str,
    reviewer_email: str | None = None,
    reviewer_password: str | None = None,
) -> tuple[User, Organization]:
    """Idempotent first-run setup: a superuser with a verified email owning one
    organization, and, when asked, a reviewer with a verified email in it (the review
    journey signs in as one)."""
    with transaction.atomic():
        user = User.objects.filter(email__iexact=email).first()
        if user is None:
            user = User.objects.create_superuser(email=email, password=password)
        EmailAddress.objects.get_or_create(
            user=user, email=user.email, defaults={"verified": True, "primary": True}
        )
        org = Organization.objects.filter(slug=org_slug).first()
        if org is None:
            org = create_organization(
                name=org_name, slug=org_slug, owner=user, audit_as=BOOTSTRAP_ACTOR
            )
        elif membership_for(user, org) is None:
            _bootstrap_membership(org, user, Role.OWNER)
        if reviewer_email and reviewer_password:
            reviewer = User.objects.filter(email__iexact=reviewer_email).first()
            if reviewer is None:
                reviewer = User.objects.create_user(
                    email=reviewer_email, password=reviewer_password
                )
            EmailAddress.objects.get_or_create(
                user=reviewer, email=reviewer.email, defaults={"verified": True, "primary": True}
            )
            if membership_for(reviewer, org) is None:
                _bootstrap_membership(org, reviewer, Role.REVIEWER)
    return user, org


def _bootstrap_membership(org: Organization, user: User, role: str) -> Membership:
    membership = Membership.objects.create(org=org, user=user, role=role)
    record(
        org=org,
        actor=BOOTSTRAP_ACTOR,
        action=AuditAction.MEMBER_ADDED,
        subject_type="membership",
        subject_id=membership.pk,
        subject_label=user.email,
        context={"role": membership.role},
    )
    return membership


# ---- LLM providers and egress consent (ADR-0036) ------------------------------------------
# A module of this package, imported once the helpers it uses (`require`,
# `_lock_organization`) are defined; callers use the names bound here.
from intentguard.orgs.services import llm as _llm  # noqa: E402

ConsentMissingError = _llm.ConsentMissingError
CredentialLabelTakenError = _llm.CredentialLabelTakenError
CredentialRevokedError = _llm.CredentialRevokedError
EndpointInvalidError = _llm.EndpointInvalidError
HostNotAllowedError = _llm.HostNotAllowedError
LlmUnavailableError = _llm.LlmUnavailableError
SlugMismatchError = _llm.SlugMismatchError
allowed_hosts = _llm.allowed_hosts
check_consent = _llm.check_consent
checked_endpoint = _llm.checked_endpoint
consents_for = _llm.consents_for
create_credential = _llm.create_credential
credential_secret = _llm.credential_secret
credentials_for = _llm.credentials_for
grant_consent = _llm.grant_consent
note_credential_used = _llm.note_credential_used
revoke_consent = _llm.revoke_consent
revoke_credential = _llm.revoke_credential
rotate_credentials = _llm.rotate_credentials
secret_prefix = _llm.secret_prefix
still_allowed = _llm.still_allowed

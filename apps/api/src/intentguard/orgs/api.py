"""Routers: /me (session only), /orgs (session or API key), /invitations (public accept flow).

An invitation token is a credential, so the accept flow takes it in the request body,
never in a URL (ADR-0015). Accepting signs the browser in, so it checks CSRF itself:
the invitations router has no auth class, and Ninja checks CSRF only inside session
auth.
"""

from __future__ import annotations

import uuid

from django.contrib.auth import login
from django.http import HttpRequest
from ninja import Query, Router, Status
from ninja.errors import HttpError
from ninja.utils import check_csrf

from intentguard.audit.selectors import AuditFilters
from intentguard.core.auth import session_auth
from intentguard.core.envelope import Envelope, ok
from intentguard.core.errors import NotFoundError
from intentguard.core.pagination import paginate
from intentguard.core.throttling import ActorRateThrottle
from intentguard.domain.audit import ActorKind, AuditAction
from intentguard.orgs import selectors, services
from intentguard.orgs.auth import api_key_auth
from intentguard.orgs.context import current_actor, current_membership, current_org, current_user
from intentguard.orgs.models import CONSENT_STATEMENT, CONSENT_STATEMENT_VERSION, Membership
from intentguard.orgs.schemas import (
    ActiveOrgIn,
    ApiKeyCreatedOut,
    ApiKeyIn,
    ApiKeyOut,
    AuditEventPage,
    EgressConsentIn,
    EgressConsentOut,
    EgressConsentRevokeIn,
    EgressConsentsOut,
    InvitationAcceptIn,
    InvitationIn,
    InvitationOut,
    InvitationPublicOut,
    InvitationTokenIn,
    MemberOut,
    MemberRoleIn,
    MeOut,
    OrgCreateIn,
    OrgOut,
    OrgUpdateIn,
)

me_router = Router(tags=["me"], auth=session_auth)
orgs_router = Router(tags=["orgs"], auth=[session_auth, api_key_auth])
invitations_router = Router(tags=["invitations"], auth=None)


def _me(request: HttpRequest) -> MeOut:
    user = current_user(request)
    memberships = selectors.memberships_for_user(user)
    active = getattr(request, "membership", None)
    return MeOut(
        user=user,  # type: ignore[arg-type]
        memberships=memberships,  # type: ignore[arg-type]
        active_membership_id=active.pk if active else None,
    )


@me_router.get("", response=Envelope[MeOut], operation_id="me_get", summary="Current user")
def me(request: HttpRequest) -> Envelope[MeOut]:
    return ok(_me(request))


@me_router.post(
    "/active-org", response=Envelope[MeOut], operation_id="me_set_active_org", summary="Switch org"
)
def set_active_org(request: HttpRequest, payload: ActiveOrgIn) -> Envelope[MeOut]:
    user = current_user(request)
    membership = selectors.membership_for(user, payload.org_id)
    if membership is None:
        raise NotFoundError("You are not a member of that organization")
    services.set_active_org(session=request.session, membership=membership)
    request.membership = membership  # type: ignore[attr-defined]
    return ok(_me(request))


@orgs_router.post(
    "", response={201: Envelope[OrgOut]}, auth=session_auth, operation_id="orgs_create"
)
def create_org(request: HttpRequest, payload: OrgCreateIn) -> Status[Envelope[OrgOut]]:
    user = current_user(request)
    org = services.create_organization(
        name=payload.name, slug=payload.slug, owner=user, default_region=payload.default_region
    )
    membership = selectors.membership_for(user, org)
    assert membership is not None  # noqa: S101 - created a line above
    services.set_active_org(session=request.session, membership=membership)
    return Status(201, ok(OrgOut.from_orm(org)))


@orgs_router.get("/current", response=Envelope[OrgOut], operation_id="orgs_current")
def current_org_view(request: HttpRequest) -> Envelope[OrgOut]:
    return ok(OrgOut.from_orm(current_org(request)))


@orgs_router.patch(
    "/current", response=Envelope[OrgOut], auth=session_auth, operation_id="orgs_update"
)
def update_org(request: HttpRequest, payload: OrgUpdateIn) -> Envelope[OrgOut]:
    org = services.update_organization(
        membership=current_membership(request),
        name=payload.name,
        default_region=payload.default_region,
        validation_policy=payload.validation_policy,
        retention_days=payload.retention_days,
        review_sla_hours=payload.review_sla_hours,
        training_consent=payload.training_consent,
        data_origin=payload.data_origin,
        mask_pii=payload.mask_pii,
        inbox_enabled=payload.inbox_enabled,
    )
    return ok(OrgOut.from_orm(org))


@orgs_router.get(
    "/current/members", response=Envelope[list[MemberOut]], operation_id="members_list"
)
def list_members(request: HttpRequest) -> Envelope[list[MemberOut]]:
    org = current_org(request)
    return ok([MemberOut.from_orm(m) for m in selectors.members_of(org)])


@orgs_router.patch(
    "/current/members/{membership_id}",
    response=Envelope[MemberOut],
    auth=session_auth,
    operation_id="members_set_role",
)
def set_member_role(
    request: HttpRequest, membership_id: uuid.UUID, payload: MemberRoleIn
) -> Envelope[MemberOut]:
    member = services.change_member_role(
        actor=current_membership(request), membership_id=membership_id, role=payload.role
    )
    return ok(MemberOut.from_orm(member))


@orgs_router.delete(
    "/current/members/{membership_id}",
    response={204: None},
    auth=session_auth,
    operation_id="members_remove",
)
def remove_member(request: HttpRequest, membership_id: uuid.UUID) -> Status[None]:
    services.remove_member(actor=current_membership(request), membership_id=membership_id)
    return Status(204, None)


@orgs_router.get(
    "/current/invitations",
    response=Envelope[list[InvitationOut]],
    operation_id="invitations_list",
    description="Pending invitations, each with the invitee's email. Requires members.manage "
    "(owners and admins); API keys never hold it.",
)
def list_invitations(request: HttpRequest) -> Envelope[list[InvitationOut]]:
    invitations = services.pending_invitations_for(actor=current_actor(request))
    return ok([InvitationOut.from_orm(i) for i in invitations])


@orgs_router.post(
    "/current/invitations",
    response={201: Envelope[InvitationOut]},
    auth=session_auth,
    operation_id="invitations_create",
)
def create_invitation(
    request: HttpRequest, payload: InvitationIn
) -> Status[Envelope[InvitationOut]]:
    issued = services.invite_member(
        actor=current_membership(request), email=str(payload.email), role=payload.role
    )
    return Status(201, ok(InvitationOut.from_orm(issued.invitation)))


@orgs_router.delete(
    "/current/invitations/{invitation_id}",
    response={204: None},
    auth=session_auth,
    operation_id="invitations_revoke",
)
def revoke_invitation(request: HttpRequest, invitation_id: uuid.UUID) -> Status[None]:
    services.revoke_invitation(actor=current_membership(request), invitation_id=invitation_id)
    return Status(204, None)


@orgs_router.get(
    "/current/api-keys",
    response=Envelope[list[ApiKeyOut]],
    operation_id="api_keys_list",
    description="The organization's API keys, revoked ones included. Requires api_keys.manage "
    "(owners and admins); API keys never hold it.",
)
def list_api_keys(request: HttpRequest) -> Envelope[list[ApiKeyOut]]:
    api_keys = services.api_keys_for(actor=current_actor(request))
    return ok([ApiKeyOut.from_orm(k) for k in api_keys])


@orgs_router.post(
    "/current/api-keys",
    response={201: Envelope[ApiKeyCreatedOut]},
    auth=session_auth,
    operation_id="api_keys_create",
)
def create_api_key(request: HttpRequest, payload: ApiKeyIn) -> Status[Envelope[ApiKeyCreatedOut]]:
    issued = services.create_api_key(
        actor=current_membership(request), name=payload.name, scopes=payload.scopes
    )
    out = ApiKeyCreatedOut(**ApiKeyOut.from_orm(issued.api_key).model_dump(), secret=issued.secret)
    return Status(201, ok(out))


@orgs_router.delete(
    "/current/api-keys/{api_key_id}",
    response={204: None},
    auth=session_auth,
    operation_id="api_keys_revoke",
)
def revoke_api_key(request: HttpRequest, api_key_id: uuid.UUID) -> Status[None]:
    services.revoke_api_key_for(actor=current_membership(request), api_key_id=api_key_id)
    return Status(204, None)


@orgs_router.get(
    "/current/audit-events",
    response=Envelope[AuditEventPage],
    auth=session_auth,
    throttle=[ActorRateThrottle("read")],
    operation_id="audit_events_list",
    summary="Audit trail",
    description="The organization's audit events, newest first. Owners and admins only "
    "(audit.view); not open to API keys.",
)
def list_audit_events(
    request: HttpRequest,
    action: AuditAction | None = Query(default=None),
    subject_type: str | None = Query(default=None, max_length=32),
    subject_id: uuid.UUID | None = Query(default=None),
    actor_kind: ActorKind | None = Query(default=None),
    actor_user_id: uuid.UUID | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[AuditEventPage]:
    filters = AuditFilters(
        action=action,
        subject_type=subject_type,
        subject_id=subject_id,
        actor_kind=actor_kind,
        actor_user_id=actor_user_id,
    )
    events = services.audit_events_for(actor=current_membership(request), filters=filters)
    page = paginate(events, cursor=cursor, limit=limit)
    return ok(AuditEventPage(items=page.items, next_cursor=page.next_cursor))  # type: ignore[arg-type]


# ---- egress consent (ADR-0036) -------------------------------------------------------------
CONSENT_DESCRIPTION = (
    "An owner's consent to send text to a host, per host, under the current consent "
    "statement (`statement`, `statement_version`): a consent to an older statement no "
    "longer stands (`stands` false). Session only (API keys are refused) and throttled."
)


def _consents(membership: Membership) -> EgressConsentsOut:
    rows = services.consents_for(actor=membership)
    return EgressConsentsOut(
        items=[EgressConsentOut.from_orm(row) for row in rows],
        statement_version=CONSENT_STATEMENT_VERSION,
        statement=CONSENT_STATEMENT,
        allowed_hosts=services.allowed_hosts(),
    )


@orgs_router.get(
    "/current/egress-consents",
    response=Envelope[EgressConsentsOut],
    auth=session_auth,
    throttle=[ActorRateThrottle("read")],
    operation_id="egress_consents_list",
    summary="Each host's consent state and the hosts the operator allows",
    description=f"{CONSENT_DESCRIPTION} Requires credentials.manage (owners and admins).",
)
def list_egress_consents(request: HttpRequest) -> Envelope[EgressConsentsOut]:
    return ok(_consents(current_membership(request)))


@orgs_router.post(
    "/current/egress-consents",
    response=Envelope[EgressConsentOut],
    auth=session_auth,
    throttle=[ActorRateThrottle("write")],
    operation_id="egress_consents_grant",
    summary="Consent to sending text to a host (egress.consent: owners)",
    description=(
        f"{CONSENT_DESCRIPTION} The owner types the organization's slug (422 "
        "`slug_mismatch`); the host is `host:port` on the operator's allowlist (422 "
        "`host_not_allowed`). Granting what is granted writes nothing and answers the "
        "standing consent."
    ),
)
def grant_egress_consent(
    request: HttpRequest, payload: EgressConsentIn
) -> Envelope[EgressConsentOut]:
    row = services.grant_consent(
        actor=current_membership(request),
        host=payload.host,
        slug=payload.slug,
        provider=payload.provider,
    )
    return ok(EgressConsentOut.from_orm(selectors.consent_row(row)))


@orgs_router.post(
    "/current/egress-consents/revoke",
    response=Envelope[EgressConsentOut | None],
    auth=session_auth,
    throttle=[ActorRateThrottle("write")],
    operation_id="egress_consents_revoke",
    summary="Withdraw consent for a host (egress.consent: owners)",
    description=(
        "Every later call to the host is refused (`llm_consent_missing`): the worker checks "
        "consent before each call. Revoking what is not granted writes nothing and "
        "answers the host's state (null when it never had one)."
    ),
)
def revoke_egress_consent(
    request: HttpRequest, payload: EgressConsentRevokeIn
) -> Envelope[EgressConsentOut | None]:
    row = services.revoke_consent(actor=current_membership(request), host=payload.host)
    return ok(EgressConsentOut.from_orm(selectors.consent_row(row)) if row is not None else None)


@invitations_router.post(
    "/lookup",
    response=Envelope[InvitationPublicOut],
    operation_id="invitations_lookup",
    summary="Look up a pending invitation by its token",
)
def lookup_invitation(
    request: HttpRequest, payload: InvitationTokenIn
) -> Envelope[InvitationPublicOut]:
    # No CSRF check: a lookup writes nothing, and the signup page's Server Component
    # makes it without a CSRF token.
    invitation = services.pending_invitation_for_token(payload.token)
    return ok(
        InvitationPublicOut(
            org_name=invitation.org.name,
            email=invitation.email,
            role=invitation.role,
            expires_at=invitation.expires_at,
        )
    )


@invitations_router.post(
    "/accept",
    response=Envelope[MeOut],
    operation_id="invitations_accept",
    summary="Accept an invitation and sign in",
    description="Signs the browser in, so it checks CSRF as session auth does: send the "
    "CSRF cookie and its token in X-CSRFToken (GET /api/v1/csrf sets and returns them).",
)
def accept_invitation(request: HttpRequest, payload: InvitationAcceptIn) -> Envelope[MeOut]:
    # Without the check a cross-site form could sign a visitor's browser into an account
    # the attacker invited (login CSRF). The router has no auth class, and Ninja checks
    # CSRF only inside session auth, so the view refuses as SessionAuth does.
    if check_csrf(request) is not None:
        raise HttpError(403, "CSRF check Failed")
    accepted = services.accept_invitation(
        token=payload.token, password=payload.password, display_name=payload.display_name
    )
    login(request, accepted.user, backend="django.contrib.auth.backends.ModelBackend")
    services.set_active_org(session=request.session, membership=accepted.membership)
    request.membership = accepted.membership  # type: ignore[attr-defined]
    return ok(_me(request))


def membership_or_none(request: HttpRequest) -> Membership | None:
    return getattr(request, "membership", None)

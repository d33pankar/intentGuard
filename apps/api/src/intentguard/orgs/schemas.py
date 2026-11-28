"""Request and response schemas for the orgs slice."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from ninja import Schema
from pydantic import AliasChoices, EmailStr, Field


class UserOut(Schema):
    id: uuid.UUID
    email: str
    display_name: str
    is_staff: bool


REGION = r"^[A-Z]{2}$"


class OrgOut(Schema):
    id: uuid.UUID
    slug: str
    name: str
    default_region: str
    validation_policy: str
    retention_days: int | None
    # Review settings (ADR-0019): null SLA hours disables the SLA.
    review_sla_hours: int | None
    training_consent: bool
    data_origin: str
    # Masking (ADR-0024): phones and emails in new transcripts and notes stored masked.
    mask_pii: bool
    # Inbox discovery (ADR-0027): files dropped under the prefix in the object store are
    # ingested hourly while enabled; when the inbox was last read.
    inbox_enabled: bool
    inbox_prefix: str
    inbox_scanned_at: datetime | None
    created_at: datetime


class MembershipOut(Schema):
    id: uuid.UUID
    org: OrgOut
    role: str


class MeOut(Schema):
    user: UserOut
    memberships: list[MembershipOut]
    active_membership_id: uuid.UUID | None


class MemberOut(Schema):
    id: uuid.UUID
    user: UserOut
    role: str
    created_at: datetime


class OrgCreateIn(Schema):
    name: str = Field(min_length=2, max_length=200)
    slug: str = Field(min_length=2, max_length=64, pattern=r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
    default_region: str = Field(default="IN", pattern=REGION)


class OrgUpdateIn(Schema):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    default_region: str | None = Field(default=None, pattern=REGION)
    validation_policy: str | None = Field(default=None, pattern=r"^(standard|strict)$")
    # 0 keeps transcripts forever; otherwise 1..3650 days.
    retention_days: int | None = Field(default=None, ge=0, le=3650)
    # 0 disables the review SLA; otherwise 1..720 hours (30 days).
    review_sla_hours: int | None = Field(default=None, ge=0, le=720)
    training_consent: bool | None = None
    data_origin: str | None = Field(default=None, pattern=r"^(real|synthetic)$")
    mask_pii: bool | None = None
    inbox_enabled: bool | None = None


class ActiveOrgIn(Schema):
    org_id: uuid.UUID


class MemberRoleIn(Schema):
    role: str


class InvitationIn(Schema):
    email: EmailStr
    role: str = "analyst"


class InvitationOut(Schema):
    id: uuid.UUID
    email: str
    role: str
    invited_by: UserOut | None
    expires_at: datetime
    created_at: datetime


class InvitationPublicOut(Schema):
    org_name: str
    email: str
    role: str
    expires_at: datetime


# Secrets travel in request bodies or headers, never in URLs (ADR-0015).
class InvitationTokenIn(Schema):
    """An invitation token is a credential, so it travels in the request body, never in
    a URL."""

    token: str = Field(
        min_length=1, max_length=128, description="The token from the invitation link"
    )


class InvitationAcceptIn(InvitationTokenIn):
    password: str = Field(min_length=12, max_length=128)
    display_name: str = Field(default="", max_length=150)


class ApiKeyIn(Schema):
    name: str = Field(min_length=1, max_length=120)
    scopes: list[str] = Field(
        default_factory=list,
        description="Permissions the key may use (org.view, communications.ingest, "
        "catalog.manage); empty means org.view and communications.ingest",
    )


class ApiKeyOut(Schema):
    id: uuid.UUID
    name: str
    prefix: str
    scopes: list[str]
    created_by: UserOut | None
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class ApiKeyCreatedOut(ApiKeyOut):
    secret: str = Field(description="Shown once; store it now")


class AuditEventOut(Schema):
    id: uuid.UUID
    created_at: datetime
    action: str
    subject_type: str
    subject_id: uuid.UUID | None
    subject_label: str
    actor_kind: str
    actor_user_id: uuid.UUID | None
    actor_api_key_id: uuid.UUID | None
    actor_display: str
    actor_role: str
    changes: dict[str, Any]
    context: dict[str, Any]
    request_id: str


class AuditEventPage(Schema):
    items: list[AuditEventOut]
    next_cursor: str | None


# ---- LLM providers and egress consent (ADR-0036) ------------------------------------------


class LlmCredentialIn(Schema):
    """A provider credential. `secret` is write-only: sealed at rest, never returned,
    logged or audited. `provider` is `openai_compatible` (the default; a key is optional),
    `anthropic` or `google` (a key is required: 422 on `secret`); a form starts at
    `https://api.anthropic.com` or `https://generativelanguage.googleapis.com`. `base_url`
    must be on the operator's allowlist (422 `host_not_allowed`); `https` unless the
    operator allowed plain http for that host."""

    label: str = Field(min_length=1, max_length=120)
    provider: str = Field(default="openai_compatible", max_length=32)
    base_url: str = Field(min_length=1, max_length=2048)
    model: str = Field(min_length=1, max_length=200)
    secret: str = Field(default="", max_length=4096)
    daily_request_cap: int = Field(default=200, ge=1, le=100_000)


class LlmCredentialOut(Schema):
    """A credential as every response shows it: never its secret, only its prefix."""

    id: uuid.UUID
    label: str
    provider: str
    base_url: str
    # The endpoint's host and port, as the allowlist and consent name it.
    host: str
    model: str
    secret_prefix: str
    # `active` or `revoked` (for good: revoking empties the sealed secret).
    status: str
    daily_request_cap: int
    # Calls since midnight UTC, whatever their outcome or purpose: what the cap counts.
    calls_today: int = 0
    # Whether an owner's consent for its host stands (scoring needs it; a test does not).
    consent_granted: bool = False
    created_at: datetime
    revoked_at: datetime | None
    last_used_at: datetime | None
    # The last call's outcome code when it failed (`llm_auth`, `llm_timeout`, ...), else "".
    last_error_code: str


class LlmCredentialTestOut(Schema):
    """The test call's outcome (`ok`, `invalid_output`, `refused`, `rate_limited`,
    `auth`, `timeout`, `error`), its latency and the provider's status code."""

    outcome: str
    latency_ms: int
    status_code: int | None
    llm_call_id: uuid.UUID


class EgressConsentIn(Schema):
    """Consent to send text to `host` (`host:port`, on the operator's allowlist), given
    by typing the organization's slug."""

    host: str = Field(min_length=1, max_length=300)
    slug: str = Field(min_length=1, max_length=64)
    provider: str = Field(default="openai_compatible", max_length=32)


class EgressConsentRevokeIn(Schema):
    host: str = Field(min_length=1, max_length=300)


class EgressConsentOut(Schema):
    """A host's newest consent row: the state (`granted` or `revoked`), who and when."""

    id: uuid.UUID
    host: str
    provider: str
    action: str
    # Read from `EgressConsent.is_granted` on a row, from `granted` on a schema.
    granted: bool = Field(validation_alias=AliasChoices("is_granted", "granted"))
    statement_version: int
    # Granted under the current statement: only then are calls to the host allowed. A
    # consent to an older statement asks the owner to consent again.
    stands: bool
    actor: UserOut
    created_at: datetime


class EgressConsentsOut(Schema):
    """Each host's consent state, the consent statement (its current version and its
    text, which the consent dialog shows), and the `host:port` pairs the operator allows
    (`http://` for plain http)."""

    items: list[EgressConsentOut]
    statement_version: int
    statement: str
    allowed_hosts: list[str]

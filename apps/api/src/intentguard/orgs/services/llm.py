"""LLM provider credentials and egress consent (ADR-0036).

- **Credentials** (`credentials.manage`: owners and admins). The endpoint is read once,
  at creation, by `domain.egress` against the operator's `LLM_ALLOWED_HOSTS` (422
  `host_not_allowed`) and stored rebuilt from its parts. The secret arrives in the body,
  is sealed by `core.secrets` (409 `llm_unavailable` without `CREDENTIALS_KEYS`) and is
  never returned, logged or audited; only its prefix is kept for display, at most 8
  characters and at most a quarter of it. Revoking empties the sealed secret and keeps
  the row, for good.
- **Consent** (`egress.consent`: owners only), per host: the owner types the
  organization's slug. The newest row for a host is the state; granting what is granted,
  or revoking what is not, writes nothing. Consent is checked where an LLM model is
  registered, named by a policy or a shadow rule, settled at ingest, and before every
  call (`check_consent`).

A provider is `openai_compatible` (any endpoint that speaks the protocol; a key is optional), or
`anthropic` or `google` (the vendors' SDKs, slice 4.11; a key is required, and a form starts
at `orgs.models.DEFAULT_BASE_URLS`). The endpoint of each goes through the same allowlist.

Events (`llm_credential.created`, `llm_credential.revoked`, `egress_consent.granted`,
`egress_consent.revoked`) hold ids, the provider and the host: never the secret, its
prefix or its label, which staff type freely.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from intentguard.audit.services import record
from intentguard.core.db import violated_constraint
from intentguard.core.errors import ConflictError, FieldError, InvalidInputError, NotFoundError
from intentguard.core.secrets import SecretBox, SecretUnreadableError, secret_box
from intentguard.domain.audit import AuditAction, changes_between
from intentguard.domain.auth import Permission
from intentguard.domain.egress import (
    EgressRefusedError,
    Endpoint,
    is_allowed,
    normalized_host_port,
    parse_endpoint,
)
from intentguard.orgs import selectors
from intentguard.orgs.context import audit_actor
from intentguard.orgs.models import (
    CONSENT_STATEMENT_VERSION,
    DAILY_REQUEST_CAP_DEFAULT,
    DAILY_REQUEST_CAP_MAX,
    KEYED_PROVIDERS,
    ConsentAction,
    CredentialStatus,
    EgressConsent,
    Membership,
    Provider,
    ProviderCredential,
)

LABEL_MAX = 120
MODEL_MAX = 200
SECRET_MAX = 4096
PREFIX_MAX = 8
LABEL_TAKEN = "uniq_providercredential_label"
_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]*")
# A header value: printable ASCII without spaces, so no secret splits a header in two.
_SECRET = re.compile(r"[\x21-\x7e]*")


class LlmUnavailableError(ConflictError):
    code = "llm_unavailable"
    title = "LLM scorers are not configured on this server"


class HostNotAllowedError(InvalidInputError):
    code = "host_not_allowed"
    title = "The operator's allowlist does not list this endpoint"


class EndpointInvalidError(InvalidInputError):
    code = "endpoint_invalid"
    title = "The endpoint breaks a rule of LLM endpoints"


class CredentialLabelTakenError(ConflictError):
    code = "credential_label_taken"
    title = "The organization already has a credential with this label"


class CredentialRevokedError(ConflictError):
    code = "credential_revoked"
    title = "The credential is revoked"


class SlugMismatchError(InvalidInputError):
    code = "slug_mismatch"
    title = "Type the organization's slug to consent"


class ConsentMissingError(ConflictError):
    code = "consent_missing"
    title = "No owner has consented to sending text to this host"


def configured_box() -> SecretBox:
    """The secret box, or 409 `llm_unavailable` when `CREDENTIALS_KEYS` is empty."""
    box = secret_box()
    if box is None:
        raise LlmUnavailableError(
            "This server has no CREDENTIALS_KEYS: LLM credentials cannot be stored"
        )
    return box


def secret_prefix(secret: str) -> str:
    """What a list shows of a secret: at most 8 characters, at most a quarter of it."""
    return secret[: min(PREFIX_MAX, len(secret) // 4)]


def checked_endpoint(base_url: str) -> Endpoint:
    """The endpoint `base_url` names, under every rule and the allowlist."""
    try:
        return parse_endpoint(base_url.strip(), settings.LLM_ALLOWED_HOSTS)
    except EgressRefusedError as exc:
        error = (
            HostNotAllowedError
            if exc.code in ("host_not_allowed", "scheme_not_allowed")
            else EndpointInvalidError
        )
        raise error(exc.message, fields=[FieldError("base_url", exc.message)]) from None


def endpoint_of(credential: ProviderCredential) -> Endpoint:
    """The stored endpoint, read back as it was checked: it was rebuilt from its parts."""
    return parse_endpoint(credential.base_url, settings.LLM_ALLOWED_HOSTS)


def still_allowed(credential: ProviderCredential) -> bool:
    """Whether the operator's allowlist still lists the credential's endpoint."""
    try:
        endpoint = endpoint_of(credential)
    except EgressRefusedError:
        return False
    return is_allowed(endpoint, settings.LLM_ALLOWED_HOSTS)


def _checked_text(value: str, *, field: str, limit: int) -> str:
    text = value.strip()
    if not text or len(text) > limit or "\x00" in text:
        raise InvalidInputError(
            f"`{field}` is 1 to {limit} characters",
            fields=[FieldError(field, f"1 to {limit} characters, no NUL")],
        )
    return text


def _checked_model(model: str) -> str:
    text = model.strip()
    if len(text) > MODEL_MAX or not _MODEL_ID.fullmatch(text):
        raise InvalidInputError(
            "A model id is letters, digits and . _ : / @ + -",
            fields=[FieldError("model", f"1 to {MODEL_MAX} characters")],
        )
    return text


def _checked_secret(secret: str) -> str:
    # Never echoed: the message names the rule, not the value.
    if len(secret) > SECRET_MAX or not _SECRET.fullmatch(secret):
        raise InvalidInputError(
            "A secret is printable ASCII without spaces",
            fields=[FieldError("secret", f"at most {SECRET_MAX} printable characters")],
        )
    return secret


def _checked_cap(cap: int) -> int:
    if not 1 <= cap <= DAILY_REQUEST_CAP_MAX:
        raise InvalidInputError(
            "The daily request cap is a positive number",
            fields=[FieldError("daily_request_cap", f"1 to {DAILY_REQUEST_CAP_MAX}")],
        )
    return cap


def create_credential(
    *,
    actor: Membership,
    label: str,
    base_url: str,
    model: str,
    secret: str,
    daily_request_cap: int = DAILY_REQUEST_CAP_DEFAULT,
    provider: str = Provider.OPENAI_COMPATIBLE,
) -> ProviderCredential:
    """A new credential of the actor's organization, its secret sealed, and its event."""
    require(actor, Permission.CREDENTIALS_MANAGE)
    box = configured_box()
    if provider not in Provider.values:
        raise InvalidInputError(
            "Unknown provider", fields=[FieldError("provider", " or ".join(Provider.values))]
        )
    if provider in KEYED_PROVIDERS and not secret:
        raise InvalidInputError(
            "This provider needs a key", fields=[FieldError("secret", "is required")]
        )
    checked_label = _checked_text(label, field="label", limit=LABEL_MAX)
    endpoint = checked_endpoint(base_url)
    checked_model = _checked_model(model)
    checked_secret = _checked_secret(secret)
    cap = _checked_cap(daily_request_cap)
    sealed = box.seal(checked_secret) if checked_secret else None
    try:
        with transaction.atomic():
            credential = ProviderCredential.objects.create(
                org=actor.org,
                provider=provider,
                label=checked_label,
                base_url=endpoint.base_url,
                host=endpoint.host_port,
                model=checked_model,
                ciphertext=sealed.token if sealed else "",
                key_id=sealed.key_id if sealed else "",
                secret_prefix=secret_prefix(checked_secret),
                daily_request_cap=cap,
                created_by=actor.user,
            )
            _record_credential(actor, credential, AuditAction.LLM_CREDENTIAL_CREATED)
    except IntegrityError as exc:
        if violated_constraint(exc) != LABEL_TAKEN:
            raise
        raise CredentialLabelTakenError(
            "Another credential has this label", fields=[FieldError("label", "is taken")]
        ) from None
    return credential


def revoke_credential(*, actor: Membership, credential_id: uuid.UUID) -> ProviderCredential:
    """Revoke an active credential for good: its sealed secret emptied, the row kept,
    with its event; one already revoked is returned as it is, writing nothing. The next
    call through it is refused (`llm_credential_revoked`)."""
    require(actor, Permission.CREDENTIALS_MANAGE)
    with transaction.atomic():
        revoked = ProviderCredential.objects.filter(
            org=actor.org, pk=credential_id, status=CredentialStatus.ACTIVE
        ).update(
            status=CredentialStatus.REVOKED,
            revoked_at=timezone.now(),
            ciphertext="",
            key_id="",
            updated_at=timezone.now(),
        )
        credential = selectors.credential_of(actor.org, credential_id)
        if credential is None:
            raise NotFoundError("Credential not found")
        if revoked:
            _record_credential(
                actor,
                credential,
                AuditAction.LLM_CREDENTIAL_REVOKED,
                changes=changes_between({"status": "active"}, {"status": "revoked"}),
            )
    return credential


def _record_credential(
    actor: Membership,
    credential: ProviderCredential,
    action: AuditAction,
    *,
    changes: dict[str, dict[str, object]] | None = None,
) -> None:
    """A credential's event: its id, provider and host only."""
    record(
        org=actor.org,
        actor=audit_actor(actor),
        action=action,
        subject_type="llm_credential",
        subject_id=credential.pk,
        subject_label=credential.host[:120],
        changes=changes,
        context={"provider": credential.provider, "host": credential.host},
    )


def credential_secret(credential: ProviderCredential) -> str:
    """The credential's secret, opened for one call and held by the caller alone; ""
    for an endpoint that takes no key. Without keys (the feature is off, keyless
    endpoints too), or a token no key opens, `LlmUnavailableError`: fixed text, nothing
    about the token."""
    box = configured_box()
    if not credential.ciphertext:
        return ""
    try:
        return box.open(credential.ciphertext)
    except SecretUnreadableError:
        raise LlmUnavailableError("The credential's secret cannot be opened") from None


def note_credential_used(credential_id: uuid.UUID, *, at: datetime, error_code: str) -> None:
    """After a call: when it was used, and the outcome's code when it failed ("" when
    it answered). One UPDATE, in the caller's transaction."""
    ProviderCredential.objects.filter(pk=credential_id).update(
        last_used_at=at, last_error_code=error_code[:40]
    )


def rotate_credentials() -> int:
    """Every credential sealed under another key than today's first, sealed again with
    it (`manage.py rotate_credentials`), each in its own short transaction under its row
    lock; how many. A token no configured key opens stops the run (the key that sealed
    it must stay configured until it is resealed)."""
    box = configured_box()
    resealed = 0
    for credential_id in selectors.credentials_to_reseal(box.current_key_id):
        with transaction.atomic():
            row = (
                ProviderCredential.objects.select_for_update(no_key=True)
                .filter(pk=credential_id)
                .exclude(ciphertext="")
                .first()
            )
            if row is None or row.key_id == box.current_key_id:
                continue
            sealed = box.reseal(row.ciphertext)
            row.ciphertext, row.key_id = sealed.token, sealed.key_id
            row.save(update_fields=["ciphertext", "key_id", "updated_at"])
            resealed += 1
    return resealed


def credentials_for(*, actor: Membership) -> list[ProviderCredential]:
    """The organization's credentials, revoked ones included (`credentials.manage`)."""
    require(actor, Permission.CREDENTIALS_MANAGE)
    return list(selectors.credentials_of(actor.org))


# ---- consent ------------------------------------------------------------------------------


def consents_for(*, actor: Membership) -> list[EgressConsent]:
    """Each host's consent state (`credentials.manage`: admins read what owners grant)."""
    require(actor, Permission.CREDENTIALS_MANAGE)
    return selectors.consents_of(actor.org)


def allowed_hosts() -> list[str]:
    """The operator's allowlist as written: `host:port`, or `http://host:port` where
    plain http is allowed."""
    return sorted(
        f"http://{entry.host_port}" if entry.plain_http else entry.host_port
        for entry in settings.LLM_ALLOWED_HOSTS.values()
    )


def _consent_host(host: str) -> str:
    try:
        normalized = normalized_host_port(host)
    except EgressRefusedError as exc:
        raise EndpointInvalidError(exc.message, fields=[FieldError("host", exc.message)]) from None
    if normalized not in settings.LLM_ALLOWED_HOSTS:
        raise HostNotAllowedError(
            "The operator's allowlist does not list this host",
            fields=[FieldError("host", "is not on the operator's allowlist")],
        )
    return normalized


def grant_consent(
    *, actor: Membership, host: str, slug: str, provider: str = Provider.OPENAI_COMPATIBLE
) -> EgressConsent:
    """An owner's consent to send the customer's turns of each scored communication
    (phones and emails masked) to `host`, given by typing the organization's slug.
    Granting what is granted under today's statement writes nothing."""
    require(actor, Permission.EGRESS_CONSENT)
    if slug.strip() != actor.org.slug:
        raise SlugMismatchError(
            "Type the organization's slug to consent",
            fields=[FieldError("slug", "is not this organization's slug")],
        )
    normalized = _consent_host(host)
    if provider not in Provider.values:
        raise InvalidInputError(
            "Unknown provider", fields=[FieldError("provider", " or ".join(Provider.values))]
        )
    with transaction.atomic():
        _lock_organization(actor.org_id)  # one consent change per organization at a time
        current = selectors.consent_state(actor.org_id, normalized)
        if (
            current is not None
            and current.is_granted
            and current.statement_version == CONSENT_STATEMENT_VERSION
        ):
            return current
        row = EgressConsent.objects.create(
            org=actor.org,
            host=normalized,
            provider=provider,
            action=ConsentAction.GRANTED,
            statement_version=CONSENT_STATEMENT_VERSION,
            actor=actor.user,
        )
        _record_consent(actor, row, AuditAction.EGRESS_CONSENT_GRANTED)
    return row


def revoke_consent(*, actor: Membership, host: str) -> EgressConsent | None:
    """The owner's withdrawal of consent for `host`: every later call to it is refused,
    because the worker checks before each call. Nothing granted: nothing written (None)."""
    require(actor, Permission.EGRESS_CONSENT)
    try:
        normalized = normalized_host_port(host)
    except EgressRefusedError as exc:
        raise EndpointInvalidError(exc.message, fields=[FieldError("host", exc.message)]) from None
    with transaction.atomic():
        _lock_organization(actor.org_id)
        current = selectors.consent_state(actor.org_id, normalized)
        if current is None or not current.is_granted:
            return current
        row = EgressConsent.objects.create(
            org=actor.org,
            host=normalized,
            provider=current.provider,
            action=ConsentAction.REVOKED,
            statement_version=current.statement_version,
            actor=actor.user,
        )
        _record_consent(actor, row, AuditAction.EGRESS_CONSENT_REVOKED)
    return row


def _record_consent(actor: Membership, row: EgressConsent, action: AuditAction) -> None:
    record(
        org=actor.org,
        actor=audit_actor(actor),
        action=action,
        subject_type="egress_consent",
        subject_id=row.pk,
        subject_label=row.host[:120],
        context={
            "host": row.host,
            "provider": row.provider,
            "statement_version": row.statement_version,
        },
    )


def check_consent(org_id: uuid.UUID, host: str) -> None:
    """409 `consent_missing` unless an owner's consent for `host` stands."""
    if not selectors.consent_granted(org_id, host):
        raise ConsentMissingError(
            "An owner must consent to sending text to this host first (Settings, LLM providers)"
        )


# The package's own helpers, imported last: this module is imported by the package.
from intentguard.orgs.services import _lock_organization, require  # noqa: E402

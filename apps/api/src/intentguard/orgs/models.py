"""Organizations (tenants), memberships (roles), invitations, API keys, and the LLM
provider credentials and egress consents (ADR-0036)."""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models.functions import Now

from intentguard.core.models import OrgScopedModel, TimeStampedModel, UUIDv7Model
from intentguard.domain.auth import Role as DomainRole


class ValidationPolicy(models.TextChoices):
    STANDARD = "standard", "Standard: a valid phone number or email address is enough"
    STRICT = "strict", "Strict: every header field is required before scoring"


class DataOrigin(models.TextChoices):
    REAL = "real", "Real: communications of real customers"
    SYNTHETIC = "synthetic", "Synthetic: invented communications, such as the demo"


REVIEW_SLA_HOURS_DEFAULT = 48
RETENTION_DAYS_DEFAULT = 90  # for organizations created from 2.8 on (ADR-0024)
INBOX_ROOT = "inbox"  # inbox/<organization id>/ in the object store (ADR-0027)


class Organization(UUIDv7Model, TimeStampedModel):
    slug = models.SlugField(max_length=64, unique=True)
    name = models.CharField(max_length=200)
    settings = models.JSONField(default=dict, blank=True)
    # ISO 3166-1 alpha-2 region used to read phone numbers written without a country code.
    default_region = models.CharField(max_length=2, default="IN")
    validation_policy = models.CharField(
        max_length=16, choices=ValidationPolicy.choices, default=ValidationPolicy.STANDARD
    )
    # Days after which transcript text, evidence text and raw objects are purged,
    # counted from receipt (`created_at`); null keeps them.
    retention_days = models.PositiveIntegerField(
        null=True, blank=True, default=RETENTION_DAYS_DEFAULT
    )
    # Masking (ADR-0024): phones and emails in new transcripts, review notes and
    # override reasons are stored as `[phone]` and `[email]`. Forward-only.
    mask_pii = models.BooleanField(default=False)
    # Last allocated customer number; MIDs are MID-000001, MID-000002, ... per organization.
    mid_sequence = models.PositiveIntegerField(default=0)
    # Review settings (ADR-0019). Hours a decision may wait in the review queue before
    # it counts as overdue; null disables the SLA. Whether labelled examples made from
    # this organization's communications may train models, and whether those
    # communications are real or invented: both are snapshotted onto each example.
    review_sla_hours = models.PositiveIntegerField(
        null=True, blank=True, default=REVIEW_SLA_HOURS_DEFAULT
    )
    training_consent = models.BooleanField(default=False)
    data_origin = models.CharField(
        max_length=16, choices=DataOrigin.choices, default=DataOrigin.REAL
    )
    # Inbox discovery (ADR-0027): while on, files dropped under `inbox_prefix` in the
    # object store are ingested on DISCOVERY_CRON; when the inbox was last read.
    inbox_enabled = models.BooleanField(default=False)
    inbox_scanned_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name

    @property
    def inbox_prefix(self) -> str:
        """Where the organization's files are dropped, as an object-store key prefix."""
        return f"{INBOX_ROOT}/{self.pk}/"


class Role(models.TextChoices):
    OWNER = DomainRole.OWNER.value, "Owner"
    ADMIN = DomainRole.ADMIN.value, "Admin"
    ANALYST = DomainRole.ANALYST.value, "Analyst"
    REVIEWER = DomainRole.REVIEWER.value, "Reviewer"
    RESEARCHER = DomainRole.RESEARCHER.value, "Researcher"


class Membership(UUIDv7Model, TimeStampedModel):
    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships"
    )
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.ANALYST)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["org", "user"], name="uniq_membership_org_user")
        ]
        ordering = ["created_at"]

    def __str__(self) -> str:
        return f"{self.user} @ {self.org} ({self.role})"


class Invitation(UUIDv7Model, TimeStampedModel):
    """An email invitation to join an organization with a role. Only the token hash is stored."""

    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="invitations")
    email = models.EmailField()
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.ANALYST)
    token_hash = models.CharField(max_length=64, unique=True)
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["org", "email"], name="ix_invitation_org_email")]

    def __str__(self) -> str:
        return f"{self.email} -> {self.org} ({self.role})"

    @property
    def is_pending(self) -> bool:
        return self.accepted_at is None and self.revoked_at is None


# Every key starts "ig_<prefix>_"; the prefix alone names a key in lists and the audit trail.
KEY_PREFIX = "ig"


class ApiKey(UUIDv7Model, TimeStampedModel):
    """Only the hash is stored; the secret is shown once at creation."""

    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="api_keys")
    name = models.CharField(max_length=120)
    prefix = models.CharField(max_length=12, db_index=True)
    key_hash = models.CharField(max_length=64, unique=True)
    scopes = models.JSONField(default=list, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.name} ({self.prefix})"

    @property
    def is_active(self) -> bool:
        return self.revoked_at is None


# ---- LLM providers (ADR-0036) ---------------------------------------------------------


class Provider(models.TextChoices):
    OPENAI_COMPATIBLE = "openai_compatible", "OpenAI-compatible"
    ANTHROPIC = "anthropic", "Anthropic"  # the official SDK (slice 4.11, ADR-0036)
    GOOGLE = "google", "Google"  # the official SDK (slice 4.11, ADR-0036)


# Where a form starts for each provider (the endpoint is still checked against the operator's
# allowlist, once, at creation). OpenAI-compatible endpoints have no default: any host that
# speaks the protocol will do.
DEFAULT_BASE_URLS: dict[str, str] = {
    Provider.ANTHROPIC: "https://api.anthropic.com",
    Provider.GOOGLE: "https://generativelanguage.googleapis.com",
}
# A provider that needs a key: the OpenAI-compatible one may be a local model that takes none.
KEYED_PROVIDERS = frozenset({Provider.ANTHROPIC, Provider.GOOGLE})
# A provider that scores a past period through its own batch interface (slice 4.11).
BATCH_PROVIDERS = frozenset({Provider.ANTHROPIC, Provider.GOOGLE})


class CredentialStatus(models.TextChoices):
    ACTIVE = "active", "Active"
    REVOKED = "revoked", "Revoked"


class ConsentAction(models.TextChoices):
    GRANTED = "granted", "Granted"
    REVOKED = "revoked", "Revoked"


DAILY_REQUEST_CAP_DEFAULT = 200
DAILY_REQUEST_CAP_MAX = 100_000
# The text an owner agrees to when granting consent (ADR-0036). Its version is recorded
# on the row, and a consent stands only for the current version: a changed statement
# needs the owner to consent again. Version 1 (slice 4.10) said what is sent; version 2
# also says what masking does not detect, and what a gateway host means; version 3 says
# plainly that masking is best-effort, and what it reads; version 4 (slice 4.11) says what a
# provider keeps when a past period is scored through its batch interface.
CONSENT_STATEMENT_VERSION = 4
CONSENT_STATEMENT = (
    "For each communication an LLM scorer judges, the customer's turns are sent to this "
    "host. Masking before they leave is best-effort, not a guarantee. Phone numbers, email "
    "addresses and codes (an OTP, a PIN, a card, Aadhaar or account number, a PAN) are masked "
    'in their common written and spoken forms: an address said as "jane dot doe at example '
    'dot com", a number read out in words, digits split by spaces or dashes. A form it does '
    "not read, such as letters spelled out one by one, is sent as it is said. Not detected, "
    "and sent as spoken: names, addresses and any other identifier. The provider's own terms "
    "and retention apply to what it receives. A past period scored in bulk through a "
    "provider's batch interface is held by the provider until its batch ends, and the "
    "provider keeps the batch's results for its own retention period (Anthropic keeps them "
    "for 29 days; another provider's period is stated in its terms). At a gateway host, the "
    "model id each credential names decides which company processes the text: consent to a "
    "gateway covers whatever model its credentials name."
)


class ProviderCredential(OrgScopedModel):
    """An organization's key for an LLM provider's endpoint (ADR-0036). The secret is
    sealed by `core.secrets` (`ciphertext`, and `key_id`, the key that sealed it) and
    never returned; `secret_prefix` shows its first characters (at most 8, and at most a
    quarter of it). The endpoint is fixed at creation (`trg_providercredential_pinned`):
    another endpoint, or another model, is another credential. `host` is the endpoint's
    `host:port` as the allowlist and the consent rows name it. Revoking is for good: the
    sealed secret is emptied and the row kept (the trigger refuses an un-revoke and a
    delete), since its calls and its model versions name it."""

    provider = models.CharField(max_length=32, choices=Provider.choices)
    label = models.CharField(max_length=120)
    base_url = models.CharField(max_length=2048)
    host = models.CharField(max_length=300)
    model = models.CharField(max_length=200)
    ciphertext = models.TextField(blank=True)
    key_id = models.CharField(max_length=32, blank=True)
    secret_prefix = models.CharField(max_length=8, blank=True)
    status = models.CharField(
        max_length=16, choices=CredentialStatus.choices, default=CredentialStatus.ACTIVE
    )
    daily_request_cap = models.PositiveIntegerField(default=DAILY_REQUEST_CAP_DEFAULT)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    revoked_at = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    last_error_code = models.CharField(max_length=40, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["org", "label"], name="uniq_providercredential_label"),
            models.CheckConstraint(
                condition=models.Q(provider__in=Provider.values),
                name="ck_providercredential_provider",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=CredentialStatus.values),
                name="ck_providercredential_status",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    daily_request_cap__gte=1, daily_request_cap__lte=DAILY_REQUEST_CAP_MAX
                ),
                name="ck_providercredential_cap",
            ),
            # Revoked exactly when it says when.
            models.CheckConstraint(
                condition=models.Q(status=CredentialStatus.ACTIVE, revoked_at__isnull=True)
                | models.Q(status=CredentialStatus.REVOKED, revoked_at__isnull=False),
                name="ck_providercredential_revoked_at",
            ),
            # A sealed secret names the key that sealed it. Revoking empties both (the
            # prefix stays, to name it); an active credential without a secret (an endpoint
            # that takes no key) has no prefix either.
            models.CheckConstraint(
                condition=(~models.Q(ciphertext="") & ~models.Q(key_id=""))
                | models.Q(ciphertext="", key_id="", status=CredentialStatus.REVOKED)
                | models.Q(ciphertext="", key_id="", secret_prefix=""),
                name="ck_providercredential_sealed",
            ),
        ]
        ordering = ["label"]

    def __str__(self) -> str:
        return f"{self.label} ({self.provider} {self.host})"

    @property
    def is_active(self) -> bool:
        return self.status == CredentialStatus.ACTIVE


class EgressConsent(OrgScopedModel):
    """An owner's consent to send text to a host, or its withdrawal (ADR-0036).
    Append-only (trigger); the newest row for an organization and a host is the state.
    `created_at` is the database's statement time, so the newest is the last committed
    in order."""

    created_at = models.DateTimeField(db_default=Now(), db_index=True)
    host = models.CharField(max_length=300)
    provider = models.CharField(max_length=32, choices=Provider.choices)
    action = models.CharField(max_length=16, choices=ConsentAction.choices)
    statement_version = models.PositiveIntegerField(default=CONSENT_STATEMENT_VERSION)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(action__in=ConsentAction.values),
                name="ck_egressconsent_action",
            ),
            models.CheckConstraint(
                condition=models.Q(provider__in=Provider.values),
                name="ck_egressconsent_provider",
            ),
        ]
        indexes = [
            models.Index(fields=["org", "host", "-created_at"], name="ix_egressconsent_org_host")
        ]
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"{self.action} {self.host}"

    @property
    def is_granted(self) -> bool:
        return self.action == ConsentAction.GRANTED

    @property
    def stands(self) -> bool:
        """Granted, under the statement the owner would be shown today."""
        return self.is_granted and self.statement_version == CONSENT_STATEMENT_VERSION

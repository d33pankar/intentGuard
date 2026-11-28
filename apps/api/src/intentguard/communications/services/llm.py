"""The one way out to an LLM provider (ADR-0036): `call`, and a credential's test.

A call, in order, holding no row lock and no advisory lock from its first read to its
last write (the scoring job runs it before its write transaction; a shadow job and a
test hold nothing at all):

1. **Checks**, each a short read of committed rows: the credential is active and the
   version's (a revoked one is refused, `llm_credential_revoked`); the operator's
   allowlist still lists its endpoint (`llm_host_not_allowed`); an owner's consent for
   its host stands (`llm_consent_missing`), read again before every call, so a
   revocation stops the next one; the version is still usable (active to decide, not
   disabled to shadow); the version's prompt is this build's; and the credential's calls
   today (UTC) are under its cap (`llm_daily_cap_reached`). A refusal sends nothing,
   writes no call row and is not retried. Concurrent jobs may pass the cap check
   together, so a day can end over the cap by at most the workers' concurrency.
2. **The text**: the customer's scoped turns, masked by `domain.masking` whatever
   `mask_pii` says (the customer's own stored phones and emails too), cut at 12,000
   characters, and escaped (`scoring.llm.prompt`).
3. **The request**, through the credential's provider adapter (`scoring.llm.providers`:
   `openai_compatible` over httpx, `anthropic` and `google` over their vendors' SDKs, held to
   the same bounds, `scoring.llm.sdk`): the secret is opened here for this call alone and
   handed to the adapter, which sets the key header inside the request. The span (`llm.call`)
   carries the provider, the host and the outcome, nothing else.
4. **One `communications_llmcall` row**, whatever the outcome, in its own short
   transaction, with the credential's `last_used_at` and `last_error_code`.

A provider's **batch interface** (slice 4.11: `batch_client_for`, `reserve_batch_capacity`,
`record_batch_calls`, `checked_credential`, `cap_left_today`) is reached through the same
permit, the same checks and the same call rows; the batch service (`provider_batches`) is its
one caller. The requests of a batch are held against the day's cap (on their backfill) before
the upload and become call rows only when the provider accepts the batch.

Then the answer is grounded against the text sent and handed back; a call that gave no
answer raises its outcome's error (`scoring.llm.errors`), which never holds the
provider's body. Logs name ids, the purpose and the outcome only.

**Who may call** (ADR-0036): nobody, unless a permit says so. The permit (`remote_calls`)
is set by a job of the `llm` queue (the worker does it per job) and by the credential's
test, which a person starts in the API; a job of any other queue, a shell, a script and a
test that did not ask all get `llm_wrong_queue` before anything is read or sent.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import partial
from typing import Final

import httpx
import httpx2
import structlog
from django.db import transaction
from django.utils import timezone
from opentelemetry import trace

from intentguard.audit.services import record
from intentguard.communications import selectors
from intentguard.communications.models import Backfill, LlmCall, LlmCallOutcome, LlmCallPurpose
from intentguard.core.db import release_connection, transaction_lock
from intentguard.core.errors import ConflictError, NotFoundError
from intentguard.customers import selectors as customer_selectors
from intentguard.domain.audit import AuditAction
from intentguard.domain.auth import Permission
from intentguard.modelregistry import selectors as model_selectors
from intentguard.modelregistry import services as model_services
from intentguard.modelregistry.models import ModelStatus, ModelVersion
from intentguard.orgs import selectors as org_selectors
from intentguard.orgs import services as org_services
from intentguard.orgs.context import audit_actor
from intentguard.orgs.models import Membership, Organization, ProviderCredential
from intentguard.scoring.llm import errors, prompt, providers
from intentguard.scoring.llm.batch import BatchClient
from intentguard.scoring.llm.exchange import OK, Exchange
from intentguard.scoring.llm.grounding import ground
from intentguard.scoring.llm.scorer import LlmScorer, LlmVerdict
from intentguard.scoring.protocol import Scorer

log = structlog.get_logger(__name__)
tracer = trace.get_tracer(__name__)

# Tests put a mock transport here (`httpx.MockTransport` for an OpenAI-compatible credential,
# `httpx2.MockTransport` for an Anthropic or a Google one); None is the network.
TRANSPORT: httpx.AsyncBaseTransport | httpx2.AsyncBaseTransport | None = None
# Whether this code may call a provider. The default is no: the worker sets it per job (only
# the `llm` queue's jobs may, ADR-0036) and the credential's test, started by a person in the
# API, sets it for its own call. A shell, a script, another queue's job and a test that did
# not ask are all refused.
_remote_allowed: ContextVar[bool] = ContextVar("llm_remote_allowed", default=False)
# The credential's test: one fixed, invented sentence (no customer said it), so it needs
# no consent; it still meets the allowlist and the cap, and is a call row of its own.
TEST_SENTENCE: Final = (
    "Agent: Would you like to hear about the Aurora travel card? "
    "Customer: Yes, that sounds good, please send me the details."
)
TEST_REGION: Final = "IN"


class LlmCapReachedError(ConflictError):
    code = "llm_daily_cap_reached"
    title = "The credential reached its daily request cap"


@dataclass(frozen=True, slots=True)
class CredentialTrial:
    call: LlmCall
    outcome: str
    latency_ms: int
    status_code: int | None


@contextmanager
def remote_calls(*, allowed: bool) -> Iterator[None]:
    """Within it, a call is made only when `allowed`; outside it none is. The worker's
    scoring and shadow tasks say whether their job's queue is `llm`; the credential's test
    allows its own call."""
    token = _remote_allowed.set(allowed)
    try:
        yield
    finally:
        _remote_allowed.reset(token)


def require_permit() -> None:
    """Refuse, before anything is read or sent, when no `remote_calls(allowed=True)` is
    open: the one gate every way out passes (a call, a credential's test, and a provider's
    batch interface: its submission, its polling and its results)."""
    if not _remote_allowed.get():
        raise errors.LlmWrongQueueError


def call(
    text: str, *, model_version: ModelVersion, purpose: str, communication_id: uuid.UUID
) -> LlmVerdict:
    """The verdict of `model_version`'s provider on `text` (a communication's scoped
    turns), or the error its outcome or its refusal ends with (see the module
    docstring). Called outside any transaction, and only under a permit (`remote_calls`):
    in a worker that is a job of the `llm` queue. Any other caller, a job that landed on
    another queue included, is refused before anything else (`llm_wrong_queue`) and a job
    runs again on `llm`."""
    require_permit()
    credential = _checked(model_version, purpose)
    org = _org(credential.org_id)
    phones, emails = identifiers(communication_id, org)
    outgoing = prompt.outgoing_text(text, region=org.default_region, phones=phones, emails=emails)
    exchange = _exchange(credential, outgoing)
    _record_call(
        credential,
        exchange,
        purpose=purpose,
        model_version_id=model_version.pk,
        communication_id=communication_id,
    )
    log.info(
        "llm_call",
        purpose=purpose,
        outcome=exchange.outcome,
        status_code=exchange.status_code,
        latency_ms=exchange.latency_ms,
        failure=exchange.failure or None,
        credential_id=str(credential.pk),
        model_version_id=str(model_version.pk),
        communication_id=str(communication_id),
    )
    if exchange.outcome != OK or exchange.answer is None:
        raise errors.error_for(exchange.outcome, exchange.retry_after, retryable=exchange.retryable)
    return LlmVerdict(
        answer=exchange.answer,
        grounding=ground(exchange.answer.quotes, outgoing.text),
        truncated=outgoing.truncated,
        provider=credential.provider,
        provider_model=credential.model,
        prompt_version=prompt.PROMPT_VERSION,
    )


def _checked(model_version: ModelVersion, purpose: str) -> ProviderCredential:
    """Step 1, in the order the refusals are reported; the credential when all pass."""
    credential = checked_credential(model_version, purpose)
    if selectors.cap_used_today(credential.pk, timezone.now()) >= credential.daily_request_cap:
        raise errors.LlmDailyCapReachedError
    return credential


def checked_credential(model_version: ModelVersion, purpose: str) -> ProviderCredential:
    """Step 1 but for the cap: the credential is active and the version's, the operator's
    allowlist still lists its endpoint, an owner's consent for its host stands, the version
    is usable for `purpose` and its prompt is this build's. A provider's batch interface
    asks it before it submits, polls or reads results, too."""
    credential = (
        org_selectors.credential_by_id(model_version.credential_id)
        if model_version.credential_id is not None
        else None
    )
    if credential is None or not credential.is_active or credential.org_id != model_version.org_id:
        raise errors.LlmCredentialRevokedError
    if not org_services.still_allowed(credential):
        raise errors.LlmHostNotAllowedError
    if not org_selectors.consent_granted(credential.org_id, credential.host):
        raise errors.LlmConsentMissingError
    _check_version(model_version, purpose)
    if model_version.config.get("prompt_version") != prompt.PROMPT_VERSION:
        raise errors.LlmPromptVersionError
    return credential


def cap_left_today(credential: ProviderCredential) -> int:
    """How many more requests the credential may make today (UTC), at least 0."""
    used = selectors.cap_used_today(credential.pk, timezone.now())
    return max(credential.daily_request_cap - used, 0)


def _check_version(model_version: ModelVersion, purpose: str) -> None:
    """The version's status read again: a decision's must be active (the write
    transaction checks once more under its turn), a shadow's not disabled."""
    current = model_selectors.version_by_id(model_version.pk)
    status = current.status if current is not None else None
    if purpose == LlmCallPurpose.SCORING and status != ModelStatus.ACTIVE:
        raise model_services.ModelVersionInactiveError
    if status is None or status == ModelStatus.DISABLED:
        raise model_services.ModelVersionDisabledError


def _org(org_id: uuid.UUID) -> Organization:
    org = org_selectors.organization(org_id)
    if org is None:  # pragma: no cover - PROTECT keeps it
        raise errors.LlmCredentialRevokedError
    return org


def identifiers(communication_id: uuid.UUID, org: Organization) -> tuple[list[str], list[str]]:
    """The scored communication's customer's stored phones and emails, masked as well."""
    customer_id = selectors.customer_id_of(org, communication_id)
    if customer_id is None:
        return [], []
    return customer_selectors.identifier_values(org.pk, customer_id)


def _exchange(credential: ProviderCredential, outgoing: prompt.Outgoing) -> Exchange:
    """Step 3: the secret opened for this request alone, the request sent. Under the
    permit again (`call` asked first): no caller reaches the secret or the network without
    it."""
    require_permit()
    try:
        secret = org_services.credential_secret(credential)
    except org_services.LlmUnavailableError:
        raise errors.LlmUnavailableError from None
    built = prompt.build(outgoing)
    with tracer.start_as_current_span(
        "llm.call",
        attributes={"llm.provider": credential.provider, "server.address": credential.host},
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        exchange = providers.send(
            credential.provider,
            base_url=credential.base_url,
            secret=secret,
            host_port=credential.host,
            model=credential.model,
            messages=built.messages,
            transport=TRANSPORT,
        )
        span.set_attribute("llm.outcome", exchange.outcome)
    del secret
    return exchange


def check_still_permitted(model_version: ModelVersion) -> None:
    """After the call, in the transaction that would store its answer (beside
    `hold_active`): the credential still active and the host's consent still standing,
    or the answer is discarded and the job fails with the revocation's code. A
    revocation therefore means no answer received after it is used. Two indexed reads,
    no lock: a revocation committed after them is the next call's to meet."""
    credential = (
        org_selectors.credential_by_id(model_version.credential_id)
        if model_version.credential_id is not None
        else None
    )
    if credential is None or not credential.is_active:
        raise errors.LlmCredentialRevokedError
    if not org_selectors.consent_granted(credential.org_id, credential.host):
        raise errors.LlmConsentMissingError


# Tests put a factory here that plays a provider's batch interface; None is the provider's own
# (`scoring.llm.providers.batch_client`), through `TRANSPORT`.
BATCH_CLIENT: Callable[[ProviderCredential], BatchClient] | None = None


def batch_client_for(credential: ProviderCredential) -> BatchClient:
    """The credential's provider's batch interface (slice 4.11), under the permit like every
    way out: the secret is opened here for the client's use alone. A provider with no batch
    interface (`openai_compatible`) is `UnknownProviderError`."""
    require_permit()
    if BATCH_CLIENT is not None:
        return BATCH_CLIENT(credential)
    try:
        secret = org_services.credential_secret(credential)
    except org_services.LlmUnavailableError:
        raise errors.LlmUnavailableError from None
    return providers.batch_client(
        credential.provider,
        base_url=credential.base_url,
        secret=secret,
        host_port=credential.host,
        model=credential.model,
        transport=TRANSPORT,
    )


def reserve_batch_capacity(
    credential: ProviderCredential, backfill: Backfill, requests: int
) -> None:
    """Hold `requests` of the credential's day for the backfill's batch, **before** it is
    uploaded, in the caller's transaction (which holds the backfill's row lock and saves the
    row after): under a transaction-level advisory lock of the credential (`llm.cap:<id>`, so
    two submissions of one credential never read the same cap left), refuse when the cap has
    less room than the requests not held already (`llm_daily_cap_reached`), else set the
    backfill's `reserved_requests` and `reserved_at`.

    A reservation of today is **reused** by a retried submission, never made twice: only the
    difference is checked against the cap (none, for the same batch). One of an earlier UTC
    day no longer counts and is made again. Nothing is written to `communications_llmcall`
    here: that table is append-only, so a row for an upload the provider then refused could not
    be taken back. Jobs-mode calls keep 4.10's unlocked check and its accepted overshoot by
    what is in flight."""
    transaction_lock(f"llm.cap:{credential.pk}")
    now = timezone.now()
    held = (
        backfill.reserved_requests
        if backfill.reserved_at is not None and backfill.reserved_at >= selectors.utc_day_start(now)
        else 0
    )
    if requests > held and cap_left_today(credential) < requests - held:
        raise errors.LlmDailyCapReachedError
    backfill.reserved_requests = requests
    if not held:
        backfill.reserved_at = now


def record_batch_calls(
    credential: ProviderCredential,
    backfill: Backfill,
    *,
    model_version_id: uuid.UUID,
    communication_ids: Sequence[uuid.UUID],
) -> None:
    """The provider accepted the backfill's batch: one `backfill_batch` call row per request
    (`ok`, no status: the request is not answered yet) and the reservation released, in the
    caller's transaction (which holds the backfill's row lock and saves the row after), under
    the credential's cap lock so a submission reading the cap sees the requests held or
    counted, never neither."""
    transaction_lock(f"llm.cap:{credential.pk}")
    LlmCall.objects.bulk_create(
        [
            LlmCall(
                org_id=credential.org_id,
                credential=credential,
                model_version_id=model_version_id,
                communication_id=communication_id,
                purpose=LlmCallPurpose.BACKFILL_BATCH,
                outcome=LlmCallOutcome.OK,
            )
            for communication_id in communication_ids
        ]
    )
    backfill.reserved_requests = 0
    backfill.reserved_at = None


def _record_call(
    credential: ProviderCredential,
    exchange: Exchange,
    *,
    purpose: str,
    model_version_id: uuid.UUID | None,
    communication_id: uuid.UUID | None,
) -> LlmCall:
    """Step 4: the call's row and the credential's usage, in one short transaction."""
    now = timezone.now()
    with transaction.atomic():
        row = LlmCall.objects.create(
            org_id=credential.org_id,
            credential=credential,
            model_version_id=model_version_id,
            communication_id=communication_id,
            purpose=purpose,
            outcome=exchange.outcome
            if exchange.outcome in LlmCallOutcome.values
            else LlmCallOutcome.ERROR,
            status_code=exchange.status_code,
            input_tokens=exchange.input_tokens,
            output_tokens=exchange.output_tokens,
            latency_ms=exchange.latency_ms,
        )
        error_code = (
            ""
            if exchange.outcome == OK
            else errors.error_for(exchange.outcome, retryable=exchange.retryable).code
        )
        org_services.note_credential_used(credential.pk, at=now, error_code=error_code)
    return row


def scorer_for_version(
    model: ModelVersion, purpose: str, communication_id: uuid.UUID | None
) -> Scorer:
    """An `llm` version's scorer for a job (`modelregistry.services.connect_remote_scorer`
    is handed this at start-up): its call bound to the version, the purpose and the
    communication. Building it reads nothing and sends nothing."""
    if communication_id is None:
        raise model_services.ModelUnavailableError
    return LlmScorer(
        name=model.name,
        version=model.version,
        call=partial(call, model_version=model, purpose=purpose, communication_id=communication_id),
    )


# ---- a credential's test -------------------------------------------------------------------


def try_credential(*, actor: Membership, credential_id: uuid.UUID) -> CredentialTrial:
    """One fixed, invented sentence sent through the credential (`credentials.manage`),
    and its outcome and latency, with its call row and its `llm_credential.tested` event.
    No consent is needed (no customer's words leave); the allowlist and the cap apply. It
    reads, hands its connection back to the pool, waits on the provider, then writes."""
    org_services.require(actor, Permission.CREDENTIALS_MANAGE)
    credential = org_selectors.credential_of(actor.org, credential_id)
    if credential is None:
        raise NotFoundError("Credential not found")
    if not credential.is_active:
        raise org_services.CredentialRevokedError("The credential is revoked")
    if not org_services.still_allowed(credential):
        raise org_services.HostNotAllowedError(
            "The operator's allowlist no longer lists this credential's endpoint"
        )
    if selectors.cap_used_today(credential.pk, timezone.now()) >= credential.daily_request_cap:
        raise LlmCapReachedError("The credential reached its daily request cap")
    outgoing = prompt.outgoing_text(TEST_SENTENCE, region=TEST_REGION)
    # Every read is done: the call waits on the provider for up to its budget (90 s), and a
    # pool of eight connections must not lose one to each slow test. The call row and the
    # event below take one again.
    release_connection()
    try:
        with remote_calls(allowed=True):  # a person pressed Test: the API's one way out
            exchange = _exchange(credential, outgoing)
    except errors.LlmUnavailableError:
        raise org_services.LlmUnavailableError("The credential's secret cannot be opened") from None
    with transaction.atomic():
        row = _record_call(
            credential,
            exchange,
            purpose=LlmCallPurpose.TEST,
            model_version_id=None,
            communication_id=None,
        )
        record(
            org=actor.org,
            actor=audit_actor(actor),
            action=AuditAction.LLM_CREDENTIAL_TESTED,
            subject_type="llm_credential",
            subject_id=credential.pk,
            subject_label=credential.host[:120],
            context={
                "provider": credential.provider,
                "host": credential.host,
                "outcome": exchange.outcome,
                "llm_call_id": str(row.pk),
            },
        )
    log.info(
        "llm_call",
        purpose=LlmCallPurpose.TEST,
        outcome=exchange.outcome,
        status_code=exchange.status_code,
        latency_ms=exchange.latency_ms,
        credential_id=str(credential.pk),
    )
    return CredentialTrial(
        call=row,
        outcome=exchange.outcome,
        latency_ms=exchange.latency_ms,
        status_code=exchange.status_code,
    )

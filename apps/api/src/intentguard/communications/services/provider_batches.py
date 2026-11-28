"""A backfill through a provider's batch interface (ADR-0036, slice 4.11): submitted, polled,
read, and settled by jobs of the `llm` queue, the one worker that holds `CREDENTIALS_KEYS`. This
module queues them and **submits** (and cancels); `batch_poll` polls and stores the results.

**Submission** (`submit`, the `submit_provider_batch` job):

1. a lease on the row (`submitting_until`, a column, not a lock; refreshed as it builds), then the
   credential, the consent, the allowlist and the version checked;
2. the requests built from the backfill's `pending` items, a chunk at a time: an item whose
   communication has lost its text, already has a shadow row, or has a live shadow job waiting
   is `skipped`; a guard-decided text is scored at once with no request (its item moves like a
   job's); the rest are built as a call builds them (`prompt.outgoing_text`: always masked, cut,
   escaped, the same delimiters), the customers' identifiers read a chunk at a time;
3. **everything checked again, just before the upload**: the backfill still running (a cancel
   during the build stops the upload), the credential, the consent, the allowlist and the version
   as they stand now, so a revocation during a long build still sends nothing;
4. the requests **held against the day's cap**, in one transaction under an advisory lock of the
   credential: the cap left read, `reserved_requests` set on the backfill, and
   `upload_started_at` set, so two submissions of one credential never read the same room and
   never overshoot it. Nothing is written to the append-only call table yet. A refused upload
   keeps its hold for the job's retry, which reuses it (never holds twice); a backfill that
   settles without an upload, or is cancelled before one, releases it;
5. **the upload**, outside any transaction, one batch with the communication's id as each
   request's key; then one transaction records the batch id, writes one `backfill_batch` call
   row per request, releases the hold (the requests are now counted as calls) and moves the
   items to `sent`.

**An upload whose outcome is unknown is never repeated.** A timeout, a transport failure or an
answer that could not be read after the request went out may mean the provider holds the batch:
the backfill settles `failed` with `provider_batch_submit_unknown`, and so does one found with
`upload_started_at` set and no batch id (a worker that died mid-upload). A provider's refusal
(401, 403, 429, 4xx) took nothing: `upload_started_at` is cleared and the job's retry may submit
again, with the same hold. An unknown outcome keeps its hold, counted for the UTC day it was
made: the provider may hold the batch. To check an unknown upload, list the provider's batches
(Anthropic's console or `GET /v1/messages/batches`; Google's `batches.list`) for one created at
`upload_started_at`, cancel it
if it is there, and start a new backfill.

Every provider call is made under the permit (`llm.require_permit`: only a job of the `llm`
queue holds it), through `llm.batch_client_for`, outside any transaction. Logs name ids, counts
and fixed codes: never a result, a text, a key or a provider's words.
"""

from __future__ import annotations

import contextlib
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import ClassVar, Final

import structlog
from django.db import transaction
from django.db.models import Case, F, Value, When
from django.utils import timezone
from procrastinate.jobs import Job

from intentguard.communications import selectors
from intentguard.communications.models import (
    Backfill,
    BackfillItemStatus,
    BackfillMode,
    BackfillStatus,
    Communication,
    LlmCallPurpose,
)
from intentguard.communications.services import backfill_items as items
from intentguard.communications.services import llm, shadow
from intentguard.communications.services.backfills import settle_job
from intentguard.communications.services.ingestion import LLM_QUEUE
from intentguard.core import queue
from intentguard.core.db import database_error_fields, is_database_error
from intentguard.core.guards import guards_named
from intentguard.customers import selectors as customer_selectors
from intentguard.modelregistry import selectors as model_selectors
from intentguard.modelregistry import services as model_services
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs import selectors as org_selectors
from intentguard.orgs import services as org_services
from intentguard.orgs.models import BATCH_PROVIDERS, Organization, ProviderCredential
from intentguard.scoring import pipeline
from intentguard.scoring.llm import batch as batch_api
from intentguard.scoring.llm import errors, prompt

log = structlog.get_logger(__name__)

SUBMIT_TASK: Final = "submit_provider_batch"
CANCEL_TASK: Final = "cancel_provider_batch"
POLL_TASK: Final = "poll_provider_batches"
LEASE: Final = timedelta(minutes=15)  # a submission's claim on its backfill
CHUNK: Final = 200  # communications read, and identifiers fetched, in one query
CANCEL_PRIORITY: Final = 200  # a cancel waits for no backfill job: it is what stops them
# What a request needs beyond its messages: the schema and the envelope, bytes.
REQUEST_ENVELOPE_BYTES: Final = 800

# The fixed codes a backfill, or a request of it, settles with.
BATCH_FAILED: Final = "provider_batch_failed"
BATCH_EXPIRED: Final = "provider_batch_expired"
BATCH_TIMEOUT: Final = "provider_batch_timeout"
SUBMIT_UNKNOWN: Final = "provider_batch_submit_unknown"
ITEM_ERRORED: Final = "provider_batch_item_errored"
ITEM_CANCELED: Final = "provider_batch_item_canceled"
ITEM_EXPIRED: Final = "provider_batch_item_expired"
ITEM_MISSING: Final = "provider_batch_item_missing"
TOO_LARGE: Final = "backfill_too_large_for_batch"

# What a submission or a poll did with one backfill.
SUBMITTED: Final = "submitted"
WAITING: Final = "waiting"  # another worker holds the lease, or the provider is still working
STOPPED: Final = "stopped"  # cancelled, or already settled: nothing was sent
SETTLED: Final = "settled"
REQUEUED: Final = "requeued"
SKIPPED: Final = "skipped"  # the operator's refusal (allowlist, keys): the next tick looks again


@dataclass(frozen=True, slots=True)
class PollReport:
    polled: int = 0  # backfills asked
    settled: int = 0
    requeued: int = 0  # unsubmitted ones queued for submission again
    failed: int = 0  # backfills whose poll raised: the next tick looks again


class TooLargeForBatchError(errors.LlmCallError):
    """The requests, built, do not fit one provider batch (the estimate said they would)."""

    code: ClassVar[str] = TOO_LARGE
    title = "The range is too large for one provider batch"
    retryable: bool = False


class SubmitUnknownError(errors.LlmCallError):
    """An upload whose outcome is unknown: it may have created a batch, so it is not sent
    again, and the operator checks the provider (module docstring)."""

    code: ClassVar[str] = SUBMIT_UNKNOWN
    title = "The provider may hold a batch this system does not know"
    retryable: bool = False


# ---- queueing ------------------------------------------------------------------------------


def _job(task: str, backfill: Backfill, *, priority: int) -> Job:
    return queue.job(
        task=task,
        queue=LLM_QUEUE,
        priority=priority,
        key=f"{task}:{backfill.pk}",
        backfill_id=str(backfill.pk),
    )


def queue_submission(backfill: Backfill) -> bool:
    """Queue the backfill's submission in the caller's transaction (one waiting job each):
    whether one was queued, as against one already waiting."""
    try:
        queue.defer(_job(SUBMIT_TASK, backfill, priority=shadow.BACKFILL_PRIORITY))
    except queue.AlreadyQueued:
        return False
    return True


def queue_cancellation(backfill: Backfill) -> None:
    """Queue the request to the provider to cancel the backfill's batch, at the priority of
    maintenance: it does not wait behind the backfills it is meant to stop."""
    with contextlib.suppress(queue.AlreadyQueued):
        queue.defer(_job(CANCEL_TASK, backfill, priority=CANCEL_PRIORITY))


# ---- settling ------------------------------------------------------------------------------


def settle_unsent(backfill: Backfill, now: datetime) -> None:
    """A cancelled backfill that never sent anything is over."""
    if backfill.completed_at is None and not backfill.provider_batch_id:
        backfill.completed_at = now
        backfill.save(update_fields=["completed_at", "updated_at"])


def settle(backfill_id: uuid.UUID, *, code: str, fatal: bool) -> None:
    """The backfill over: a fatal one first fails every open item with `code` (the counts
    follow from the items), then `completed_at` says when. A running backfill ends `completed`
    (`fatal`: `failed`); a cancelled one stays cancelled. `code` is what it keeps of why. Only
    the first settlement writes."""
    if fatal:
        items.close_open_items(backfill_id, code)
    now = timezone.now()
    ended = BackfillStatus.FAILED if fatal else BackfillStatus.COMPLETED
    fields: dict[str, object] = {
        "status": Case(When(status=BackfillStatus.RUNNING, then=Value(ended)), default=F("status")),
        "completed_at": now,
        "submitting_until": None,
        "updated_at": now,
    }
    if code:
        fields["error_code"] = code[:40]
    if fatal and code != SUBMIT_UNKNOWN:
        # Over without an accepted batch: what was held for the upload is released. An upload
        # of unknown outcome keeps its hold, counted for the day (the provider may hold it).
        fields["reserved_requests"] = 0
        fields["reserved_at"] = None
    Backfill.objects.filter(pk=backfill_id, completed_at__isnull=True).update(**fields)


def fail(backfill_id: uuid.UUID, code: str) -> None:
    """A backfill that could not go on, settled with a fixed code: `failed` when it was
    running, over either way (a cancelled one stays cancelled). What settled so far stands."""
    settle(backfill_id, code=code, fatal=True)


# ---- submission ----------------------------------------------------------------------------


def submit(backfill_id: uuid.UUID) -> str:
    """Submit the backfill's batch (`SUBMITTED`), or say why not (`WAITING`, `STOPPED`,
    `SETTLED`). A refusal of the credential, the consent or the cap raises its `LlmCallError`
    (the job's retry strategy decides; `fail` settles the backfill when none follows); the
    lease is released before any exception leaves. A version an operator disabled settles the
    backfill `failed` (`model_disabled`) at once: no retry brings it back."""
    llm.require_permit()
    backfill = _claim(backfill_id)
    if isinstance(backfill, str):
        return backfill
    try:
        return _submit_claimed(backfill)
    except model_services.ModelVersionDisabledError:
        settle(backfill_id, code="model_disabled", fatal=True)  # nothing was uploaded: over
        return SETTLED
    except BaseException:
        Backfill.objects.filter(pk=backfill_id, provider_batch_id="").update(submitting_until=None)
        raise


def _claim(backfill_id: uuid.UUID) -> Backfill | str:
    """The backfill, claimed for a submission under a lease; or the outcome that says it is
    not to be submitted now."""
    with transaction.atomic():
        backfill = Backfill.objects.select_for_update(of=("self",)).filter(pk=backfill_id).first()
        if backfill is None or backfill.mode != BackfillMode.PROVIDER_BATCH:
            return STOPPED
        now = timezone.now()
        if backfill.provider_batch_id:
            return SUBMITTED  # an earlier run got it out
        if backfill.status != BackfillStatus.RUNNING:
            settle_unsent(backfill, now)
            return STOPPED
        if backfill.upload_started_at is not None:
            return _unknown_upload(backfill)
        if backfill.submitting_until is not None and backfill.submitting_until > now:
            return WAITING
        backfill.submitting_until = now + LEASE
        backfill.save(update_fields=["submitting_until", "updated_at"])
        return backfill


def _unknown_upload(backfill: Backfill) -> str:
    """A submission that reached its upload and left no batch id: the provider may hold one.
    It is not sent again (module docstring)."""
    log.error("backfill_submit_unknown", backfill_id=str(backfill.pk))
    settle(backfill.pk, code=SUBMIT_UNKNOWN, fatal=True)
    return SETTLED


def _submit_claimed(backfill: Backfill) -> str:
    model = model_selectors.version_by_id(backfill.model_version_id)
    org = org_selectors.organization(backfill.org_id)
    if model is None or org is None:
        return STOPPED
    credential = llm.checked_credential(model, LlmCallPurpose.BACKFILL_BATCH)
    if credential.provider not in BATCH_PROVIDERS:
        raise errors.LlmRejectedError
    requests = _requests(backfill, model, org)
    if not requests:
        Backfill.objects.filter(pk=backfill.pk).update(submitting_until=None)
        items.complete_if_closed(backfill.pk)
        return SETTLED
    _check_size(credential, requests)
    return _upload(backfill, requests)


def _check_size(credential: ProviderCredential, requests: list[batch_api.BatchRequest]) -> None:
    size = sum(
        len(message["content"].encode("utf-8")) + REQUEST_ENVELOPE_BYTES
        for request in requests
        for message in request.messages
    )
    if batch_api.too_large_for_one_batch(
        credential.provider, count=len(requests), request_bytes=size
    ):
        raise TooLargeForBatchError


def _upload(backfill: Backfill, requests: list[batch_api.BatchRequest]) -> str:
    """The recheck, the reservation and the upload, in that order (module docstring)."""
    model = model_selectors.version_by_id(backfill.model_version_id)
    current = selectors.backfill_by_id(backfill.pk)
    if model is None or current is None or current.status != BackfillStatus.RUNNING:
        return STOPPED  # a cancel during the build: nothing is sent
    credential = llm.checked_credential(model, LlmCallPurpose.BACKFILL_BATCH)  # as it stands now
    client = llm.batch_client_for(credential)
    keys = [uuid.UUID(request.key) for request in requests]
    if not _reserve(backfill, credential, model, keys):
        return STOPPED  # cancelled after the recheck: nothing reserved, nothing sent
    try:
        batch_id = client.submit(requests)  # the provider's answer is awaited with nothing held
    except errors.LlmCallError as exc:
        if _outcome_unknown(exc):
            raise SubmitUnknownError from None
        Backfill.objects.filter(pk=backfill.pk).update(upload_started_at=None)
        raise
    _record_submission(backfill, credential, batch_id=batch_id, keys=keys)
    log.info("backfill_submitted", backfill_id=str(backfill.pk), requests=len(requests))
    return SUBMITTED


def _outcome_unknown(exc: errors.LlmCallError) -> bool:
    """Whether a failed upload may still have created a batch: a timeout, a transport failure
    or an answer that could not be read (the request went out); not a refusal (401, 403, 429,
    a 4xx), which took nothing."""
    if isinstance(exc, errors.LlmRejectedError):
        return False
    return isinstance(
        exc, errors.LlmTimeoutError | errors.LlmInvalidOutputError | errors.LlmProviderError
    )


def _reserve(
    backfill: Backfill, credential: ProviderCredential, model: ModelVersion, keys: list[uuid.UUID]
) -> bool:
    """The requests held against the day's cap and the upload marked, in one transaction under
    the credential's cap lock (`llm.reserve_batch_capacity`: a retry reuses what it held), the
    backfill read again under its row lock: False when it was cancelled meanwhile, with nothing
    held. The credential, the consent, the allowlist and the version are asked once more here,
    the last look before the upload (a refusal rolls the reservation back)."""
    with transaction.atomic():
        locked = Backfill.objects.select_for_update(of=("self",)).get(pk=backfill.pk)
        if locked.status != BackfillStatus.RUNNING:
            return False
        llm.checked_credential(model, LlmCallPurpose.BACKFILL_BATCH)
        llm.reserve_batch_capacity(credential, locked, len(keys))
        locked.upload_started_at = timezone.now()
        locked.save(
            update_fields=["reserved_requests", "reserved_at", "upload_started_at", "updated_at"]
        )
    return True


def _requests(
    backfill: Backfill, model: ModelVersion, org: Organization
) -> list[batch_api.BatchRequest]:
    """The batch's requests for the backfill's `pending` items, a chunk at a time. Each item
    that needs no request moves out of `pending` here (a guard decided it, a row or a waiting
    live job covers it, its text is gone); the lease is renewed after each chunk, so a long
    build never lets a second submission begin."""
    requests: list[batch_api.BatchRequest] = []
    after: uuid.UUID | None = None
    while ids := items.open_item_chunk(
        backfill.pk, status=BackfillItemStatus.PENDING, after=after, size=CHUNK
    ):
        after = ids[-1]
        found = {c.pk: c for c in selectors.communications_by_id(backfill, ids)}
        covered = _covered(backfill, model, ids)
        left_out = [pk for pk in ids if pk in covered or pk not in found or found[pk].text is None]
        items.skip_items(backfill.pk, left_out)
        wanted = [found[pk] for pk in ids if pk in found and pk not in set(left_out)]
        requests.extend(_build(backfill, model, org, wanted))
        Backfill.objects.filter(pk=backfill.pk).update(submitting_until=timezone.now() + LEASE)
    return requests


def _covered(backfill: Backfill, model: ModelVersion, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """The communications among `ids` that need no request of this backfill's: the version has
    a row for them in its style already, or a shadow job for the version and style waits or runs
    for them (a live rule's: it is that job's to score, and sending them too is paying twice)."""
    return selectors.shadowed_among(ids, model.pk, backfill.prompt_style) | (
        selectors.waiting_shadow_jobs_among(ids, model.pk, backfill.prompt_style)
    )


def _build(
    backfill: Backfill, model: ModelVersion, org: Organization, communications: list[Communication]
) -> Iterator[batch_api.BatchRequest]:
    """A request for each text the model must judge; a guard-decided one is scored at once."""
    identifiers = customer_selectors.identifier_values_many(
        org.pk, {c.customer_id for c in communications}
    )
    for communication in communications:
        assert communication.text is not None  # noqa: S101 - the caller left the purged out
        prepared = pipeline.prepare(communication.text)
        if pipeline.decided_by_guard(prepared, guards_named(communication.guard_set)) is not None:
            outcome = shadow.score_shadow(communication.pk, model.pk, backfill_id=backfill.pk)
            settle_job(backfill.pk, communication.pk, outcome)
            continue
        phones, emails = identifiers[communication.customer_id]
        outgoing = prompt.outgoing_text(
            prepared.scoped, region=org.default_region, phones=phones, emails=emails
        )
        yield batch_api.BatchRequest(
            key=str(communication.pk), messages=prompt.build(outgoing).messages
        )


def _record_submission(
    backfill: Backfill, credential: ProviderCredential, *, batch_id: str, keys: list[uuid.UUID]
) -> None:
    """The submission recorded: the batch id, and the items of its requests `sent`, in one
    transaction (tried three times: the provider's batch exists, and a lost id is an upload
    nobody can find). A backfill cancelled while the provider answered still records its batch
    (the requests were sent) and has it cancelled."""
    for attempt in range(3):
        try:
            _record_once(backfill, credential, batch_id, keys)
        except Exception as exc:  # the database: try again, then say which batch is unrecorded
            log.warning("backfill_record_failed", backfill_id=str(backfill.pk), attempt=attempt)
            if attempt == 2:
                _lost(backfill, batch_id, exc)
            time.sleep(0.2 * (attempt + 1))
        else:
            return


def _lost(backfill: Backfill, batch_id: str, exc: Exception) -> None:
    """A batch the provider took and this system could not write down: the operator finds it by
    its id, which is the provider's and holds no text, and cancels it."""
    fields = (
        database_error_fields(exc) if is_database_error(exc) else {"error_type": type(exc).__name__}
    )
    log.error(
        "backfill_batch_unrecorded", backfill_id=str(backfill.pk), batch_id=batch_id, **fields
    )
    raise SubmitUnknownError from None


def _record_once(
    backfill: Backfill, credential: ProviderCredential, batch_id: str, keys: list[uuid.UUID]
) -> None:
    with transaction.atomic():
        current = Backfill.objects.select_for_update(of=("self",)).get(pk=backfill.pk)
        current.provider_batch_id = batch_id[:200]
        current.submitted_at = timezone.now()
        current.submitting_until = None
        llm.record_batch_calls(
            credential, current, model_version_id=current.model_version_id, communication_ids=keys
        )
        current.save(
            update_fields=[
                "provider_batch_id",
                "submitted_at",
                "submitting_until",
                "reserved_requests",
                "reserved_at",
                "updated_at",
            ]
        )
        items.mark_sent(backfill.pk, keys)
        org_services.note_credential_used(credential.pk, at=timezone.now(), error_code="")
        if current.status == BackfillStatus.CANCELLED:
            queue_cancellation(current)


# ---- cancelling ----------------------------------------------------------------------------


def cancel_quietly(client: batch_api.BatchClient, backfill: Backfill) -> None:
    """Ask the provider to cancel; whatever it answers, nothing more is done about it."""
    try:
        client.cancel(backfill.provider_batch_id)
    except errors.LlmCallError as exc:
        log.warning("backfill_cancel_failed", backfill_id=str(backfill.pk), code=exc.code)


def cancel_at_provider(backfill_id: uuid.UUID) -> str:
    """The provider asked to cancel the backfill's batch, best effort (the job's end)."""
    llm.require_permit()
    backfill = selectors.backfill_by_id(backfill_id)
    model = model_selectors.version_by_id(backfill.model_version_id) if backfill else None
    if backfill is None or model is None or not backfill.provider_batch_id:
        return STOPPED
    try:
        credential = llm.checked_credential(model, LlmCallPurpose.BACKFILL_BATCH)
        cancel_quietly(llm.batch_client_for(credential), backfill)
    except errors.LlmCallError, model_services.ModelVersionDisabledError:
        return SKIPPED
    return SETTLED

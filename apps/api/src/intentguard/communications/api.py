"""Batches of communications (ADR-0025): JSON records or a file in, progress and
per-record outcomes out. Session or API key; writes need `communications.ingest`. Also
the inbox's scan (ADR-0027) and the organization's LLM provider credentials (ADR-0036),
session only."""

from __future__ import annotations

import uuid
from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest, StreamingHttpResponse
from django.utils import timezone
from ninja import File, Form, Query, Router, Status, UploadedFile
from ninja.throttling import BaseThrottle

from intentguard.communications import selectors, services
from intentguard.communications.models import Batch, BatchSource, BatchStatus, RecordOutcome
from intentguard.communications.schemas import (
    BackfillCreateIn,
    BackfillEstimateOut,
    BackfillOut,
    BackfillPage,
    BackfillRangeIn,
    BatchCreateIn,
    BatchDefaultsIn,
    BatchOut,
    BatchPage,
    BatchRecordOut,
    BatchRecordPage,
    BatchRecordsIn,
    BatchRetryOut,
    BatchUploadFormIn,
    CommunicationIn,
    InboxScanOut,
    IngestedFileOut,
    IngestedFilePage,
)
from intentguard.communications.selectors import BatchProgress
from intentguard.communications.services import BatchDefaults
from intentguard.core import sse
from intentguard.core.auth import session_auth
from intentguard.core.envelope import Envelope, ok
from intentguard.core.errors import FieldError, InvalidInputError
from intentguard.core.pagination import paginate
from intentguard.core.throttling import ActorRateThrottle
from intentguard.domain.auth import Permission
from intentguard.domain.batch_files import MAX_FILE_BYTES, RecordFields, read_record
from intentguard.orgs import selectors as org_selectors
from intentguard.orgs import services as org_services
from intentguard.orgs.auth import api_key_auth
from intentguard.orgs.context import (
    ApiKeyActor,
    RequestActor,
    current_actor,
    current_membership,
    current_org,
)
from intentguard.orgs.models import Organization, ProviderCredential
from intentguard.orgs.schemas import LlmCredentialIn, LlmCredentialOut, LlmCredentialTestOut
from intentguard.orgs.services import require

batches_router = Router(tags=["batches"], auth=[session_auth, api_key_auth])
READ: list[BaseThrottle] = [ActorRateThrottle("read")]
WRITE: list[BaseThrottle] = [ActorRateThrottle("write")]

RECORDS_DESCRIPTION = (
    "Records are `CommunicationIn` objects, at most 1,000 per request and 10,000 per "
    "batch. Each one is ingested in a job of its own, exactly as "
    "`communications_create` would ingest it, and gets an outcome: `created`, "
    "`duplicate` (a replay of a stored communication, nothing written), `rejected` "
    "(with the fields at fault), `identity_conflict` (recorded for review) or `failed` "
    "(after retries). The batch is `completed` once every record is settled and every "
    "communication it created has been scored."
)
UPLOAD_DESCRIPTION = (
    "A `.jsonl`, `.csv` or `.zip` file of at most 50 MiB and 10,000 records "
    "(communication import format v1). CSV and JSONL carry the columns `text` "
    "(required), `channel`, `product_code`, `product_id`, `campaign_id`, `event_time`, "
    "`date_of_call`, `mid`, `phone`, `email`, `full_name`, `address`, "
    "`interaction_ref`, `idempotency_key`, `model` and `prompt_style`; a zip holds "
    "`.txt` transcripts whose fields come from their header blocks and `.eml` emails "
    "(channel `email`: the reply, the sender as the email identifier, the `Date`, the "
    "Message-ID's hash as the `interaction_ref`; never the file). A file that cannot "
    "be read is refused with 422 and nothing is stored; a record that cannot be read "
    "alone is `rejected` with its line or member, and the others go ahead. The "
    "defaults fill what records leave out. 202: the batch is processing."
)


EVENTS_RESPONSES: dict[str, Any] = {
    "responses": {
        200: {  # Ninja keys status codes as integers; a string beside them breaks the sort
            "description": (
                "Server-sent events: `progress` with the batch (`BatchOut`) whenever it "
                "changes, then `end` with it once it is done (completed, expired or failed; "
                "cancelled once the communications it created are scored)"
            ),
            "content": {"text/event-stream": {"schema": {"$ref": "#/components/schemas/BatchOut"}}},
        }
    }
}


def _defaults(values: BatchDefaultsIn) -> BatchDefaults:
    return BatchDefaults(
        channel=values.channel,
        product_code=values.product_code,
        product_id=values.product_id,
        campaign_id=values.campaign_id,
        model=values.model,
        prompt_style=values.prompt_style,
    )


def _fields(records: list[CommunicationIn]) -> list[RecordFields]:
    """The JSON records as batch records; a value outside the batch format's limits is a
    422 naming the record and the field."""
    fields: list[RecordFields] = []
    problems: list[FieldError] = []
    for index, item in enumerate(records):
        parsed = read_record(
            {
                "text": item.text,
                # `channel` defaults to "call" in the schema: only a channel the record
                # names itself may override the batch's default.
                "channel": item.channel if "channel" in item.model_fields_set else None,
                "product_id": item.product_id,
                "product_code": item.product_code,
                "campaign_id": item.campaign_id,
                "event_time": item.event_time,
                "date_of_call": item.date_of_call,
                "mid": item.customer.mid,
                "phone": item.customer.phone,
                "email": item.customer.email,
                "full_name": item.customer.full_name,
                "address": item.customer.address,
                "interaction_ref": item.interaction_ref,
                "idempotency_key": item.idempotency_key,
                "model": item.model,
                "prompt_style": item.prompt_style,
                "metadata": item.metadata,
            }
        )
        if parsed.fields is None:
            problems.extend(
                FieldError(f"records.{index}.{p.field}", p.message) for p in parsed.problems
            )
        else:
            fields.append(parsed.fields)
    if problems:
        raise InvalidInputError("Some records are not valid", fields=problems)
    return fields


def _out(batch: Batch, progress: BatchProgress) -> BatchOut:
    records = progress.record_counts()
    data: dict[str, Any] = {
        "id": batch.pk,
        "name": batch.name,
        "source": batch.source,
        "format": batch.format,
        "status": batch.status,
        "source_name": batch.source_name,
        "record_count": batch.record_count,
        "defaults": batch.defaults or {},
        "actor_display": batch.actor_display,
        "error": batch.error,
        "created_at": batch.created_at,
        "finalized_at": batch.finalized_at,
        "completed_at": batch.completed_at,
        "cancelled_at": batch.cancelled_at,
        "progress": {
            "records": records,
            "scoring": progress.scoring_counts(),
            "settled": batch.record_count - records[RecordOutcome.PENDING],
            "total": batch.record_count,
        },
    }
    return BatchOut.model_validate(data)


def _snapshot(org: Organization, batch_id: uuid.UUID) -> sse.Snapshot:
    """The batch as one line of JSON, and whether its stream is over: a cancelled batch's
    stream goes on until the communications it created are scored."""
    batch = selectors.batch_or_404(org, batch_id)
    progress = selectors.progress_of([batch.pk])[batch.pk]
    scoring = progress.scoring_counts()["pending"]
    done = batch.is_terminal and (batch.status != BatchStatus.CANCELLED or scoring == 0)
    return sse.Snapshot(data=_out(batch, progress).model_dump_json(), final=done)


def _caller(actor: RequestActor) -> str:
    if isinstance(actor, ApiKeyActor):
        return f"key:{actor.api_key.pk}"
    return f"member:{actor.pk}"


def _one(batch: Batch) -> BatchOut:
    batch.refresh_from_db()
    return _out(batch, selectors.progress_of([batch.pk])[batch.pk])


@batches_router.post(
    "",
    response={201: Envelope[BatchOut]},
    throttle=WRITE,
    operation_id="batches_create",
    summary="Create a batch of JSON records (open for more until finalized)",
    description=RECORDS_DESCRIPTION
    + " `finalize: true` closes the batch at once and queues its records.",
)
def create_batch(request: HttpRequest, payload: BatchCreateIn) -> Status[Envelope[BatchOut]]:
    actor = current_actor(request)
    require(actor, Permission.COMMUNICATIONS_INGEST)  # before the records are read
    batch = services.create_batch(
        actor=actor,
        name=payload.name,
        defaults=_defaults(payload.defaults),
        records=_fields(payload.records),
        finalize=payload.finalize,
    )
    return Status(201, ok(_one(batch)))


@batches_router.post(
    "/upload",
    response={202: Envelope[BatchOut]},
    throttle=WRITE,
    operation_id="batches_upload",
    summary="Upload a batch file (.jsonl, .csv, or .zip of .txt and .eml)",
    description=UPLOAD_DESCRIPTION,
)
def upload_batch(
    request: HttpRequest, details: Form[BatchUploadFormIn], file: File[UploadedFile]
) -> Status[Envelope[BatchOut]]:
    actor = current_actor(request)
    require(actor, Permission.COMMUNICATIONS_INGEST)  # before the file is read
    if (file.size or 0) > MAX_FILE_BYTES:
        message = f"The file exceeds {MAX_FILE_BYTES // (1024 * 1024)} MiB"
        raise InvalidInputError(message, fields=[FieldError("file", message)])
    batch = services.upload_batch(
        actor=actor,
        filename=file.name or "",
        data=file.read(),
        defaults=_defaults(details),
        name=details.name,
    )
    return Status(202, ok(_one(batch)))


@batches_router.post(
    "/{batch_id}/records",
    response=Envelope[BatchOut],
    throttle=WRITE,
    operation_id="batches_records_add",
    summary="Add records to an open batch",
    description=RECORDS_DESCRIPTION
    + " 409 `batch_not_open` once the batch is finalized, cancelled or expired; 422 "
    "`batch_too_large` past 10,000 records.",
)
def add_records(
    request: HttpRequest, batch_id: uuid.UUID, payload: BatchRecordsIn
) -> Envelope[BatchOut]:
    actor = current_actor(request)
    require(actor, Permission.COMMUNICATIONS_INGEST)
    batch = services.add_records(actor=actor, batch_id=batch_id, records=_fields(payload.records))
    return ok(_one(batch))


@batches_router.post(
    "/{batch_id}/finalize",
    response=Envelope[BatchOut],
    throttle=WRITE,
    operation_id="batches_finalize",
    summary="Close an open batch and queue its records",
    description="Idempotent: a batch already finalized comes back as it is. 409 "
    "`batch_not_open` for a cancelled or expired batch; 422 `batch_empty` without records.",
)
def finalize_batch(request: HttpRequest, batch_id: uuid.UUID) -> Envelope[BatchOut]:
    batch = services.finalize_batch(actor=current_actor(request), batch_id=batch_id)
    return ok(_one(batch))


@batches_router.get(
    "",
    response=Envelope[BatchPage],
    throttle=READ,
    operation_id="batches_list",
    summary="Batches, newest first",
)
def list_batches(
    request: HttpRequest,
    status: BatchStatus | None = Query(default=None),
    source: BatchSource | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[BatchPage]:
    queryset = selectors.batches_of(current_org(request), status=status, source=source)
    page = paginate(queryset, cursor=cursor, limit=limit)
    progress = selectors.progress_of([batch.pk for batch in page.items])
    items = [_out(batch, progress[batch.pk]) for batch in page.items]
    return ok(BatchPage(items=items, next_cursor=page.next_cursor))


@batches_router.get(
    "/{batch_id}",
    response=Envelope[BatchOut],
    throttle=READ,
    operation_id="batches_get",
    summary="A batch and its progress",
)
def get_batch(request: HttpRequest, batch_id: uuid.UUID) -> Envelope[BatchOut]:
    batch = selectors.batch_or_404(current_org(request), batch_id)
    return ok(_out(batch, selectors.progress_of([batch.pk])[batch.pk]))


@batches_router.get(
    "/{batch_id}/records",
    response=Envelope[BatchRecordPage],
    throttle=READ,
    operation_id="batches_records_list",
    summary="A batch's records and their outcomes, in file order",
)
def list_records(
    request: HttpRequest,
    batch_id: uuid.UUID,
    outcome: RecordOutcome | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[BatchRecordPage]:
    batch = selectors.batch_or_404(current_org(request), batch_id)
    page = paginate(
        selectors.records_of(batch, outcome=outcome), cursor=cursor, limit=limit, descending=False
    )
    items = [BatchRecordOut.from_orm(record) for record in page.items]
    return ok(BatchRecordPage(items=items, next_cursor=page.next_cursor))


@batches_router.get(
    "/{batch_id}/events",
    throttle=READ,
    operation_id="batches_events",
    summary="A batch's progress as server-sent events",
    description=(
        "A `progress` event carries the batch whenever it changes; an `end` event carries "
        "it once it is done, and the stream closes. Each event is a whole snapshot, so "
        "subscribing again needs no replay. A stream lasts at most five minutes and then "
        "closes without an `end`: subscribe again until one arrives. 429 `rate_limited` "
        "past 10 open streams per member or key."
    ),
    openapi_extra=EVENTS_RESPONSES,
)
async def batch_events(request: HttpRequest, batch_id: uuid.UUID) -> StreamingHttpResponse:
    org = current_org(request)
    actor = current_actor(request)
    caller = _caller(actor)
    sse.slots.check(caller)  # a 429 before the stream opens
    first = await sync_to_async(sse.released(lambda: _snapshot(org, batch_id)))()  # or a 404
    response = StreamingHttpResponse(
        sse.stream(
            lambda: _snapshot(org, batch_id),
            first=first,
            still_allowed=lambda: org_selectors.still_active(actor),
            caller=caller,
            org_id=org.pk,
        ),
        content_type="text/event-stream",
    )
    response["Cache-Control"] = "no-cache, no-transform"
    response["X-Accel-Buffering"] = "no"  # proxies that buffer by default pass it through
    return response


@batches_router.post(
    "/{batch_id}/cancel",
    response=Envelope[BatchOut],
    throttle=WRITE,
    operation_id="batches_cancel",
    summary="Stop a batch: its pending records are cancelled",
    description="Communications already created stay and are scored. Idempotent for a "
    "cancelled batch; 409 `batch_finished` once it is completed, expired or failed.",
)
def cancel_batch(request: HttpRequest, batch_id: uuid.UUID) -> Envelope[BatchOut]:
    batch = services.cancel_batch(actor=current_actor(request), batch_id=batch_id)
    return ok(_one(batch))


@batches_router.post(
    "/{batch_id}/retry",
    response=Envelope[BatchRetryOut],
    throttle=WRITE,
    operation_id="batches_retry",
    summary="Queue a batch's failed and conflicting records and failed scoring again",
    description="Records that ended `failed` or `identity_conflict` and still hold their "
    "text go back to `pending` with a new job (resolve conflicts in the review queue "
    "first); the batch's communications whose scoring failed are scored again. The "
    "answer says how many of each were queued (both 0 when nothing could be: retention "
    "removed the text) and the batch afterwards. 409 `batch_not_retryable` for an open, "
    "cancelled, expired or failed batch.",
)
def retry_batch(request: HttpRequest, batch_id: uuid.UUID) -> Envelope[BatchRetryOut]:
    actor = current_actor(request)
    report = services.retry_batch(actor=actor, batch_id=batch_id)
    batch = _one(selectors.batch_or_404(actor.org, batch_id))
    return ok(BatchRetryOut(records=report.records, scoring=report.scoring, batch=batch))


# ---- the inbox (ADR-0027) ---------------------------------------------------------------------
# Mounted at /orgs/current/inbox: the organization's, but the orgs slice cannot reach the
# communications slice that reads it.
inbox_router = Router(tags=["inbox"], auth=[session_auth, api_key_auth])


@inbox_router.post(
    "/scan",
    response={202: Envelope[InboxScanOut]},
    auth=session_auth,
    throttle=WRITE,
    operation_id="inbox_scan",
    summary="Read the organization's inbox now",
    description="Owners and admins. Queues a read of the inbox (`inbox_prefix` in the "
    "object store), which the hourly run would otherwise do: each new or changed "
    "`.jsonl`, `.csv` or `.zip` becomes a batch, and loose `.txt` and `.eml` files "
    "share one. "
    "`queued` is false when a scan already waits; it reads the same files. 409 "
    "`inbox_disabled` while the inbox is off.",
)
def scan_inbox(request: HttpRequest) -> Status[Envelope[InboxScanOut]]:
    queued = services.request_scan(actor=current_actor(request))
    return Status(202, ok(InboxScanOut(queued=queued)))


@inbox_router.get(
    "/files",
    response=Envelope[IngestedFilePage],
    throttle=READ,
    operation_id="inbox_files_list",
    summary="The files discovery saw in the inbox, newest first",
    description="One row per version of a file: `ingested` (its batch), `failed` (it "
    "could not be read; its batch failed with the reason) or `skipped` (a type the "
    "inbox does not read, or over 50 MiB).",
)
def list_inbox_files(
    request: HttpRequest,
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[IngestedFilePage]:
    page = paginate(selectors.inbox_files(current_org(request)), cursor=cursor, limit=limit)
    items = [IngestedFileOut.from_orm(row) for row in page.items]
    return ok(IngestedFilePage(items=items, next_cursor=page.next_cursor))


# ---- LLM provider credentials (ADR-0036) ---------------------------------------------------
# The orgs slice's credentials, served by this slice, which records their calls: today's
# count beside each, and the test call, which goes out through this slice's call path.
llm_credentials_router = Router(tags=["llm"], auth=session_auth)
LLM_DESCRIPTION = (
    "Session only (API keys are refused) and throttled; credentials.manage (owners and "
    "admins). The secret is write-only: no response, log, span or audit event holds it."
)


def _credential_out(
    credential: ProviderCredential, counts: dict[uuid.UUID, int]
) -> LlmCredentialOut:
    return LlmCredentialOut.from_orm(credential).model_copy(
        update={
            "calls_today": counts.get(credential.pk, 0),
            "consent_granted": org_selectors.consent_granted(credential.org_id, credential.host),
        }
    )


@llm_credentials_router.get(
    "",
    response=Envelope[list[LlmCredentialOut]],
    throttle=READ,
    operation_id="llm_credentials_list",
    summary="The organization's LLM provider credentials, with today's calls",
    description=LLM_DESCRIPTION,
)
def list_llm_credentials(request: HttpRequest) -> Envelope[list[LlmCredentialOut]]:
    membership = current_membership(request)
    credentials = org_services.credentials_for(actor=membership)
    counts = selectors.calls_today_by_credential(membership.org, timezone.now())
    return ok([_credential_out(credential, counts) for credential in credentials])


@llm_credentials_router.post(
    "",
    response={201: Envelope[LlmCredentialOut]},
    throttle=WRITE,
    operation_id="llm_credentials_create",
    summary="Add an LLM provider credential",
    description=(
        f"{LLM_DESCRIPTION} The endpoint must be on the operator's allowlist (422 "
        "`host_not_allowed`; 422 `endpoint_invalid` for user info, a query, a fragment or an "
        "odd path); 409 `llm_unavailable` when the server has no CREDENTIALS_KEYS; 409 "
        "`credential_label_taken`."
    ),
)
def create_llm_credential(
    request: HttpRequest, payload: LlmCredentialIn
) -> Status[Envelope[LlmCredentialOut]]:
    credential = org_services.create_credential(
        actor=current_membership(request),
        label=payload.label,
        base_url=payload.base_url,
        model=payload.model,
        secret=payload.secret,
        daily_request_cap=payload.daily_request_cap,
        provider=payload.provider,
    )
    return Status(201, ok(_credential_out(credential, {})))


@llm_credentials_router.delete(
    "/{credential_id}",
    response=Envelope[LlmCredentialOut],
    throttle=WRITE,
    operation_id="llm_credentials_revoke",
    summary="Revoke an LLM provider credential, for good (the row is kept)",
    description=(
        f"{LLM_DESCRIPTION} The sealed secret is emptied and every later call through it is "
        "refused (`llm_credential_revoked`). Revoking a revoked credential writes nothing."
    ),
)
def revoke_llm_credential(
    request: HttpRequest, credential_id: uuid.UUID
) -> Envelope[LlmCredentialOut]:
    membership = current_membership(request)
    credential = org_services.revoke_credential(actor=membership, credential_id=credential_id)
    counts = selectors.calls_today_by_credential(membership.org, timezone.now())
    return ok(_credential_out(credential, counts))


@llm_credentials_router.post(
    "/{credential_id}/test",
    response=Envelope[LlmCredentialTestOut],
    throttle=WRITE,
    operation_id="llm_credentials_test",
    summary="Send one fixed, invented sentence through the credential",
    description=(
        f"{LLM_DESCRIPTION} Needs no consent (no customer's words leave), but meets the "
        "allowlist and the daily cap (409 `llm_daily_cap_reached`), and counts as a call. "
        "Answers the outcome and the latency; a provider's failure is an outcome, not an "
        "error. 409 `credential_revoked`."
    ),
)
def try_llm_credential(
    request: HttpRequest, credential_id: uuid.UUID
) -> Envelope[LlmCredentialTestOut]:
    trial = services.try_credential(actor=current_membership(request), credential_id=credential_id)
    return ok(
        LlmCredentialTestOut(
            outcome=trial.outcome,
            latency_ms=trial.latency_ms,
            status_code=trial.status_code,
            llm_call_id=trial.call.pk,
        )
    )


# ---- backfills (ADR-0036, slice 4.11) ------------------------------------------------------
# A model version scoring a campaign's past communications as shadow assessments. The model's
# routes sit under `/models/{model_id}`, the backfill's own under `/backfills`: both routers
# are this slice's, session only and throttled, `research.manage`.
model_backfills_router = Router(tags=["backfills"], auth=session_auth)
backfills_router = Router(tags=["backfills"], auth=session_auth)
BACKFILL_DESCRIPTION = (
    "Session only (API keys are refused) and throttled; research.manage (owners, admins and "
    "researchers). A backfill writes shadow assessments only: never an assessment that decides, "
    "nor a decision."
)


def _asked(model_id: uuid.UUID, payload: BackfillRangeIn) -> services.BackfillRange:
    return services.BackfillRange(
        model_version_id=model_id,
        campaign_id=payload.campaign_id,
        range_from=payload.range_from,
        range_to=payload.range_to,
        limit=payload.limit,
        mode=payload.mode,
        prompt_style=payload.prompt_style or None,
    )


@model_backfills_router.post(
    "/{model_id}/backfills/estimate",
    response=Envelope[BackfillEstimateOut],
    throttle=WRITE,
    operation_id="backfills_estimate",
    summary="What scoring a past period with a model version would do (writes nothing)",
    description=(
        f"{BACKFILL_DESCRIPTION} The count of communications in range, the characters that "
        "would be sent (masked and cut as a call sends them; measured on a sample past 500 "
        "communications, and `characters_sampled` says so), the credential's requests left "
        "today, whether an owner has consented to its host, and a `count_token` that starts "
        "the backfill. 404 for a model version the organization may not shadow (disabled, "
        "another organization's) or a campaign that is not its own; 422 "
        "`backfill_mode_unsupported` for `provider_batch` on a model whose provider has no "
        "batch interface."
    ),
)
def estimate_backfill(
    request: HttpRequest, model_id: uuid.UUID, payload: BackfillRangeIn
) -> Envelope[BackfillEstimateOut]:
    found = services.estimate_backfill(
        actor=current_membership(request), asked=_asked(model_id, payload)
    )
    return ok(
        BackfillEstimateOut(
            count=found.count,
            requests=found.requests,
            characters=found.characters,
            characters_sampled=found.sampled,
            request_bytes=found.request_bytes,
            cap_remaining=found.cap_remaining,
            consent_granted=found.consent_granted,
            batch_supported=found.batch_supported,
            fits_one_batch=found.fits_one_batch,
            count_token=found.count_token,
        )
    )


@model_backfills_router.post(
    "/{model_id}/backfills",
    response={201: Envelope[BackfillOut]},
    throttle=WRITE,
    operation_id="backfills_create",
    summary="Score a past period with a model version, as shadow assessments",
    description=(
        f"{BACKFILL_DESCRIPTION} Counts again and answers 422 `backfill_changed` when the count "
        "is not the one `count_token` names (estimate again); 422 `backfill_empty` when there "
        "is nothing to score; 422 `backfill_too_large_for_batch` when a provider batch cannot "
        "hold the range; 409 `consent_missing` without an owner's consent for the credential's "
        "host; 409 `llm_daily_cap_reached` when the credential has fewer requests left today "
        "than the range holds; 409 `backfill_in_progress` while the model version is being "
        "backfilled on the campaign. Audited as `backfill.started`."
    ),
)
def create_backfill(
    request: HttpRequest, model_id: uuid.UUID, payload: BackfillCreateIn
) -> Status[Envelope[BackfillOut]]:
    backfill = services.start_backfill(
        actor=current_membership(request),
        asked=_asked(model_id, payload),
        token=payload.count_token,
    )
    return Status(201, ok(BackfillOut.from_orm(backfill)))


@model_backfills_router.get(
    "/{model_id}/backfills",
    response=Envelope[BackfillPage],
    throttle=READ,
    operation_id="backfills_list",
    summary="A model version's backfills, newest first, with their progress",
    description=BACKFILL_DESCRIPTION,
)
def list_backfills(
    request: HttpRequest,
    model_id: uuid.UUID,
    cursor: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> Envelope[BackfillPage]:
    rows = services.backfills_of(actor=current_membership(request), model_id=model_id)
    page = paginate(rows, cursor=cursor, limit=limit)
    items = [BackfillOut.from_orm(row) for row in page.items]
    return ok(BackfillPage(items=items, next_cursor=page.next_cursor))


@backfills_router.get(
    "/{backfill_id}",
    response=Envelope[BackfillOut],
    throttle=READ,
    operation_id="backfills_get",
    summary="One backfill and its progress",
    description=BACKFILL_DESCRIPTION,
)
def get_backfill(request: HttpRequest, backfill_id: uuid.UUID) -> Envelope[BackfillOut]:
    backfill = services.backfill_of(actor=current_membership(request), backfill_id=backfill_id)
    return ok(BackfillOut.from_orm(backfill))


@backfills_router.post(
    "/{backfill_id}/cancel",
    response=Envelope[BackfillOut],
    throttle=WRITE,
    operation_id="backfills_cancel",
    summary="Cancel a running backfill: what has not been sent is not sent",
    description=(
        f"{BACKFILL_DESCRIPTION} Jobs not yet run make no call. A provider batch is asked to "
        "cancel (best effort); the results of the requests the provider had already processed "
        "are stored when it ends. 409 `backfill_not_running`. Audited as `backfill.cancelled`."
    ),
)
def cancel_backfill(request: HttpRequest, backfill_id: uuid.UUID) -> Envelope[BackfillOut]:
    backfill = services.cancel_backfill(actor=current_membership(request), backfill_id=backfill_id)
    return ok(BackfillOut.from_orm(backfill))

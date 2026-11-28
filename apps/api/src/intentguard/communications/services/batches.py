"""Batch ingestion (ADR-0025): stage records, finalize, ingest each record in a job of
its own through `ingest`, and finish the batch when nothing is pending.

A record's outcome commits with its effect. The record that creates a communication
is marked `created` in the write transaction `ingest` runs (`batch_record_id`); every
other outcome is written after `ingest` returned or raised, and re-running a record's
job finds it settled or replays the same answer. The staged text goes with the final
outcome; the retryable ones (`failed`, `identity_conflict`) keep it for a retry until
the retention window. Messages and audit payloads hold counts, codes and field
names, never a value from a record.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import structlog
from django.db import transaction
from django.utils import timezone
from procrastinate.jobs import Job

from intentguard.audit.services import record as audit_record
from intentguard.catalog import selectors as catalog_selectors
from intentguard.communications import selectors
from intentguard.communications.models import (
    RETRYABLE_OUTCOMES,
    Batch,
    BatchFormat,
    BatchRecord,
    BatchSource,
    BatchStatus,
    Channel,
    RecordOutcome,
    Source,
)
from intentguard.communications.services.actors import DISCOVERY_ACTOR, discovery_actor
from intentguard.communications.services.ingestion import (
    IngestRequest,
    RecordSettledError,
    ingest,
    product_named_in,
)
from intentguard.core import queue
from intentguard.core.errors import (
    ConflictError,
    DomainError,
    FieldError,
    ForbiddenError,
    InvalidInputError,
)
from intentguard.customers.services import IdentityConflictError
from intentguard.domain.audit import AuditAction, AuditActor
from intentguard.domain.auth import Permission
from intentguard.domain.batch_files import (
    MAX_RECORDS,
    BatchFileError,
    ParsedRecord,
    RecordFields,
    parse_batch_file,
)
from intentguard.domain.extraction import extract_fields
from intentguard.domain.masking import mask_text
from intentguard.modelregistry.services import (
    check_prompt_style,
    check_style_accepted,
    resolve_model,
)
from intentguard.orgs import selectors as org_selectors
from intentguard.orgs.context import Actor, ApiKeyActor, SystemActor, audit_actor
from intentguard.orgs.models import Organization
from intentguard.orgs.services import require

log = structlog.get_logger(__name__)

INGEST_TASK = "ingest_batch_record"
BATCH_QUEUE = "batches"
BATCH_INGEST_PRIORITY = 10  # below every scoring job (ADR-0025)
MAX_RECORDS_PER_REQUEST = 1_000
OPEN_BATCH_LIMIT = timedelta(hours=24)
DEFER_CHUNK = 1_000
INSERT_ROWS = 500
INSERT_BYTES = 4 * 1024 * 1024
SYSTEM_ACTOR = "batches"
_EXTENSION = re.compile(r"\.[A-Za-z]{1,5}$")
_PRODUCT_FIELDS = ("product_code", "product_id", "campaign_id")


class BatchNotOpenError(ConflictError):
    code = "batch_not_open"
    title = "Batch not open"


class BatchTooLargeError(InvalidInputError):
    code = "batch_too_large"
    title = "Batch too large"


class BatchEmptyError(InvalidInputError):
    code = "batch_empty"
    title = "Batch empty"


class BatchFinishedError(ConflictError):
    code = "batch_finished"
    title = "Batch finished"


@dataclass(frozen=True, slots=True)
class BatchDefaults:
    """What a batch's records take when they leave it out. The product and campaign
    apply only to records that name none of the three."""

    channel: str | None = None
    product_code: str | None = None
    product_id: uuid.UUID | None = None
    campaign_id: uuid.UUID | None = None
    model: str | None = None
    prompt_style: str | None = None

    def stored(self) -> dict[str, str]:
        values = {
            "channel": self.channel,
            "product_code": self.product_code,
            "product_id": self.product_id,
            "campaign_id": self.campaign_id,
            "model": self.model,
            "prompt_style": self.prompt_style,
        }
        return {name: str(value) for name, value in values.items() if value not in (None, "")}


# ---- staging -------------------------------------------------------------------------


def create_batch(
    *,
    actor: Actor,
    defaults: BatchDefaults,
    name: str = "",
    records: Sequence[RecordFields] = (),
    finalize: bool = False,
) -> Batch:
    """A batch of JSON records, open for more until it is finalized (here, or later)."""
    require(actor, Permission.COMMUNICATIONS_INGEST)
    _check_request_size(records)
    stored_defaults = _checked_defaults(actor.org, defaults)
    with transaction.atomic():
        batch = Batch.objects.create(
            org=actor.org,
            source=BatchSource.API,
            format=BatchFormat.JSON,
            name=name.strip()[:200],
            defaults=stored_defaults,
            **creator_fields(actor),
        )
        stage_records(batch, [ParsedRecord(line=None, member="", fields=r) for r in records])
        audit_batch(
            actor,
            batch,
            AuditAction.BATCH_CREATED,
            {"source": batch.source, "format": batch.format, "records": batch.record_count},
        )
        if finalize:
            finalize_locked(actor, batch)
    if finalize:
        finish_batch_if_done(batch.pk)
    return batch


def upload_batch(
    *, actor: Actor, filename: str, data: bytes, defaults: BatchDefaults, name: str = ""
) -> Batch:
    """A `.jsonl`, `.csv` or `.zip` file as a batch, staged and finalized at once. A file
    that cannot be read refuses the upload and stores nothing; a record that cannot be
    read alone is staged `rejected` and the others go ahead."""
    require(actor, Permission.COMMUNICATIONS_INGEST)
    stored_defaults = _checked_defaults(actor.org, defaults)
    try:
        parsed = parse_batch_file(filename=filename, data=data)
    except BatchFileError as exc:
        raise InvalidInputError(str(exc), fields=[FieldError("file", str(exc))]) from exc
    with transaction.atomic():
        batch = Batch.objects.create(
            org=actor.org,
            source=BatchSource.UPLOAD,
            format=parsed.format,
            name=name.strip()[:200],
            source_name=shown_name(actor.org, filename),
            defaults=stored_defaults,
            **creator_fields(actor),
        )
        rejected = stage_records(batch, parsed.records)
        audit_batch(
            actor,
            batch,
            AuditAction.BATCH_CREATED,
            {
                "source": batch.source,
                "format": batch.format,
                "records": batch.record_count,
                "rejected": rejected,
            },
        )
        finalize_locked(actor, batch)
    finish_batch_if_done(batch.pk)
    return batch


def add_records(*, actor: Actor, batch_id: uuid.UUID, records: Sequence[RecordFields]) -> Batch:
    """More records for an open batch, up to its limit."""
    require(actor, Permission.COMMUNICATIONS_INGEST)
    _check_request_size(records, at_least_one=True)
    with transaction.atomic():
        batch = locked_batch(actor.org, batch_id)
        _check_creator(actor, batch)
        if batch.status != BatchStatus.OPEN:
            raise BatchNotOpenError(f"The batch is {batch.status}; it takes no more records")
        stage_records(batch, [ParsedRecord(line=None, member="", fields=r) for r in records])
        audit_batch(
            actor,
            batch,
            AuditAction.BATCH_RECORDS_ADDED,
            {"added": len(records), "records": batch.record_count},
        )
    return batch


def finalize_batch(*, actor: Actor, batch_id: uuid.UUID) -> Batch:
    """Close an open batch and queue its records. A batch already finalized comes back
    as it is, so an integrator may retry the call."""
    require(actor, Permission.COMMUNICATIONS_INGEST)
    with transaction.atomic():
        batch = locked_batch(actor.org, batch_id)
        _check_creator(actor, batch)
        if batch.status in (BatchStatus.PROCESSING, BatchStatus.COMPLETED):
            return batch
        if batch.status != BatchStatus.OPEN:
            raise BatchNotOpenError(f"The batch is {batch.status}; it cannot be finalized")
        finalize_locked(actor, batch)
    finish_batch_if_done(batch.pk)
    batch.refresh_from_db()
    return batch


def cancel_batch(*, actor: Actor, batch_id: uuid.UUID) -> Batch:
    """Stop an open or processing batch: its pending records are cancelled and give up
    their text; their queued jobs find them settled and return. Communications already
    created stay and are scored. Any ingest holder may stop a batch (it ingests nothing
    on anyone's behalf); a batch already cancelled comes back as it is."""
    require(actor, Permission.COMMUNICATIONS_INGEST)
    with transaction.atomic():
        batch = locked_batch(actor.org, batch_id)
        if batch.status == BatchStatus.CANCELLED:
            return batch
        if batch.status not in (BatchStatus.OPEN, BatchStatus.PROCESSING):
            raise BatchFinishedError(f"The batch is {batch.status}; there is nothing to cancel")
        now = timezone.now()
        cancelled = BatchRecord.objects.filter(batch=batch, outcome=RecordOutcome.PENDING).update(
            outcome=RecordOutcome.CANCELLED,
            payload=None,
            error_code="cancelled",
            error="Cancelled before it was ingested",
            finished_at=now,
            updated_at=now,
        )
        # A cancelled batch is never retried: its failed and conflicting records give up
        # the text they kept for a retry, and keep their outcomes.
        BatchRecord.objects.filter(
            batch=batch, outcome__in=RETRYABLE_OUTCOMES, payload__isnull=False
        ).update(payload=None, updated_at=now)
        batch.status = BatchStatus.CANCELLED
        batch.cancelled_at = now
        batch.save(update_fields=["status", "cancelled_at", "updated_at"])
        audit_batch(actor, batch, AuditAction.BATCH_CANCELLED, {"cancelled": cancelled})
    return batch


def _check_request_size(records: Sequence[RecordFields], *, at_least_one: bool = False) -> None:
    if len(records) > MAX_RECORDS_PER_REQUEST:
        raise InvalidInputError(
            f"Send at most {MAX_RECORDS_PER_REQUEST:,} records per request",
            fields=[FieldError("records", f"at most {MAX_RECORDS_PER_REQUEST:,}")],
        )
    if at_least_one and not records:
        raise InvalidInputError(
            "Send at least one record", fields=[FieldError("records", "is empty")]
        )


def _checked_defaults(org: Organization, defaults: BatchDefaults) -> dict[str, str]:
    """The defaults as stored, after the checks that would refuse every record: an
    unknown channel, product, campaign or model. Whether a campaign is open is each
    record's check, when it is ingested."""
    if defaults.channel and defaults.channel not in Channel.values:
        raise InvalidInputError(
            "Unknown channel", fields=[FieldError("channel", "is not a known channel")]
        )
    campaign = None
    if any(getattr(defaults, name) for name in _PRODUCT_FIELDS):
        campaign = catalog_selectors.campaign_for(
            org,
            campaign_id=defaults.campaign_id,
            product_id=defaults.product_id,
            product_code=defaults.product_code,
        )
    if defaults.model:
        resolve_model(org, defaults.model, defaults.prompt_style)
    elif defaults.prompt_style:
        # The model the defaults settle (ADR-0030): their campaign's current policy's,
        # else the default; with no campaign, each record's, so a style no active model
        # takes is refused.
        if campaign is not None:
            named = catalog_selectors.current_policy(campaign).model_version
            if named is None:
                resolve_model(org, None, defaults.prompt_style)
            else:
                check_prompt_style(named, defaults.prompt_style)
        else:
            check_style_accepted(org, defaults.prompt_style)
    return defaults.stored()


def creator_fields(actor: Actor) -> dict[str, Any]:
    """Who the batch's jobs act for, and the name the screens show. The system names
    neither a user nor a key: its batches' source says who acts (`_acting_for`)."""
    display = audit_actor(actor).display[:200]
    if isinstance(actor, ApiKeyActor):
        return {"api_key": actor.api_key, "created_by": None, "actor_display": display}
    if isinstance(actor, SystemActor):
        return {"api_key": None, "created_by": None, "actor_display": display}
    return {"created_by": actor.user, "api_key": None, "actor_display": display}


def shown_name(org: Organization, name: str) -> str:
    """A file or member name as it is kept: masked like transcripts when the
    organization masks (a recording's name often carries the number). An email address
    takes the extension with it ("a@example.com.csv" is one address), so a letters-only
    extension the masking removed is put back; it cannot carry a number or an address."""
    if org.mask_pii:
        masked = mask_text(name, region=org.default_region)
        extension = _EXTENSION.search(name)
        if extension and not masked.endswith(extension.group()):
            masked += extension.group()
        name = masked
    return name[:255]


def stage_records(batch: Batch, parsed: Sequence[ParsedRecord]) -> int:
    """The records, after the ones the batch holds; those that cannot be read alone are
    staged `rejected` at once, without their text. Returns how many were."""
    start = batch.record_count
    if start + len(parsed) > MAX_RECORDS:
        raise BatchTooLargeError(f"A batch holds at most {MAX_RECORDS:,} records")
    now = timezone.now()
    rows: list[BatchRecord] = []
    rejected = 0
    for offset, item in enumerate(parsed, start=1):
        row = BatchRecord(
            org=batch.org,
            batch=batch,
            position=start + offset,
            line=item.line,
            member=shown_name(batch.org, item.member),
        )
        if item.fields is None:
            rejected += 1
            row.outcome = RecordOutcome.REJECTED
            row.error_code = InvalidInputError.code
            row.errors = [{"field": p.field, "message": p.message} for p in item.problems]
            row.error = _unreadable_message(item, batch.format)
            row.finished_at = now
        else:
            row.payload = item.fields.payload()
        rows.append(row)
    for chunk in _by_size(rows):
        BatchRecord.objects.bulk_create(chunk)
    batch.record_count = start + len(parsed)
    batch.save(update_fields=["record_count", "updated_at"])
    return rejected


def _by_size(rows: Sequence[BatchRecord]) -> Iterator[list[BatchRecord]]:
    """The rows in INSERTs of at most `INSERT_ROWS` rows and about `INSERT_BYTES` of
    text, so 100 MiB of transcripts never travel in one statement."""
    chunk: list[BatchRecord] = []
    size = 0
    for row in rows:
        weight = len((row.payload or {}).get("text", "")) + len(row.member)
        if chunk and (len(chunk) >= INSERT_ROWS or size + weight > INSERT_BYTES):
            yield chunk
            chunk, size = [], 0
        chunk.append(row)
        size += weight
    if chunk:
        yield chunk


def _unreadable_message(item: ParsedRecord, batch_format: str) -> str:
    if not item.message:
        return "The record has fields that are not valid"
    if item.line is not None:
        return f"Line {item.line} {item.message}"
    if batch_format == BatchFormat.TXT:  # an inbox's loose text files (ADR-0027)
        return f"The file {item.message}"
    return f"The member {item.message}"


def locked_batch(org: Organization, batch_id: uuid.UUID) -> Batch:
    """The organization's batch, locked for the change (404 for another's). `NO KEY`:
    records and communications reference the row, and their inserts check it. `OF
    self`: the organization row the join reads stays unlocked (`allocate_mid` locks
    it for every new customer)."""
    batch = (
        Batch.objects.for_org(org)
        .select_for_update(no_key=True, of=("self",))
        .select_related("org")
        .filter(pk=batch_id)
        .first()
    )
    if batch is None:
        selectors.batch_or_404(org, batch_id)  # raises
        raise AssertionError  # unreachable
    return batch


def finalize_locked(actor: Actor, batch: Batch) -> None:
    if batch.record_count == 0:
        raise BatchEmptyError("The batch has no records")
    now = timezone.now()
    batch.status = BatchStatus.PROCESSING
    batch.finalized_at = now
    batch.save(update_fields=["status", "finalized_at", "updated_at"])
    pending = selectors.pending_record_ids(batch)
    defer_records(pending)
    audit_batch(
        actor,
        batch,
        AuditAction.BATCH_FINALIZED,
        {"records": batch.record_count, "queued": len(pending)},
    )


def defer_records(record_ids: Sequence[uuid.UUID]) -> None:
    """One ingest job per record, in the caller's transaction (`core.queue`: also when
    the caller is itself a job), in chunks. Each job's key is its record's: runs of one
    record never overlap, and one waits at a time."""
    for start in range(0, len(record_ids), DEFER_CHUNK):
        queue.defer_many([record_job(pk) for pk in record_ids[start : start + DEFER_CHUNK]])


def record_job(record_id: uuid.UUID) -> Job:
    return queue.job(
        task=INGEST_TASK,
        queue=BATCH_QUEUE,
        priority=BATCH_INGEST_PRIORITY,
        key=record_key(record_id),
        record_id=str(record_id),
    )


def record_key(record_id: uuid.UUID | str) -> str:
    return f"batch-record:{record_id}"


# ---- one record's job -------------------------------------------------------------------


def ingest_record(record_id: uuid.UUID, *, attempt: int = 1) -> str | None:
    """Ingest one staged record and settle its outcome; None when there was nothing to
    do (the record is gone or already settled). An unexpected error propagates for the
    job to retry; `mark_record_failed` settles the record after the last one."""
    record = selectors.record_for_ingest(record_id)
    if record is None or record.outcome != RecordOutcome.PENDING:
        return None
    actor = _acting_for(record.batch)
    if actor is None:
        return _settle(
            record,
            RecordOutcome.REJECTED,
            attempt=attempt,
            code="forbidden",
            error="The batch's creator can no longer submit communications",
        )
    return _submit(record, actor, attempt=attempt)


def _submit(record: BatchRecord, actor: Actor, *, attempt: int) -> str | None:
    """The record through `ingest`, as the batch's creator, and the outcome it gives."""
    try:
        result = ingest(actor=actor, request=_ingest_request(record.batch, record))
    except RecordSettledError:
        return None
    except IdentityConflictError as exc:
        return _settle(
            record,
            RecordOutcome.IDENTITY_CONFLICT,
            attempt=attempt,
            code=exc.code,
            error=exc.detail or exc.title,
            conflict_id=exc.conflict.pk,
            keep_payload=True,
        )
    except DomainError as exc:
        return _settle(
            record,
            RecordOutcome.REJECTED,
            attempt=attempt,
            code=exc.code,
            error=exc.detail or exc.title,
            fields=exc.fields,
        )
    if not result.created:
        return _settle(
            record,
            RecordOutcome.DUPLICATE,
            attempt=attempt,
            communication_id=result.communication.pk,
        )
    # Settled with the communication, inside the write transaction.
    BatchRecord.objects.filter(pk=record.pk).update(attempts=attempt)
    finish_batch_if_done(record.batch_id)
    return RecordOutcome.CREATED


def mark_record_failed(record_id: uuid.UUID, error: str, *, attempt: int) -> None:
    """The last run of a record's job failed: the record is `failed` with a safe error,
    and keeps its text for a retry."""
    record = selectors.record_for_ingest(record_id)
    if record is None or record.outcome != RecordOutcome.PENDING:
        return
    _settle(
        record,
        RecordOutcome.FAILED,
        attempt=attempt,
        code="failed",
        error=error,
        keep_payload=True,
    )


def _acting_for(batch: Batch) -> Actor | None:
    """The batch's creator as they are now: the member's current membership, or the key
    while it is not revoked. None once they can no longer act for the organization. An
    inbox's batches act as discovery, for as long as they run (ADR-0027)."""
    if batch.source == BatchSource.DISCOVERY:
        return discovery_actor(batch.org)
    if batch.api_key_id is not None:
        key = batch.api_key
        return ApiKeyActor(key) if key is not None and key.is_active else None
    if batch.created_by_id is not None:
        membership = org_selectors.membership_of_user(batch.created_by_id, batch.org)
        return membership if membership is not None and membership.user.is_active else None
    return None


def _check_creator(actor: Actor, batch: Batch) -> None:
    """Only the batch's creator adds to it or finalizes it: its records are ingested
    with the creator's rights and audited as theirs."""
    if isinstance(actor, ApiKeyActor):
        own = batch.api_key_id == actor.api_key.pk
    elif isinstance(actor, SystemActor):
        own = batch.source == BatchSource.DISCOVERY and actor.name == DISCOVERY_ACTOR
    else:
        own = batch.api_key_id is None and batch.created_by_id == actor.user_id
    if not own:
        raise ForbiddenError("Only the batch's creator can add records to it or finalize it")


def _ingest_request(batch: Batch, record: BatchRecord) -> IngestRequest:
    fields = RecordFields.model_validate(record.payload or {})
    values = fields.model_dump()
    if fields.extract:
        _fill_from_header(batch.org, fields.text, values)
    defaults = batch.defaults or {}
    if not any(values.get(name) for name in _PRODUCT_FIELDS):
        for name in _PRODUCT_FIELDS:
            values[name] = defaults.get(name)
    for name in ("channel", "model", "prompt_style"):
        if not values.get(name):
            values[name] = defaults.get(name)
    if fields.subject is not None and not any(values.get(name) for name in _PRODUCT_FIELDS):
        # An email read from a `.eml` names its product, if at all, in its subject (an
        # outbound campaign mail's, which a reply echoes); never in its body (ADR-0034).
        named = product_named_in(batch.org, fields.subject)
        values["product_code"] = named[0] if named else None
    return IngestRequest(
        text=fields.text,
        filename=fields.filename,
        channel=values["channel"] or Channel.CALL,
        product_id=_uuid(values["product_id"]),
        product_code=values["product_code"],
        campaign_id=_uuid(values["campaign_id"]),
        event_time=fields.event_time,
        date_of_call=values["date_of_call"],
        mid=values["mid"],
        phone=values["phone"],
        email=values["email"],
        full_name=values["full_name"] or "",
        address=values["address"] or "",
        interaction_ref=fields.interaction_ref,
        idempotency_key=fields.idempotency_key,
        model=values["model"],
        prompt_style=values["prompt_style"],
        source=Source.BATCH,
        metadata=dict(fields.metadata),
        batch_id=batch.pk,
        batch_record_id=record.pk,
    )


# The header fields of a transcript, and the record field each one fills when empty.
_HEADER_FIELDS = {
    "customer_phone": "phone",
    "customer_email": "email",
    "customer_name": "full_name",
    "customer_address": "address",
    "date_of_call": "date_of_call",
    "product_id": "product_code",
}


def _fill_from_header(org: Organization, text: str, values: dict[str, Any]) -> None:
    """A `.txt` transcript's fields, read from its header as the score page's preview
    reads them, where the record has none of its own."""
    products = [(p.code, p.name) for p in catalog_selectors.products_of(org)]
    found = extract_fields(text, products)
    for header, name in _HEADER_FIELDS.items():
        status = found.get(header)
        if status is not None and status.found and status.value and not values.get(name):
            values[name] = status.value
    named = found.get("product_name")
    if not values.get("product_code") and named is not None and named.found:
        for code, product_name in products:
            if product_name == named.value:
                values["product_code"] = code
                break


def _uuid(value: object) -> uuid.UUID | None:
    if value in (None, ""):
        return None
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def _settle(
    record: BatchRecord,
    outcome: RecordOutcome,
    *,
    attempt: int,
    code: str = "",
    error: str = "",
    fields: Iterable[FieldError] = (),
    communication_id: uuid.UUID | None = None,
    conflict_id: uuid.UUID | None = None,
    keep_payload: bool = False,
) -> str | None:
    """Write a record's final outcome if it is still pending, then see whether its batch
    is done. Only the settled record's own fields change."""
    now = timezone.now()
    with transaction.atomic():
        updates: dict[str, Any] = {
            "outcome": outcome,
            "error_code": code[:40],
            "errors": [{"field": f.field, "message": f.message} for f in fields],
            "error": error[:500],
            "communication_id": communication_id,
            "conflict_id": conflict_id,
            "attempts": attempt,
            "finished_at": now,
            "updated_at": now,
        }
        if not keep_payload:
            updates["payload"] = None
        settled = BatchRecord.objects.filter(pk=record.pk, outcome=RecordOutcome.PENDING).update(
            **updates
        )
    finish_batch_if_done(record.batch_id)
    return outcome if settled else None


# ---- finishing -----------------------------------------------------------------------------


def finish_batch_if_done(batch_id: uuid.UUID) -> bool:
    """Complete a processing batch once no record is pending and no communication it
    created waits for scoring.

    Callers run this after the commit of the work they did, so the last of several
    concurrent finishers sees every other's commit. The unlocked probes answer most
    calls; a batch that looks done is checked again under its lock, which a retry
    takes too, before it is completed with its `batch.completed` event."""
    if selectors.has_pending_work(batch_id):
        return False
    with transaction.atomic():
        batch = (
            Batch.objects.select_for_update(no_key=True, of=("self",))
            .select_related("org")
            .filter(pk=batch_id, status=BatchStatus.PROCESSING)
            .first()
        )
        if batch is None or selectors.has_pending_work(batch_id):
            return False
        progress = selectors.progress_of([batch.pk])[batch.pk]
        batch.status = BatchStatus.COMPLETED
        batch.completed_at = selectors.last_activity(batch) or timezone.now()
        batch.save(update_fields=["status", "completed_at", "updated_at"])
        audit_record(
            org=batch.org,
            actor=AuditActor.system(SYSTEM_ACTOR),
            action=AuditAction.BATCH_COMPLETED,
            subject_type="batch",
            subject_id=batch.pk,
            subject_label=batch_label(batch),
            context={
                "records": progress.record_counts(),
                "scoring": progress.scoring_counts(),
            },
        )
    log.info("batch_completed", batch_id=str(batch_id))
    return True


def finish_after_scoring(communication_id: uuid.UUID) -> None:
    """The scoring of a communication ended (scored, skipped or failed): its batch, if it
    has one, may be done."""
    batch_id = selectors.batch_id_of(communication_id)
    if batch_id is not None:
        finish_batch_if_done(batch_id)


# ---- audit ------------------------------------------------------------------------------------


def batch_label(batch: Batch) -> str:
    """A handle that never repeats a name a person typed or a file carried."""
    return f"{batch.format} batch"


def audit_batch(
    actor: Actor, batch: Batch, action: AuditAction, context: dict[str, object]
) -> None:
    audit_record(
        org=batch.org,
        actor=audit_actor(actor),
        action=action,
        subject_type="batch",
        subject_id=batch.pk,
        subject_label=batch_label(batch),
        context=context,
    )

"""The batch sweep (ADR-0025): the minute backstop of every processing batch, and the
expiry of batches left open.

It crosses organizations, so it selects in system scope and works per organization
(ADR-0039): the two selections are the only system reads, and each batch is repaired,
completed or expired in its own organization's scope. It starts with no scope whatever its
caller held, so a unit that forgot its organization's would see nothing. One batch's failure
is logged by its type and never stops the others; the run then fails with the first one, so
the job is seen to have failed and the next tick tries again (every step is idempotent)."""

from __future__ import annotations

import contextlib
import uuid
from dataclasses import dataclass
from datetime import datetime

import structlog
from django.db import transaction
from django.utils import timezone
from procrastinate.jobs import Job

from intentguard.audit.services import record as audit_record
from intentguard.communications import selectors
from intentguard.communications.models import Batch, BatchRecord, BatchStatus, RecordOutcome
from intentguard.communications.services.batches import (
    OPEN_BATCH_LIMIT,
    SYSTEM_ACTOR,
    batch_label,
    finish_batch_if_done,
    record_job,
    record_key,
)
from intentguard.communications.services.ingestion import scoring_job, scoring_key
from intentguard.core import queue
from intentguard.core.db import database_error_fields, is_database_error
from intentguard.core.tenancy import org_scope, starts_unscoped, system_scope
from intentguard.domain.audit import AuditAction, AuditActor

log = structlog.get_logger(__name__)

SELECTS = "sweep_batches selects the batches to complete or expire, across organizations"


@dataclass(frozen=True, slots=True)
class SweepReport:
    completed: int = 0
    expired: int = 0
    requeued_records: int = 0
    requeued_scoring: int = 0


@starts_unscoped
def sweep_batches(now: datetime | None = None) -> SweepReport:
    """The backstop of every processing batch: work no job waits for or runs is queued
    again (a final failure that could not be written, a job removed by hand), and a batch
    whose finisher never ran (a worker died after its commit) is completed. Batches left
    open past the limit expire. A job stuck `doing` on a dead worker keeps its lock and
    is the stalled-job recovery's (3.2). A batch that fails is passed, and the first
    failure is raised once every other batch was handled."""
    now = now or timezone.now()
    completed = requeued_records = requeued_scoring = expired = 0
    failures: list[Exception] = []
    with system_scope(SELECTS):
        processing = selectors.processing_batches()
        stale = selectors.stale_open_batches(before=now - OPEN_BATCH_LIMIT)
    for pk, org_id in processing:
        try:
            with org_scope(org_id):
                records, scoring = _requeue_orphans(pk)
                requeued_records += records
                requeued_scoring += scoring
                completed += finish_batch_if_done(pk)
        except Exception as exc:
            failures.append(_not_swept(pk, exc))
    for pk, org_id in stale:
        try:
            with org_scope(org_id):
                expired += _expire(pk)
        except Exception as exc:
            failures.append(_not_swept(pk, exc))
    report = SweepReport(
        completed=completed,
        expired=expired,
        requeued_records=requeued_records,
        requeued_scoring=requeued_scoring,
    )
    if failures:
        log.error(
            "batches_sweep_incomplete",
            failed=len(failures),
            completed=report.completed,
            expired=report.expired,
        )
        raise failures[0]
    return report


def _not_swept(batch_id: uuid.UUID, exc: Exception) -> Exception:
    """One batch's failure, logged by its id and the error's type (a database error as
    what the database said, never its message, which repeats values): the others go on."""
    fields: dict[str, object] = (
        dict(database_error_fields(exc))
        if is_database_error(exc)
        else {"error_type": type(exc).__name__}
    )
    log.warning("batch_not_swept", batch_id=str(batch_id), **fields)
    return exc


def _requeue_orphans(batch_id: uuid.UUID) -> tuple[int, int]:
    records = selectors.orphaned_records(batch_id, key_prefix=record_key(""))
    scoring = selectors.orphaned_scoring(batch_id, key_prefix=scoring_key(""))
    for record_id in records:
        defer_once(record_job(record_id))
    remote = selectors.remote_scored_ids(scoring)  # an LLM version's: the `llm` queue's
    for communication_id in scoring:
        defer_once(scoring_job(communication_id, batched=True, remote=communication_id in remote))
    if records or scoring:
        log.warning(
            "batch_work_requeued",
            batch_id=str(batch_id),
            records=len(records),
            communications=len(scoring),
        )
    return len(records), len(scoring)


def defer_once(queued: Job) -> None:
    """Queue a job unless one already waits under its key (a concurrent repair)."""
    with contextlib.suppress(queue.AlreadyQueued):
        queue.defer(queued)


def _expire(batch_id: uuid.UUID) -> bool:
    with transaction.atomic():
        batch = (
            Batch.objects.select_for_update(no_key=True, of=("self",))
            .select_related("org")
            .filter(pk=batch_id, status=BatchStatus.OPEN)
            .first()
        )
        if batch is None:
            return False
        now = timezone.now()
        cancelled = BatchRecord.objects.filter(batch=batch, outcome=RecordOutcome.PENDING).update(
            outcome=RecordOutcome.CANCELLED,
            payload=None,
            error_code="expired",
            error="The batch was never finalized",
            finished_at=now,
            updated_at=now,
        )
        batch.status = BatchStatus.EXPIRED
        batch.save(update_fields=["status", "updated_at"])
        audit_record(
            org=batch.org,
            actor=AuditActor.system(SYSTEM_ACTOR),
            action=AuditAction.BATCH_EXPIRED,
            subject_type="batch",
            subject_id=batch.pk,
            subject_label=batch_label(batch),
            context={"records": batch.record_count, "cancelled": cancelled},
        )
    return True

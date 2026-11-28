"""Retrying what failed (ADR-0026): a batch's failed and conflicting records and its
failed communications, or failed scoring outside batches.

A record that ended `failed` or `identity_conflict` kept its text for this (ADR-0025):
it goes back to `pending` with a new job. A communication whose scoring failed goes
back to `pending` with a new scoring job. Records that no longer hold their text (past
the retention window, or in a cancelled batch) cannot be retried and are left as they
are. Jobs are queued in the transaction that re-opens what they run, a statement per
chunk; a job already waiting under its key is kept.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from intentguard.audit.services import record as audit_record
from intentguard.communications import selectors
from intentguard.communications.models import (
    RETRYABLE_OUTCOMES,
    BatchRecord,
    BatchStatus,
    Communication,
    CommunicationStatus,
    RecordOutcome,
)
from intentguard.communications.services.batches import (
    audit_batch,
    finish_batch_if_done,
    locked_batch,
    record_job,
)
from intentguard.communications.services.ingestion import scoring_job
from intentguard.core import queue
from intentguard.core.errors import ConflictError
from intentguard.core.tenancy import org_scope, starts_unscoped, system_scope
from intentguard.domain.audit import AuditAction, AuditActor
from intentguard.domain.auth import Permission
from intentguard.orgs.context import Actor
from intentguard.orgs.models import Organization
from intentguard.orgs.services import require

OPERATOR = "retry_failed_scoring"
SELECTS_FAILED = (
    "retry_failed_scoring selects the communications whose scoring failed, across organizations"
)
OPERATOR_CHUNK = 500  # communications re-opened, queued and audited per transaction


class BatchNotRetryableError(ConflictError):
    code = "batch_not_retryable"
    title = "Batch not retryable"


@dataclass(frozen=True, slots=True)
class RetryReport:
    records: int = 0
    scoring: int = 0


def retry_batch(*, actor: Actor, batch_id: uuid.UUID) -> RetryReport:
    """Queue again a processing or completed batch's failed and conflicting records that
    still hold their text (resolve conflicts in the review queue first), and score its
    failed communications again. The batch processes until they settle."""
    require(actor, Permission.COMMUNICATIONS_INGEST)
    with transaction.atomic():
        batch = locked_batch(actor.org, batch_id)
        if batch.status not in (BatchStatus.PROCESSING, BatchStatus.COMPLETED):
            raise BatchNotRetryableError(
                f"The batch is {batch.status}; only a processing or completed batch is retried"
            )
        now = timezone.now()
        # Locked as they are read: a purge emptying one meanwhile is waited for and the
        # row read again, so a record never goes back to pending without its text.
        records = list(
            BatchRecord.objects.filter(
                batch=batch, outcome__in=RETRYABLE_OUTCOMES, payload__isnull=False
            )
            .select_for_update(of=("self",))
            .values_list("pk", flat=True)
        )
        BatchRecord.objects.filter(pk__in=records).update(
            outcome=RecordOutcome.PENDING,
            conflict=None,
            error_code="",
            errors=[],
            error="",
            finished_at=None,
            updated_at=now,
        )
        failed = _reopen_scoring(Communication.objects.filter(batch=batch), now)
        # A job still waiting under its key (a sweep's, say) already does the work.
        queue.defer_missing([record_job(record_id) for record_id in records])
        remote = selectors.remote_scored_ids(failed)
        queue.defer_missing([scoring_job(pk, batched=True, remote=pk in remote) for pk in failed])
        if records or failed:
            batch.status = BatchStatus.PROCESSING
            batch.completed_at = None
            batch.save(update_fields=["status", "completed_at", "updated_at"])
        audit_batch(
            actor,
            batch,
            AuditAction.BATCH_RETRIED,
            {"records": len(records), "scoring": len(failed)},
        )
    finish_batch_if_done(batch.pk)
    return RetryReport(records=len(records), scoring=len(failed))


@starts_unscoped
def retry_failed_scoring(
    *, org: Organization | None = None, since: datetime | None = None, dry_run: bool = False
) -> dict[uuid.UUID, int]:
    """For operators: score again every communication outside batches whose scoring
    failed (in `org`, or every organization; failed at or after `since`), after the
    cause is fixed. A batch's are retried with the batch (`retry_batch`), which keeps
    its counts right. Chunks of `OPERATOR_CHUNK` commit one by one, each with its
    `scoring.retried` event. Dry: count, write nothing. It selects in system scope, of its
    own, and works per organization (ADR-0039)."""
    counts: dict[uuid.UUID, int] = {}
    with system_scope(SELECTS_FAILED):
        failed = selectors.failed_scoring(org=org, since=since)
    for org_id, communication_ids in failed.items():
        counts[org_id] = len(communication_ids)
        if dry_run:
            continue
        with org_scope(org_id):
            counts[org_id] = sum(
                _retry_scoring_chunk(org_id, communication_ids[start : start + OPERATOR_CHUNK])
                for start in range(0, len(communication_ids), OPERATOR_CHUNK)
            )
    return counts


def _retry_scoring_chunk(org_id: uuid.UUID, communication_ids: list[uuid.UUID]) -> int:
    with transaction.atomic():
        reopened = _reopen_scoring(
            Communication.objects.filter(pk__in=communication_ids), timezone.now()
        )
        remote = selectors.remote_scored_ids(reopened)
        queue.defer_missing(
            [scoring_job(pk, batched=False, remote=pk in remote) for pk in reopened]
        )
        if reopened:
            audit_record(
                org=Organization.objects.get(pk=org_id),
                actor=AuditActor.system(OPERATOR),
                action=AuditAction.SCORING_RETRIED,
                subject_type="organization",
                subject_id=org_id,
                subject_label="",
                context={"communications": len(reopened)},
            )
    return len(reopened)


def _reopen_scoring(communications: QuerySet[Communication], now: datetime) -> list[uuid.UUID]:
    """The failed communications among `communications` that still hold their text,
    back to `pending` (a purged one could not be scored again), locked as they are read
    so a purge in between is waited for, in the order of their ids: two retries over
    overlapping communications, or a retry and any other writer that locks several in
    that order, take turns instead of waiting for each other in a circle."""
    failed = list(
        communications.filter(status=CommunicationStatus.FAILED, text__isnull=False)
        .order_by("pk")
        .select_for_update(of=("self",))
        .values_list("pk", flat=True)
    )
    Communication.objects.filter(pk__in=failed).update(
        status=CommunicationStatus.PENDING, error="", updated_at=now
    )
    return failed

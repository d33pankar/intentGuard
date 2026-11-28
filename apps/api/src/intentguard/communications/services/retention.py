"""Retention (ADR-0024): the purge of expired text, evidence text and raw objects.

A transactional outbox. Each batch of expired communications is emptied in one
transaction (text and evidence text gone, the raw object's key parked in
`raw_object_pending_delete`, the filename cleared, `text_purged_at` set) together
with one `retention.purged` event; after the commit the parked objects are deleted
and each key cleared on success, and a key whose delete failed stays parked for the
next run (whether or not the organization still has a window). Resolved identity
conflicts older than the window lose their submitted values the same way. Every step
is idempotent and cumulative; the window is counted from receipt (`created_at`).
Callers hold no transaction of their own: the deletes must follow the commit.

Inbox files past the window are deleted too, and the manifest's names emptied
(ADR-0027). No row refers to an inbox file, so they need no outbox: a run that stops
halfway leaves the rest to the next, which lists the inbox again.

Slices above this one learn of a purge through `text_purged`, sent inside each batch's
transaction with the organization and the purged communications' ids (annotation items
whose text is gone become unavailable, ADR-0029). It is sent robustly, and a receiver
connected by `connect_purge_receiver` runs in a savepoint of its own: when it fails, a
database error included, its writes alone are rolled back, the failure is logged by its
exception's type alone, and the purge goes on, so retention never depends on another
slice.

The purge crosses organizations, so it selects in system scope and works per organization
(ADR-0039): which organizations have something parked or a window is the only system read,
and every batch, object and event after it is handled in its organization's scope. It starts
with no scope whatever its caller held. One organization's failure is logged by its type and
never stops the others (the organizations come in the same order every night, so the first
would block the rest for good); the run then fails with the first failure.
"""

from __future__ import annotations

import functools
import uuid
import weakref
from collections.abc import Callable, Iterator
from dataclasses import dataclass, fields
from datetime import datetime, timedelta
from itertools import batched

import structlog
from django.db import InterfaceError, OperationalError, transaction
from django.db.models import F, Q
from django.dispatch import Signal
from django.utils import timezone

from intentguard.audit.services import record
from intentguard.communications import selectors as communication_selectors
from intentguard.communications.models import (
    BatchRecord,
    Communication,
    IngestedFile,
    RecordOutcome,
)
from intentguard.communications.services.discovery import LISTING_CHUNK, file_version
from intentguard.core.db import database_error_fields, is_database_error
from intentguard.core.objects import (
    ObjectChangedError,
    ObjectInfo,
    delete_listed,
    delete_object,
    iter_objects,
)
from intentguard.core.tenancy import org_scope, starts_unscoped, system_scope
from intentguard.customers import selectors as customer_selectors
from intentguard.customers import services as customer_services
from intentguard.domain.audit import AuditAction, AuditActor
from intentguard.orgs import selectors as org_selectors
from intentguard.orgs.models import Organization

log = structlog.get_logger(__name__)

PURGE_BATCH = 500
RETENTION_ACTOR = "retention"
MAX_DELETE_FAILURES = 5  # consecutive; a store that is down waits for the next run
SELECTS = (
    "the retention purge selects the organizations with something past its window or a "
    "parked object"
)

# Sent inside each batch's purge transaction, with `org` and `communication_ids` (a
# list): the text of those communications is gone. Connect receivers with
# `connect_purge_receiver`, which gives each a savepoint of its own.
text_purged = Signal()
# The receivers `connect_purge_receiver` connected, each in a savepoint of its own.
_IN_OWN_SAVEPOINT: weakref.WeakSet[Callable[..., object]] = weakref.WeakSet()


def connect_purge_receiver(receiver: Callable[..., object], *, dispatch_uid: str) -> None:
    """Connect `receiver` to `text_purged`, run in a savepoint of its own: when it fails,
    its writes are rolled back and every other receiver's are kept. A receiver connected
    any other way that fails makes the purge roll back every receiver's writes."""

    @functools.wraps(receiver)
    def in_savepoint(sender: object, **kwargs: object) -> object:
        with transaction.atomic():
            return receiver(sender, **kwargs)

    _IN_OWN_SAVEPOINT.add(in_savepoint)
    text_purged.connect(in_savepoint, weak=False, dispatch_uid=dispatch_uid)


@dataclass(frozen=True, slots=True)
class PurgeReport:
    """What one run did (or, dry, would do): rows emptied, conflicts redacted, raw
    objects deleted now and still pending."""

    communications: int = 0
    conflicts: int = 0
    objects_deleted: int = 0
    objects_pending: int = 0
    batch_records: int = 0  # staged batch records emptied (ADR-0025)
    inbox_files: int = 0  # inbox files deleted (ADR-0027)
    file_names: int = 0  # manifest names emptied (ADR-0027)

    def __add__(self, other: PurgeReport) -> PurgeReport:
        return PurgeReport(*(getattr(self, f.name) + getattr(other, f.name) for f in fields(self)))


@starts_unscoped
def purge_expired(
    now: datetime | None = None, *, only: Organization | None = None, dry_run: bool = False
) -> PurgeReport:
    """Purge every organization with a retention window (or `only` that one), after
    retrying the raw objects earlier runs parked and could not delete, for any
    organization that has some. Dry: count what a run would do and write nothing. An
    organization that fails is passed, and the first failure is raised once every other
    organization was handled."""
    now = now or timezone.now()
    report = PurgeReport()
    failures: list[Exception] = []
    with system_scope(SELECTS):
        parked_orgs = list(
            org_selectors.organizations_among(
                communication_selectors.organizations_with_parked_objects(), only=only
            )
        )
        retaining = list(org_selectors.organizations_with_retention(only=only))
    for org in parked_orgs:
        try:
            with org_scope(org.pk):
                report += _retry_parked(org, dry_run=dry_run)
        except Exception as exc:
            failures.append(_not_purged(org, exc))
    for org in retaining:
        try:
            with org_scope(org.pk):
                report += _purge_organization(org, now, dry_run=dry_run)
        except Exception as exc:
            failures.append(_not_purged(org, exc))
    if failures:
        log.error(
            "retention_purge_incomplete",
            failed=len(failures),
            communications=report.communications,
            objects_deleted=report.objects_deleted,
        )
        raise failures[0]
    return report


def _not_purged(org: Organization, exc: Exception) -> Exception:
    """One organization's failure, logged by its id and the error's type (a database error
    as what the database said, never its message): the other organizations go on."""
    fields: dict[str, object] = (
        dict(database_error_fields(exc))
        if is_database_error(exc)
        else {"error_type": type(exc).__name__}
    )
    log.warning("retention_purge_failed", org_id=str(org.pk), **fields)
    return exc


def _retry_parked(org: Organization, *, dry_run: bool) -> PurgeReport:
    """The raw objects an earlier run parked for `org` and could not delete, tried again."""
    pending = list(
        communication_selectors.parked_communications(org).values_list(
            "pk", "raw_object_pending_delete"
        )
    )
    if dry_run:
        return PurgeReport(objects_pending=len(pending))
    deleted, left = _delete_parked(pending)
    return PurgeReport(objects_deleted=deleted, objects_pending=left)


def _purge_organization(org: Organization, now: datetime, *, dry_run: bool) -> PurgeReport:
    """Everything of `org` past its window, in its scope: batches of 500 communications,
    then its resolved conflicts, staged records and inbox."""
    cutoff = now - timedelta(days=org.retention_days or 0)
    if dry_run:
        return PurgeReport(
            communications=communication_selectors.expired_communications(
                org, before=cutoff
            ).count(),
            conflicts=customer_selectors.redactable_conflicts(org, before=cutoff).count(),
            batch_records=communication_selectors.expired_staged_records(
                org, before=cutoff
            ).count(),
            inbox_files=_count_expired_inbox_files(org, cutoff),
            file_names=communication_selectors.named_files(org, before=cutoff).count(),
        )
    report = PurgeReport()
    while (chunk := _purge_chunk(org, cutoff, now)) is not None:
        report += chunk
    report += PurgeReport(conflicts=_redact_conflicts(org, cutoff, now))
    report += PurgeReport(batch_records=_purge_staged(org, cutoff, now))
    report += _purge_inbox(org, cutoff, now)
    return report


def _purge_chunk(org: Organization, cutoff: datetime, now: datetime) -> PurgeReport | None:
    """One batch: the rows emptied and their keys parked, with the event, in one
    transaction; the objects deleted after it. None when nothing is left."""
    with transaction.atomic():
        ids = list(
            communication_selectors.expired_communications(org, before=cutoff)
            .select_for_update(skip_locked=True)
            .order_by("created_at", "id")
            .values_list("pk", flat=True)[:PURGE_BATCH]
        )
        if not ids:
            return None
        parked = list(
            Communication.objects.filter(pk__in=ids)
            .exclude(raw_object_key="")
            .values_list("pk", "raw_object_key")
        )
        Communication.objects.filter(pk__in=ids).update(
            text=None,
            evidence_text={},
            raw_object_pending_delete=F("raw_object_key"),
            raw_object_key="",
            raw_filename="",
            text_purged_at=now,
            updated_at=now,
        )
        _announce(org, ids)
        _record_purge(org, "communications", len(ids), cutoff)
    deleted, pending = _delete_parked(parked)
    return PurgeReport(communications=len(ids), objects_deleted=deleted, objects_pending=pending)


class _ReceiverFailedError(Exception):
    """A receiver without a savepoint of its own failed: every receiver's writes go."""


def _announce(org: Organization, ids: list[uuid.UUID]) -> None:
    """`text_purged` to every receiver, inside a savepoint the purge holds. A receiver
    connected by `connect_purge_receiver` runs in a savepoint of its own, so its failure
    rolls back its own writes and the others' are kept. A receiver connected otherwise
    may fail half-way or leave the transaction broken (a database error), so its
    failure rolls back the purge's savepoint, with every receiver's writes. Either way
    the batch goes on, and each failure is logged by the receiver's name and the
    exception's type, never its message, which may hold a row's values."""
    failures: list[tuple[str, str]] = []
    try:
        with transaction.atomic():
            unguarded = False
            for receiver, outcome in text_purged.send_robust(
                sender=Communication, org=org, communication_ids=ids
            ):
                if isinstance(outcome, Exception):
                    name = getattr(receiver, "__qualname__", type(receiver).__name__)
                    failures.append((str(name), type(outcome).__name__))
                    unguarded = unguarded or receiver not in _IN_OWN_SAVEPOINT
            if unguarded:
                raise _ReceiverFailedError
    except _ReceiverFailedError:
        pass
    for name, error_type in failures:
        log.error(
            "text_purged_receiver_failed",
            receiver=name,
            error_type=error_type,
            org_id=str(org.pk),
            communications=len(ids),
        )


def _delete_parked(parked: list[tuple[uuid.UUID, str]]) -> tuple[int, int]:
    """Delete each parked object; the keys of the deleted ones are cleared in one
    UPDATE. A failure leaves its key for the next run and is logged by communication
    id (the error's text may name the object); after `MAX_DELETE_FAILURES` failures in
    a row the rest wait too."""
    cleared: list[tuple[uuid.UUID, str]] = []
    failures = 0
    for communication_id, key in parked:
        try:
            delete_object(key)
        except Exception as exc:
            failures += 1
            log.warning(
                "raw_object_delete_failed",
                communication_id=str(communication_id),
                error_type=type(exc).__name__,
            )
            if failures >= MAX_DELETE_FAILURES:
                break
            continue
        failures = 0
        cleared.append((communication_id, key))
    if cleared:
        still_parked = Q()
        for communication_id, key in cleared:
            still_parked |= Q(pk=communication_id, raw_object_pending_delete=key)
        Communication.objects.filter(still_parked).update(
            raw_object_pending_delete="", updated_at=timezone.now()
        )
    return len(cleared), len(parked) - len(cleared)


def _purge_staged(org: Organization, cutoff: datetime, now: datetime) -> int:
    """Staged batch records past the window lose their text and member names, in chunks
    with one event each (ADR-0025); a record still pending can then never be ingested,
    so it is cancelled. The batches' file names go the same way."""
    total = 0
    while True:
        with transaction.atomic():
            ids = list(
                communication_selectors.expired_staged_records(org, before=cutoff)
                .select_for_update(skip_locked=True, of=("self",))
                .order_by("created_at", "id")
                .values_list("pk", flat=True)[:PURGE_BATCH]
            )
            if not ids:
                break
            BatchRecord.objects.filter(pk__in=ids, outcome=RecordOutcome.PENDING).update(
                outcome=RecordOutcome.CANCELLED,
                error_code="purged",
                error="Removed by retention before it was ingested",
                finished_at=now,
                payload=None,
                updated_at=now,
            )
            BatchRecord.objects.filter(pk__in=ids).update(payload=None, member="", updated_at=now)
            _record_purge(org, "batch_records", len(ids), cutoff)
        total += len(ids)
    with transaction.atomic():
        named = communication_selectors.named_batches(org, before=cutoff).update(
            source_name="", updated_at=now
        )
        if named:
            _record_purge(org, "batches", named, cutoff)
    return total


def _purge_inbox(org: Organization, cutoff: datetime, now: datetime) -> PurgeReport:
    """The organization's inbox files past the window, deleted with one event, and the
    manifest's names past it emptied in chunks with one event each (ADR-0027). An inbox
    that cannot be listed is logged by the error's type (its message may name a file)
    and left for the next run; the other organizations go on."""
    try:
        deleted = _delete_inbox_files(org, cutoff)
    except OperationalError, InterfaceError:
        raise
    except Exception as exc:
        log.warning("inbox_purge_failed", org_id=str(org.pk), error_type=type(exc).__name__)
        deleted = 0
    return PurgeReport(inbox_files=deleted, file_names=_empty_file_names(org, cutoff, now))


def _delete_inbox_files(org: Organization, cutoff: datetime) -> int:
    """Each expired file deleted by its key as listed, and only that version: a newer
    one stays and ages from its own arrival."""
    deleted = failures = 0
    for info in _expired_inbox_files(org, cutoff):
        try:
            delete_listed(info)
        except ObjectChangedError:
            continue
        except Exception as exc:
            failures += 1
            log.warning(
                "inbox_file_delete_failed",
                org_id=str(org.pk),
                key_sha256=file_version(info)[0],
                error_type=type(exc).__name__,
            )
            if failures >= MAX_DELETE_FAILURES:
                break
            continue
        failures = 0
        deleted += 1
    if deleted:
        with transaction.atomic():
            _record_purge(org, "inbox_files", deleted, cutoff)
    return deleted


def _empty_file_names(org: Organization, cutoff: datetime, now: datetime) -> int:
    names = 0
    while True:
        with transaction.atomic():
            ids = list(
                communication_selectors.named_files(org, before=cutoff)
                .select_for_update(skip_locked=True)
                .order_by("created_at", "id")
                .values_list("pk", flat=True)[:PURGE_BATCH]
            )
            if not ids:
                return names
            IngestedFile.objects.filter(pk__in=ids).update(name="", updated_at=now)
            _record_purge(org, "ingested_files", len(ids), cutoff)
        names += len(ids)


def _expired_inbox_files(org: Organization, cutoff: datetime) -> Iterator[ObjectInfo]:
    """The inbox files past the window, streamed. A file's age counts from when
    discovery first saw this version of it. One discovery never read counts from when it
    arrived (on a folder, the later of its modification and status-change times: a copy
    may keep an old modification time), and only while the inbox is off: while it is on,
    discovery reads the file first."""
    for listed in batched(iter_objects(org.inbox_prefix), LISTING_CHUNK, strict=False):
        old = [info for info in listed if info.modified < cutoff]
        if not old:
            continue
        seen = communication_selectors.first_seen(org, [file_version(info) for info in old])
        for info in old:
            first = seen.get(file_version(info))
            if (first is None and not org.inbox_enabled) or (first is not None and first < cutoff):
                yield info


def _count_expired_inbox_files(org: Organization, cutoff: datetime) -> int:
    try:
        return sum(1 for _ in _expired_inbox_files(org, cutoff))
    except OperationalError, InterfaceError:
        raise
    except Exception as exc:
        log.warning("inbox_purge_failed", org_id=str(org.pk), error_type=type(exc).__name__)
        return 0


def _redact_conflicts(org: Organization, cutoff: datetime, now: datetime) -> int:
    total = 0
    while True:
        with transaction.atomic():
            count = customer_services.redact_resolved_conflicts(
                org, before=cutoff, now=now, batch=PURGE_BATCH
            )
            if count:
                _record_purge(org, "identity_conflicts", count, cutoff)
        if not count:
            return total
        total += count


def _record_purge(org: Organization, kind: str, count: int, cutoff: datetime) -> None:
    record(
        org=org,
        actor=AuditActor.system(RETENTION_ACTOR),
        action=AuditAction.RETENTION_PURGED,
        subject_type="organization",
        subject_id=org.pk,
        subject_label=org.slug,
        context={
            "kind": kind,
            "count": count,
            "cutoff": cutoff.isoformat(),
            "retention_days": org.retention_days,
        },
    )

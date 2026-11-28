"""Inbox discovery (ADR-0027): files dropped under an organization's inbox prefix become
batches, once per version of a file.

A scan streams the inbox's listing and compares it with the manifest, a chunk at a
time, by key hash and etag. Files changed in the last minute (they may still be
arriving), dot files and `__MACOSX/` wait or are left alone. Each new `.jsonl`, `.csv`
or `.zip` becomes a batch of its own, and the scan's loose `.txt` transcripts and `.eml`
emails (ADR-0034) share batches of up to `MAX_RECORDS` files. Other types and files
over the size limit are recorded `skipped`, once per version. A scan records at most
`MAX_FILES_PER_SCAN` files and queues the next one at once.

Each file is read by its key exactly as listed, and only while it is the version
listed (`core.objects.read_listed`). Its manifest row commits in its batch's
transaction, as the system actor `discovery`, so a scan that loses a race to another
commits nothing for it. A file that could not be fetched gets no row, and the next scan
tries it again. A file whose batch cannot be stored becomes a `failed` batch with a
safe reason, so one bad file never stops the inbox.

Discovery never moves or deletes a file: retention does. File names stay out of logs,
errors and audit payloads, since a recording's name often carries the caller's number.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, fields, replace
from datetime import datetime, timedelta
from itertools import batched
from posixpath import basename

import structlog
from django.db import IntegrityError, InterfaceError, OperationalError, transaction
from django.utils import timezone
from procrastinate.jobs import Job

from intentguard.audit.services import record as audit_record
from intentguard.communications import selectors
from intentguard.communications.models import (
    Batch,
    BatchSource,
    BatchStatus,
    IngestedFile,
    IngestedFileStatus,
)
from intentguard.communications.services.actors import discovery_actor
from intentguard.communications.services.batches import (
    BATCH_QUEUE,
    audit_batch,
    creator_fields,
    finalize_locked,
    finish_batch_if_done,
    shown_name,
    stage_records,
)
from intentguard.core import queue
from intentguard.core.db import database_error_summary, is_database_error, violated_constraint
from intentguard.core.errors import ConflictError
from intentguard.core.objects import ObjectChangedError, ObjectInfo, iter_objects, read_listed
from intentguard.core.tenancy import starts_unscoped, system_scope
from intentguard.domain.audit import AuditAction
from intentguard.domain.auth import Permission
from intentguard.domain.batch_files import (
    MAX_FILE_BYTES,
    MAX_RECORDS,
    MAX_UNCOMPRESSED_BYTES,
    BatchFileError,
    ParsedRecord,
    discovered_format,
    loose_read_limit,
    parse_batch_file,
    read_loose_file,
)
from intentguard.orgs import selectors as org_selectors
from intentguard.orgs import services as org_services
from intentguard.orgs.context import RequestActor, audit_actor
from intentguard.orgs.models import Organization
from intentguard.orgs.services import require

log = structlog.get_logger(__name__)

DISCOVERY_TASK = "discover_inbox_org"
DISCOVERY_PRIORITY = 20  # with the maintenance jobs: after scoring, before batch ingest
SETTLE_SECONDS = 60  # a file changed this recently may still be arriving
MAX_FILES_PER_SCAN = 10_000  # recorded by one scan; the next is queued at once
LISTING_CHUNK = 1_000  # listed files compared with the manifest per query
MANIFEST_TAKEN = "uniq_ingestedfile_version"
MIB = 1024 * 1024
UNSUPPORTED = "Not a type the inbox reads (.jsonl, .csv, .zip, .txt or .eml)"
LOOSE_KINDS = ("txt", "eml")  # files that are one record each, batched together
TOO_LARGE = f"Larger than {MAX_FILE_BYTES // MIB} MiB"
# Dot files (partial copies such as rsync's, .DS_Store) and macOS resource forks.
_IGNORED = re.compile(r"(^|/)(\.|__MACOSX/)")
type Claim = Callable[[Batch], None]


class InboxDisabledError(ConflictError):
    code = "inbox_disabled"
    title = "Inbox disabled"


class _Seen:
    """Another scan recorded these versions first."""


MANIFEST_SEEN = _Seen()


@dataclass(frozen=True, slots=True)
class DiscoveryReport:
    """What one scan did with the files it listed."""

    batches: int = 0  # created, failed ones included
    ingested: int = 0  # files staged in a batch
    failed: int = 0  # files that could not be read or stored: each a failed batch
    skipped: int = 0  # unsupported or too large: recorded, no batch
    seen: int = 0  # this version is already in the manifest
    waiting: int = 0  # changed too recently, or not fetched: the next scan's
    more: bool = False  # the scan stopped at its limit; the next one was queued

    def __add__(self, other: DiscoveryReport) -> DiscoveryReport:
        return DiscoveryReport(
            batches=self.batches + other.batches,
            ingested=self.ingested + other.ingested,
            failed=self.failed + other.failed,
            skipped=self.skipped + other.skipped,
            seen=self.seen + other.seen,
            waiting=self.waiting + other.waiting,
            more=self.more or other.more,
        )

    @property
    def recorded(self) -> int:
        """Files the scan wrote a manifest row for."""
        return self.ingested + self.failed + self.skipped


# ---- queueing --------------------------------------------------------------------------


def discovery_job(org_id: uuid.UUID) -> Job:
    """One organization's scan. Its key makes scans of one inbox run one at a time, and
    one wait."""
    return queue.job(
        task=DISCOVERY_TASK,
        queue=BATCH_QUEUE,
        priority=DISCOVERY_PRIORITY,
        key=inbox_key(org_id),
        org_id=str(org_id),
    )


def inbox_key(org_id: uuid.UUID | str) -> str:
    return f"inbox:{org_id}"


@starts_unscoped
def queue_discovery() -> int:
    """The periodic run: a scan for every organization whose inbox is on, unless one
    already waits. Returns how many were queued. The organizations are selected in system
    scope (ADR-0039); queueing a scan touches no tenant table, and each scan runs as its
    organization's own job."""
    with system_scope("discover_inbox selects the organizations whose inbox is on"):
        org_ids = [org.pk for org in org_selectors.inbox_organizations()]
    queued = 0
    for org_id in org_ids:
        with transaction.atomic():
            queued += _defer_scan(org_id)
    return queued


def request_scan(*, actor: RequestActor) -> bool:
    """`inbox_scan`: the organization's inbox read now, at an owner's or an admin's
    request, audited. False when a scan already waits: it will see the same files."""
    require(actor, Permission.ORG_UPDATE)
    org = org_selectors.organization(actor.org.pk)  # read again: the switch may have changed
    if org is None or not org.inbox_enabled:
        raise InboxDisabledError("Turn the inbox on before scanning it")
    with transaction.atomic():
        queued = _defer_scan(org.pk)
        audit_record(
            org=org,
            actor=audit_actor(actor),
            action=AuditAction.INBOX_SCAN_REQUESTED,
            subject_type="organization",
            subject_id=org.pk,
            subject_label=org.slug,
            context={"queued": queued},
        )
    return queued


def _defer_scan(org_id: uuid.UUID) -> bool:
    try:
        queue.defer(discovery_job(org_id))
    except queue.AlreadyQueued:
        return False
    return True


# ---- one scan --------------------------------------------------------------------------


def discover(org_id: uuid.UUID, *, now: datetime | None = None) -> DiscoveryReport:
    """Read one organization's inbox once, if it is on: every settled file not yet in
    the manifest in this version becomes a batch, or a manifest row saying why not."""
    org = org_selectors.organization(org_id)
    if org is None or not org.inbox_enabled:
        return DiscoveryReport()
    now = now or timezone.now()
    scan = _Scan(org, settled_before=now - timedelta(seconds=SETTLE_SECONDS))
    for listed in batched(iter_objects(org.inbox_prefix), LISTING_CHUNK, strict=False):
        if not scan.take(listed):
            break
    report = scan.finish()
    org_services.record_inbox_scan(org.pk, now)
    if report.more and report.recorded:  # progress was made: carry on at once
        with transaction.atomic():
            _defer_scan(org.pk)
    log.info("inbox_scanned", org_id=str(org.pk), **_counts(report))
    return report


class _Scan:
    """One scan's state: the files to skip and the loose text files are gathered and
    recorded at the end, the batch files as they come."""

    def __init__(self, org: Organization, *, settled_before: datetime) -> None:
        self.org = org
        self.settled_before = settled_before
        self.report = DiscoveryReport()
        self.taken = 0  # files given a batch, a text batch or a skip so far
        self.texts: list[ObjectInfo] = []
        self.skips: list[tuple[ObjectInfo, str]] = []

    def take(self, listed: Sequence[ObjectInfo]) -> bool:
        """Sort a chunk of the listing; False once the scan has taken its limit."""
        candidates = [info for info in listed if not _ignored(self.org, info)]
        settled = [info for info in candidates if info.modified <= self.settled_before]
        self.report += DiscoveryReport(waiting=len(candidates) - len(settled))
        seen = selectors.seen_file_versions(self.org, [file_version(i) for i in settled])
        for info in settled:
            if file_version(info) in seen:
                self.report += DiscoveryReport(seen=1)
                continue
            if self.taken >= MAX_FILES_PER_SCAN:
                self.report = replace(self.report, more=True)
                return False
            self.taken += 1
            self._sort(info)
        return True

    def _sort(self, info: ObjectInfo) -> None:
        kind = discovered_format(info.key)
        if kind is None:
            self.skips.append((info, UNSUPPORTED))
        elif info.size > MAX_FILE_BYTES:
            self.skips.append((info, TOO_LARGE))
        elif kind in LOOSE_KINDS:
            self.texts.append(info)
        else:
            self.report += _ingest_file(self.org, info, kind)

    def finish(self) -> DiscoveryReport:
        self.report += _record_skips(self.org, self.skips)
        for chunk in _text_chunks(self.texts):
            self.report += _ingest_texts(self.org, chunk)
        return self.report


def _ingest_file(org: Organization, info: ObjectInfo, kind: str) -> DiscoveryReport:
    """A batch file as a batch of its own, or, when it cannot be read or stored, a
    failed one with the reason."""
    data = _fetch(org, info)
    if data is None:
        return DiscoveryReport(waiting=1)
    name = _name(org, info)
    try:
        parsed = parse_batch_file(filename=info.key, data=data)
    except BatchFileError as exc:
        return _failed(org, [info], kind, exc.stored)
    outcome = _attempt(
        lambda claim: _create_batch(org, parsed.format, name, parsed.records, claim),
        _claim(org, [info], IngestedFileStatus.INGESTED),
    )
    if outcome is None:
        return DiscoveryReport(batches=1, ingested=1)
    if isinstance(outcome, _Seen):
        return DiscoveryReport(seen=1)
    _log_file("inbox_file_not_stored", org, info, outcome)
    return _failed(org, [info], kind, _stored_reason(outcome))


def _ingest_texts(org: Organization, infos: Sequence[ObjectInfo]) -> DiscoveryReport:
    """Loose `.txt` and `.eml` files as one batch, each a record: a transcript read from
    its header block, or an email read into its reply (`read_loose_file`). If the batch
    cannot be stored, each file is tried as a batch of its own, so only the file at fault
    fails."""
    records: list[ParsedRecord] = []
    read: list[ObjectInfo] = []
    for info in infos:
        raw = _fetch(org, info, limit=loose_read_limit(info.key))
        if raw is None:
            continue
        read.append(info)
        records.append(read_loose_file(_name(org, info), raw, filename=basename(info.key)))
    report = DiscoveryReport(waiting=len(infos) - len(read))
    if not read:
        return report
    outcome = _attempt(
        lambda claim: _create_batch(org, "txt", "", records, claim),
        _claim(org, read, IngestedFileStatus.INGESTED),
    )
    if outcome is None:
        return report + DiscoveryReport(batches=1, ingested=len(read))
    if isinstance(outcome, _Seen):
        return report + DiscoveryReport(seen=len(read))
    if len(read) > 1:
        for info in read:
            report += _ingest_texts(org, [info])
        return report
    _log_file("inbox_file_not_stored", org, read[0], outcome)
    return report + _failed(org, read, "txt", _stored_reason(outcome))


# ---- batches and the manifest ----------------------------------------------------------------


def _attempt(create: Callable[[Claim], Batch], claim: Claim) -> Exception | _Seen | None:
    """None once the batch and its manifest rows are stored; `MANIFEST_SEEN` when another
    scan recorded the versions first; else the error that refused the batch (all of it
    rolled back). A lost database connection fails the scan instead: it is retried."""
    try:
        create(claim)
    except IntegrityError as exc:
        return MANIFEST_SEEN if violated_constraint(exc) == MANIFEST_TAKEN else exc
    except OperationalError, InterfaceError:
        raise
    except Exception as exc:
        return exc
    return None


def _failed(
    org: Organization, infos: Sequence[ObjectInfo], kind: str, reason: str
) -> DiscoveryReport:
    """Each file as a failed batch with `reason`, which the batches screen shows. If even
    that cannot be stored, the scan fails, and the next one tries again."""
    report = DiscoveryReport()
    for info in infos:
        outcome = _attempt(
            _unreadable(org, kind, _name(org, info), reason),
            _claim(org, [info], IngestedFileStatus.FAILED, reason=reason),
        )
        if isinstance(outcome, Exception):
            raise outcome
        report += DiscoveryReport(seen=1) if outcome else DiscoveryReport(batches=1, failed=1)
    return report


def _unreadable(org: Organization, kind: str, name: str, reason: str) -> Callable[[Claim], Batch]:
    def create(claim: Claim) -> Batch:
        return _create_unreadable_batch(org, kind, name, reason, claim)

    return create


def _create_batch(
    org: Organization,
    file_format: str,
    source_name: str,
    records: Sequence[ParsedRecord],
    claim: Claim,
) -> Batch:
    """The batch of what discovery found, staged and finalized in one transaction with
    `claim`, which writes the manifest rows naming it."""
    actor = discovery_actor(org)
    with transaction.atomic():
        batch = Batch.objects.create(
            org=org,
            source=BatchSource.DISCOVERY,
            format=file_format,
            source_name=shown_name(org, source_name),
            **creator_fields(actor),
        )
        claim(batch)
        rejected = stage_records(batch, records)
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


def _create_unreadable_batch(
    org: Organization, file_format: str, source_name: str, error: str, claim: Claim
) -> Batch:
    """A file discovery could not read or store, as a `failed` batch with the reason
    (an upload refuses such a file instead), with `claim`."""
    actor = discovery_actor(org)
    now = timezone.now()
    with transaction.atomic():
        batch = Batch.objects.create(
            org=org,
            source=BatchSource.DISCOVERY,
            format=file_format,
            status=BatchStatus.FAILED,
            source_name=shown_name(org, source_name),
            error=error[:500],
            finalized_at=now,
            completed_at=now,
            **creator_fields(actor),
        )
        claim(batch)
        audit_batch(
            actor,
            batch,
            AuditAction.BATCH_CREATED,
            {"source": batch.source, "format": batch.format, "records": 0, "unreadable": True},
        )
    return batch


def _claim(
    org: Organization, infos: Sequence[ObjectInfo], status: str, *, reason: str = ""
) -> Claim:
    def claim(batch: Batch) -> None:
        IngestedFile.objects.bulk_create(
            [_row(org, info, status, reason=reason, batch=batch) for info in infos]
        )

    return claim


def _record_skips(org: Organization, skips: Sequence[tuple[ObjectInfo, str]]) -> DiscoveryReport:
    """The files discovery does not read, recorded once per version in one statement
    per chunk (a concurrent scan's rows stand)."""
    for start in range(0, len(skips), LISTING_CHUNK):
        chunk = skips[start : start + LISTING_CHUNK]
        with transaction.atomic():
            IngestedFile.objects.bulk_create(
                [_row(org, info, IngestedFileStatus.SKIPPED, reason=why) for info, why in chunk],
                ignore_conflicts=True,
            )
    return DiscoveryReport(skipped=len(skips))


def _row(
    org: Organization,
    info: ObjectInfo,
    status: str,
    *,
    reason: str = "",
    batch: Batch | None = None,
) -> IngestedFile:
    key_sha256, etag = file_version(info)
    return IngestedFile(
        org=org,
        key_sha256=key_sha256,
        etag=etag,
        name=shown_name(org, _name(org, info)),
        size=info.size,
        modified_at=info.modified,
        status=status,
        reason=reason[:200],
        batch=batch,
    )


# ---- helpers -----------------------------------------------------------------------------------


def _fetch(org: Organization, info: ObjectInfo, *, limit: int | None = None) -> bytes | None:
    """The file's bytes as listed, or None when it changed or could not be fetched (the
    store failing): it gets no manifest row, so the next scan tries again."""
    try:
        return read_listed(info, limit=limit)
    except ObjectChangedError:
        return None
    except Exception as exc:
        _log_file("inbox_file_not_fetched", org, info, exc)
        return None


def _stored_reason(error: Exception) -> str:
    """Why a file's batch could not be stored, in words that hold no value from it."""
    if is_database_error(error):
        said = database_error_summary(error)
        return f"The database refused it ({said})" if said else "The database refused it"
    return f"It could not be stored ({type(error).__name__})"


def _log_file(event: str, org: Organization, info: ObjectInfo, error: Exception) -> None:
    """A file named by its key's hash, and an error by its type and what the database
    said: an error's message may repeat the file's name or its content."""
    said = database_error_summary(error) if is_database_error(error) else ""
    log.warning(
        event,
        org_id=str(org.pk),
        key_sha256=file_version(info)[0],
        error_type=type(error).__name__,
        **({"database": said} if said else {}),
    )


def _text_chunks(infos: Sequence[ObjectInfo]) -> Iterator[list[ObjectInfo]]:
    """The scan's loose files in batches of at most `MAX_RECORDS` files and about
    `MAX_UNCOMPRESSED_BYTES` read, as a zip's members are bounded."""
    chunk: list[ObjectInfo] = []
    size = 0
    for info in infos:
        weight = min(info.size, loose_read_limit(info.key))
        if chunk and (len(chunk) >= MAX_RECORDS or size + weight > MAX_UNCOMPRESSED_BYTES):
            yield chunk
            chunk, size = [], 0
        chunk.append(info)
        size += weight
    if chunk:
        yield chunk


def file_version(info: ObjectInfo) -> tuple[str, str]:
    """A file's version as the manifest keys it: its key's hash and its etag."""
    return key_hash(info.key), info.etag[:200]


def key_hash(key: str) -> str:
    """SHA-256 of the key; a name that is not valid text (an undecodable file name, which
    Python carries as lone surrogates) is hashed as the bytes it stands for."""
    return hashlib.sha256(key.encode("utf-8", "surrogateescape")).hexdigest()


def _name(org: Organization, info: ObjectInfo) -> str:
    """The file's name under the inbox ("2026-11/calls.csv"), as storable text."""
    name = info.key.removeprefix(org.inbox_prefix)
    return name.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def _ignored(org: Organization, info: ObjectInfo) -> bool:
    return bool(_IGNORED.search(_name(org, info)))


def _counts(report: DiscoveryReport) -> dict[str, int | bool]:
    return {f.name: getattr(report, f.name) for f in fields(report)}

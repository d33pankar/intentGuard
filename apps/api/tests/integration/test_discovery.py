"""Inbox discovery (slice 3.3, ADR-0027), on the local folder and on S3 through moto.

EC1 for a directory: reading the same inbox again creates no batch, communication,
assessment or decision, and a changed file creates only its new records. Files are
dropped "five minutes ago" by scanning five minutes ahead (`later`): moto stamps an
object with the time it was put, so the scan's clock moves instead."""

from __future__ import annotations

import io
from collections.abc import Iterator, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from django.core.files.storage import FileSystemStorage, storages
from django.core.management import CommandError, call_command
from django.db import DataError
from django.utils import timezone
from procrastinate.contrib.django.models import ProcrastinateJob
from pytest_django import Settings

from intentguard.accounts.models import User
from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.communications import selectors as communication_selectors
from intentguard.communications.models import (
    Batch,
    BatchRecord,
    BatchSource,
    BatchStatus,
    Communication,
    IngestedFile,
    IngestedFileStatus,
)
from intentguard.communications.services import batches as batch_services
from intentguard.communications.services import discovery
from intentguard.communications.services.discovery import (
    DiscoveryReport,
    discover,
    file_version,
    queue_discovery,
)
from intentguard.core.objects import ObjectInfo, list_objects, object_exists, put_object
from intentguard.domain import batch_files
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import create_organization
from intentguard.worker import tasks
from support.batches import csv_bytes, drain, jsonl, outcomes, record, zip_bytes
from support.db import db_fingerprint
from support.emails import GMAIL_OWN, GMAIL_REPLY, SENDER, eml
from support.storage import object_store

if TYPE_CHECKING:
    from conftest import Race, RenderedLogs

pytestmark = pytest.mark.django_db

HISTORY = (
    "communications_communication",
    "communications_assessment",
    "decisions_decision",
    "decisions_decisioninput",
    "customers_customer",
    "customers_customeridentifier",
    "communications_batch",
    "communications_batchrecord",
    "communications_ingestedfile",
    "audit_auditevent",
)
HEADER = "Customer Phone: +91 98765 4{n:04d}\nProduct ID: gold-card\n\n"


@pytest.fixture(params=["filesystem", "moto"])
def store(
    request: pytest.FixtureRequest,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[str]:
    with object_store(request.param, settings, monkeypatch, tmp_path):
        yield request.param


@pytest.fixture
def inbox(owner: Membership, product: Product, store: str) -> Organization:
    org = owner.org
    org.inbox_enabled = True
    org.save(update_fields=["inbox_enabled"])
    return org


def later(minutes: int = 5) -> datetime:
    return timezone.now() + timedelta(minutes=minutes)


def drop(org: Organization, name: str, data: bytes) -> None:
    put_object(f"{org.inbox_prefix}{name}", data)


def text_file(n: int) -> bytes:
    return (HEADER.format(n=n) + str(record(n)["text"])).encode()


def scan(org: Organization) -> DiscoveryReport:
    """A scan five minutes from now, and every batch it created run to the end."""
    report = discover(org.pk, now=later())
    for batch in Batch.objects.filter(org=org, status=BatchStatus.PROCESSING):
        drain(batch)
    return report


def test_rerunning_the_same_directory_changes_nothing(inbox: Organization) -> None:
    drop(inbox, "calls.jsonl", jsonl(record(n) for n in range(1, 6)))
    drop(inbox, "2026-11/calls.csv", csv_bytes([record(n) for n in range(6, 11)]))
    drop(inbox, "calls.zip", zip_bytes({f"call-{n}.txt": text_file(n) for n in range(11, 14)}))
    for n in range(14, 17):
        drop(inbox, f"loose/call-{n}.txt", text_file(n))

    first = scan(inbox)

    assert first == DiscoveryReport(batches=4, ingested=6)  # 3 files, and 3 texts as one
    batches = Batch.objects.filter(org=inbox)
    assert {b.format for b in batches} == {"jsonl", "csv", "zip", "txt"}
    assert all(b.source == BatchSource.DISCOVERY for b in batches)
    assert all(b.status == BatchStatus.COMPLETED for b in batches)
    assert sum(outcomes(b)["created"] for b in batches) == 16
    assert IngestedFile.objects.filter(org=inbox, status=IngestedFileStatus.INGESTED).count() == 6
    before = db_fingerprint(*HISTORY)

    again = scan(inbox)

    assert again == DiscoveryReport(seen=6)
    assert db_fingerprint(*HISTORY) == before
    inbox.refresh_from_db()
    assert inbox.inbox_scanned_at is not None


def test_a_changed_file_creates_only_its_new_records(inbox: Organization) -> None:
    drop(inbox, "calls.jsonl", jsonl(record(n) for n in range(1, 6)))
    scan(inbox)
    first = Batch.objects.get(org=inbox)

    drop(inbox, "calls.jsonl", jsonl(record(n) for n in range(1, 8)))  # two more records
    report = scan(inbox)

    assert report == DiscoveryReport(batches=1, ingested=1)
    second = Batch.objects.filter(org=inbox).exclude(pk=first.pk).get()
    counts = outcomes(second)
    assert (counts["duplicate"], counts["created"]) == (5, 2)
    versions = IngestedFile.objects.filter(org=inbox).values_list("key_sha256", "batch_id")
    assert len({key for key, _ in versions}) == 1  # one file, two versions
    assert {batch for _, batch in versions} == {first.pk, second.pk}


def test_an_unsettled_file_waits_for_the_next_scan(inbox: Organization) -> None:
    drop(inbox, "calls.jsonl", jsonl([record(1)]))

    assert discover(inbox.pk, now=timezone.now()) == DiscoveryReport(waiting=1)
    assert not Batch.objects.filter(org=inbox).exists()
    assert not IngestedFile.objects.filter(org=inbox).exists()

    assert discover(inbox.pk, now=later()) == DiscoveryReport(batches=1, ingested=1)


def test_unsupported_and_oversized_files_are_skipped_once(
    inbox: Organization, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(discovery, "MAX_FILE_BYTES", 1_000)
    drop(inbox, "notes.docx", b"not a batch")
    drop(inbox, "big.csv", csv_bytes([record(n) for n in range(1, 40)]))

    assert scan(inbox) == DiscoveryReport(skipped=2)
    rows = dict(IngestedFile.objects.filter(org=inbox).values_list("name", "reason"))
    assert rows == {"notes.docx": discovery.UNSUPPORTED, "big.csv": discovery.TOO_LARGE}
    assert not IngestedFile.objects.filter(org=inbox).exclude(status="skipped").exists()
    assert not Batch.objects.filter(org=inbox).exists()

    assert scan(inbox) == DiscoveryReport(seen=2)
    assert IngestedFile.objects.filter(org=inbox).count() == 2


def test_a_file_that_cannot_be_read_fails_its_batch(inbox: Organization) -> None:
    drop(inbox, "broken.zip", b"PK not really a zip")

    assert scan(inbox) == DiscoveryReport(batches=1, failed=1)

    batch = Batch.objects.get(org=inbox)
    assert batch.status == BatchStatus.FAILED and batch.record_count == 0
    assert batch.error and batch.completed_at is not None
    row = IngestedFile.objects.get(org=inbox)
    assert row.status == IngestedFileStatus.FAILED and row.batch_id == batch.pk
    assert row.reason == batch.error[:200]
    assert scan(inbox) == DiscoveryReport(seen=1)


def test_a_disabled_inbox_is_never_read(
    owner: Membership, product: Product, store: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = owner.org
    drop(org, "calls.jsonl", jsonl([record(1)]))

    def refuse(prefix: str) -> Iterator[ObjectInfo]:
        raise AssertionError("a disabled inbox was listed")

    monkeypatch.setattr(discovery, "iter_objects", refuse)
    assert discover(org.pk, now=later()) == DiscoveryReport()
    assert queue_discovery() == 0
    assert not IngestedFile.objects.exists() and not Batch.objects.exists()


def test_dot_files_and_macos_forks_are_left_alone(inbox: Organization) -> None:
    drop(inbox, ".DS_Store", b"\x00\x00")
    drop(inbox, "__MACOSX/._calls.csv", b"fork")
    drop(inbox, "uploads/.calls.csv.a1b2c3", b"a partial copy")

    assert scan(inbox) == DiscoveryReport()
    assert not IngestedFile.objects.exists()


def test_discovery_acts_as_the_system(inbox: Organization) -> None:
    drop(inbox, "calls.jsonl", jsonl([record(1)]))
    scan(inbox)

    batch = Batch.objects.get(org=inbox)
    assert (batch.created_by_id, batch.api_key_id, batch.actor_display) == (
        None,
        None,
        "discovery",
    )
    assert outcomes(batch)["created"] == 1
    events = AuditEvent.objects.filter(org=inbox, actor_display="discovery")
    assert set(events.values_list("action", flat=True)) == {
        "batch.created",
        "batch.finalized",
        "customer.created",
        "communication.ingested",
    }
    assert set(events.values_list("actor_kind", flat=True)) == {"system"}


def test_loose_text_files_are_one_batch_and_records_name_their_files(
    inbox: Organization,
) -> None:
    drop(inbox, "call-1.txt", text_file(1))
    drop(inbox, "call-2.txt", b"\xff\xfe not UTF-8")

    assert scan(inbox) == DiscoveryReport(batches=1, ingested=2)

    batch = Batch.objects.get(org=inbox)
    assert batch.format == "txt" and batch.source_name == ""
    rows = {r.member: r for r in BatchRecord.objects.filter(batch=batch)}
    assert rows["call-1.txt"].outcome == "created"
    assert rows["call-2.txt"].outcome == "rejected"
    assert rows["call-2.txt"].error == "The file is not UTF-8 text"


def test_loose_emails_share_the_text_files_batch(
    inbox: Organization, rendered_logs: RenderedLogs
) -> None:
    """ADR-0034: a loose `.eml` is batched like a loose `.txt`, read into its reply and
    sender, its product read from its subject ("Re: Your gold card offer") as a
    transcript's is from its header; one that cannot be read, or names no product, is a
    rejected record with the reason, and the logs name no file, sender or word of it."""
    drop(inbox, "call-1.txt", text_file(1))
    drop(inbox, "replies/asha-rao.eml", eml(GMAIL_REPLY))
    drop(inbox, "replies/broken.eml", b"\xff\xfe")
    drop(inbox, "replies/unnamed.eml", eml("Call me.", subject="Hello", message_id="<u@x>"))

    assert scan(inbox) == DiscoveryReport(batches=1, ingested=4)

    batch = Batch.objects.get(org=inbox)
    assert batch.format == "txt"
    rows = {r.member: r for r in BatchRecord.objects.filter(batch=batch)}
    assert rows["call-1.txt"].outcome == "created"
    assert rows["replies/asha-rao.eml"].outcome == "created"
    assert rows["replies/broken.eml"].outcome == "rejected"
    assert rows["replies/broken.eml"].error == (
        "The file cannot be read as an email: the email holds bytes that cannot be decoded as text"
    )
    unnamed = rows["replies/unnamed.eml"]
    assert unnamed.outcome == "rejected" and unnamed.errors == [
        {"field": "product_code", "message": "required"}
    ]
    comm = Communication.objects.get(batch=batch, channel="email")
    assert comm.campaign.product.code == "gold-card"
    assert comm.text == GMAIL_OWN and comm.raw_filename == "asha-rao.eml"
    assert comm.metadata == {"email": {"attachments": 0, "quoted_lines": 3}}
    assert comm.customer.identifiers.filter(value_normalized=SENDER).exists()
    lines = rendered_logs.lines
    assert lines and not any(
        secret in line
        for line in lines
        for secret in ("asha", "Asha", "broken", "unnamed", "send me the details")
    )

    assert scan(inbox) == DiscoveryReport(seen=4)
    assert Communication.objects.filter(org=inbox).count() == 2


def test_an_email_past_its_limit_is_rejected_unread(
    inbox: Organization, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(batch_files, "MAX_EML_BYTES", 2048)
    drop(inbox, "big.eml", eml("y " * 5_000))

    assert scan(inbox) == DiscoveryReport(batches=1, ingested=1)
    (row,) = BatchRecord.objects.filter(batch__org=inbox)
    assert row.outcome == "rejected" and row.error == "The file is larger than 2 KiB"


def test_text_files_beyond_a_batch_share_the_next(
    inbox: Organization, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(discovery, "MAX_RECORDS", 2)
    for n in range(1, 6):
        drop(inbox, f"call-{n}.txt", text_file(n))

    assert scan(inbox) == DiscoveryReport(batches=3, ingested=5)
    assert sorted(Batch.objects.filter(org=inbox).values_list("record_count", flat=True)) == [
        1,
        2,
        2,
    ]


def test_names_are_masked_when_the_organization_masks(inbox: Organization) -> None:
    inbox.mask_pii = True
    inbox.save(update_fields=["mask_pii"])
    drop(inbox, "call +91 98765 00001.txt", text_file(1))
    drop(inbox, "calls for a@example.com.jsonl", jsonl([record(2)]))

    scan(inbox)

    names = set(IngestedFile.objects.filter(org=inbox).values_list("name", flat=True))
    assert names == {"call [phone].txt", "calls for [email].jsonl"}
    members = set(BatchRecord.objects.filter(org=inbox).values_list("member", flat=True))
    assert "call [phone].txt" in members
    assert "calls for [email].jsonl" in set(
        Batch.objects.filter(org=inbox).values_list("source_name", flat=True)
    )


def test_a_scan_that_loses_a_race_commits_nothing(
    inbox: Organization, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another scan recorded this version after this one compared the manifest: the
    unique constraint refuses the second batch's manifest row, and with it the batch."""
    drop(inbox, "calls.jsonl", jsonl([record(1)]))
    [info] = list_objects(inbox.inbox_prefix)
    key_sha256, etag = file_version(info)
    other = Batch.objects.create(
        org=inbox, source="discovery", format="jsonl", status=BatchStatus.PROCESSING
    )
    IngestedFile.objects.create(
        org=inbox,
        key_sha256=key_sha256,
        etag=etag,
        size=info.size,
        modified_at=info.modified,
        status=IngestedFileStatus.INGESTED,
        batch=other,
    )
    monkeypatch.setattr(communication_selectors, "seen_file_versions", lambda org, versions: set())

    assert discover(inbox.pk, now=later()) == DiscoveryReport(seen=1)
    assert list(Batch.objects.filter(org=inbox)) == [other]


def test_a_file_that_cannot_be_fetched_is_tried_again(
    inbox: Organization, monkeypatch: pytest.MonkeyPatch
) -> None:
    drop(inbox, "calls.jsonl", jsonl([record(1)]))

    def unavailable(info: ObjectInfo, *, limit: int | None = None) -> bytes:
        raise OSError("the store is down")

    with monkeypatch.context() as patched:
        patched.setattr(discovery, "read_listed", unavailable)
        assert discover(inbox.pk, now=later()) == DiscoveryReport(waiting=1)
    assert not IngestedFile.objects.exists()

    assert discover(inbox.pk, now=later()) == DiscoveryReport(batches=1, ingested=1)


def test_each_enabled_inbox_gets_one_waiting_scan(inbox: Organization, user: User) -> None:
    other = create_organization(name="Quiet", slug="quiet", owner=user)
    assert not other.inbox_enabled
    ProcrastinateJob.objects.filter(task_name=discovery.DISCOVERY_TASK).delete()

    assert queue_discovery() == 1
    assert queue_discovery() == 0  # it still waits

    [job] = ProcrastinateJob.objects.filter(task_name=discovery.DISCOVERY_TASK)
    assert job.args == {"org_id": str(inbox.pk)}
    assert job.queueing_lock == job.lock == f"inbox:{inbox.pk}"
    assert job.priority == discovery.DISCOVERY_PRIORITY


def test_the_inbox_is_never_moved_or_emptied(inbox: Organization) -> None:
    drop(inbox, "calls.jsonl", jsonl([record(1)]))
    scan(inbox)
    assert object_exists(f"{inbox.inbox_prefix}calls.jsonl")


# ---- the command and the jobs ------------------------------------------------------------------


def test_the_command_reads_one_inbox_or_every_enabled_one(
    inbox: Organization, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The command scans now; with no settling time, a file just dropped is read."""
    monkeypatch.setattr(discovery, "SETTLE_SECONDS", 0)
    drop(inbox, "calls.jsonl", jsonl([record(1)]))
    out = io.StringIO()

    call_command("discover_inbox", "--org", inbox.slug, stdout=out)

    assert out.getvalue().startswith(f"{inbox.slug}: 1 batches from 1 files")
    inbox.inbox_enabled = False
    inbox.save(update_fields=["inbox_enabled"])
    with pytest.raises(CommandError, match="is off"):
        call_command("discover_inbox", "--org", inbox.slug)
    with pytest.raises(CommandError, match="No organization"):
        call_command("discover_inbox", "--org", "no-such-org")


def test_a_failed_scan_is_logged_and_raised_by_its_type_alone(
    inbox: Organization, monkeypatch: pytest.MonkeyPatch, rendered_logs: RenderedLogs
) -> None:
    """An operating system's message names the path it failed on, and a file's name may
    carry a number: the job's error and its log line carry the error's type only."""
    secret = "call +91 98765 41234.txt"

    def failing(prefix: str) -> Iterator[ObjectInfo]:
        raise PermissionError(f"[Errno 13] Permission denied: '{prefix}{secret}'")

    monkeypatch.setattr(discovery, "iter_objects", failing)
    context = SimpleNamespace(job=SimpleNamespace(id=9, attempts=0, queue="batches"))

    with pytest.raises(tasks.InboxScanFailedError) as raised:
        tasks.discover_inbox_org(context, str(inbox.pk))  # type: ignore[arg-type]

    assert str(raised.value) == "PermissionError" and raised.value.__cause__ is None
    assert any("inbox_scan_failed" in line for line in rendered_logs.lines)
    assert not any("98765" in line for line in rendered_logs.lines)


def test_the_hourly_run_queues_each_enabled_inbox(inbox: Organization) -> None:
    ProcrastinateJob.objects.filter(task_name=discovery.DISCOVERY_TASK).delete()
    context = SimpleNamespace(job=SimpleNamespace(id=8, attempts=0, queue="default"))
    tasks.discover_inbox(context, 0)  # type: ignore[arg-type]
    assert ProcrastinateJob.objects.filter(
        task_name=discovery.DISCOVERY_TASK, args={"org_id": str(inbox.pk)}
    ).exists()


# ---- what the review found (3.3) ---------------------------------------------------------------


def test_one_file_that_cannot_be_stored_fails_alone(
    inbox: Organization, monkeypatch: pytest.MonkeyPatch, rendered_logs: RenderedLogs
) -> None:
    """A file the database refuses becomes a failed batch with a safe reason, and the
    files after it are still read: one bad file never stops an inbox."""
    drop(inbox, "a-bad.jsonl", jsonl([record(1)]))
    drop(inbox, "b-good.jsonl", jsonl([record(2)]))
    real = batch_services.stage_records
    refused: list[bool] = []

    def refuse_first(batch: Batch, records: object) -> int:
        if not refused:
            refused.append(True)
            raise DataError("invalid input syntax for type json: 98765 40001")
        return real(batch, records)  # type: ignore[arg-type]

    monkeypatch.setattr(discovery, "stage_records", refuse_first)

    report = scan(inbox)

    assert report == DiscoveryReport(batches=2, ingested=1, failed=1)
    failed = Batch.objects.get(org=inbox, status=BatchStatus.FAILED)
    assert failed.error == "The database refused it" and failed.source_name == "a-bad.jsonl"
    row = IngestedFile.objects.get(org=inbox, batch=failed)
    assert row.status == IngestedFileStatus.FAILED and row.reason == failed.error
    assert scan(inbox) == DiscoveryReport(seen=2)  # the failed version is not read again
    lines = rendered_logs.lines
    assert any("inbox_file_not_stored" in line for line in lines)
    assert not any("98765" in line or "a-bad" in line for line in lines)


def test_text_files_whose_batch_cannot_be_stored_are_tried_one_by_one(
    inbox: Organization, monkeypatch: pytest.MonkeyPatch
) -> None:
    for n in (1, 2, 3):
        drop(inbox, f"call-{n}.txt", text_file(n))
    real = batch_services.stage_records

    def refuse_many(batch: Batch, records: Sequence[object]) -> int:
        if len(records) > 1:
            raise DataError("refused")
        return real(batch, records)  # type: ignore[arg-type]

    monkeypatch.setattr(discovery, "stage_records", refuse_many)

    assert scan(inbox) == DiscoveryReport(batches=3, ingested=3)
    assert set(Batch.objects.filter(org=inbox).values_list("record_count", flat=True)) == {1}


def test_a_large_drop_is_read_over_scans_that_queue_each_other(
    inbox: Organization, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A scan records at most its limit and queues the next at once; the files beyond
    the limit are never hidden behind the ones already seen."""
    monkeypatch.setattr(discovery, "MAX_FILES_PER_SCAN", 2)
    for n in range(1, 6):
        drop(inbox, f"calls-{n}.jsonl", jsonl([record(n)]))
    ProcrastinateJob.objects.filter(task_name=discovery.DISCOVERY_TASK).delete()

    first = scan(inbox)

    assert (first.ingested, first.more) == (2, True)
    assert ProcrastinateJob.objects.filter(
        task_name=discovery.DISCOVERY_TASK, args={"org_id": str(inbox.pk)}
    ).exists()
    second, third = scan(inbox), scan(inbox)
    assert (second.ingested, second.seen, second.more) == (2, 2, True)
    assert (third.ingested, third.seen, third.more) == (1, 4, False)
    assert IngestedFile.objects.filter(org=inbox).count() == 5


def test_a_headerless_file_keeps_no_value_from_it_in_its_reason(inbox: Organization) -> None:
    """A CSV without its header row names its first record's cells as unknown columns:
    shown to an uploader once, but an inbox's reason is kept, so it names none."""
    drop(inbox, "calls.csv", b"Asha,Mumbai,Interested\nRavi,Pune,Busy\n")

    assert scan(inbox) == DiscoveryReport(batches=1, failed=1)

    batch = Batch.objects.get(org=inbox)
    row = IngestedFile.objects.get(org=inbox)
    for kept in (batch.error, row.reason):
        assert "Asha" not in kept and "Mumbai" not in kept
        assert kept == "The header names columns that import format v1 does not have"


def test_a_text_file_under_a_long_path_keeps_its_record(inbox: Organization) -> None:
    """The record keeps the file's own name; its full path under the inbox is the
    record's member, cut to fit."""
    folder = "f" * 200
    drop(inbox, f"{folder}/call-{'x' * 60}.txt", text_file(1))

    assert scan(inbox) == DiscoveryReport(batches=1, ingested=1)
    [row] = BatchRecord.objects.filter(org=inbox)
    assert row.outcome == "created" and row.member.startswith(folder)


def test_a_key_that_escapes_through_name_cleaning_reads_only_its_own_object(
    inbox: Organization, user: User
) -> None:
    """A bucket key with backslashes and `..` would name another organization's file once
    cleaned by the storage API; discovery reads its own object, verbatim."""
    other = create_organization(name="Other", slug="other-org", owner=user)
    put_object(f"{other.inbox_prefix}calls.jsonl", jsonl([record(9, text="Theirs, not ours.")]))
    escaping = f"x\\..\\..\\{other.pk}\\calls.jsonl"
    storage: Any = storages["objects"]
    data = jsonl([record(1)])
    if isinstance(storage, FileSystemStorage):
        path = Path(storage.location) / inbox.inbox_prefix / escaping
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    else:
        client = storage.connection.meta.client
        client.put_object(
            Bucket=storage.bucket_name, Key=f"{inbox.inbox_prefix}{escaping}", Body=data
        )

    assert scan(inbox) == DiscoveryReport(batches=1, ingested=1)
    [communication] = Communication.objects.filter(org=inbox)
    assert "Theirs" not in (communication.text or "")
    assert object_exists(f"{other.inbox_prefix}calls.jsonl")


@pytest.mark.django_db(transaction=True)
def test_two_scans_at_once_record_a_version_once(
    inbox: Organization, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both scans find the file unseen before either commits: the manifest's unique key
    lets one batch commit, and the other scan writes nothing."""
    drop(inbox, "calls.jsonl", jsonl([record(1)]))
    real = communication_selectors.seen_file_versions

    def held(org: Organization, versions: Sequence[tuple[str, str]]) -> set[tuple[str, str]]:
        seen = real(org, versions)
        race.hold()
        return seen

    monkeypatch.setattr(communication_selectors, "seen_file_versions", held)
    when = later()

    outcomes = race.run(lambda: discover(inbox.pk, now=when), lambda: discover(inbox.pk, now=when))

    assert sorted(outcomes, key=lambda report: report.batches) == [  # type: ignore[attr-defined]
        DiscoveryReport(seen=1),
        DiscoveryReport(batches=1, ingested=1),
    ]
    assert Batch.objects.filter(org=inbox).count() == 1
    assert IngestedFile.objects.filter(org=inbox).count() == 1

"""Batch ingestion (ADR-0025): every record's outcome, committed with its effect."""

from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from django.db.models import QuerySet
from django.utils import timezone
from procrastinate.contrib.django import app
from procrastinate.contrib.django.models import ProcrastinateJob

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import create_product
from intentguard.communications import selectors as communication_selectors
from intentguard.communications import services
from intentguard.communications.models import (
    Batch,
    BatchRecord,
    BatchStatus,
    Communication,
)
from intentguard.communications.services import (
    BatchDefaults,
    BatchEmptyError,
    BatchNotOpenError,
    BatchTooLargeError,
    IngestRequest,
    add_records,
    create_batch,
    finalize_batch,
    finish_batch_if_done,
    ingest,
    ingest_record,
    ingestion,
    mark_record_failed,
    sweep,
    sweep_batches,
    upload_batch,
)
from intentguard.communications.services import batches as batch_services
from intentguard.core import queue
from intentguard.core.errors import ForbiddenError, InvalidInputError, NotFoundError
from intentguard.customers.models import IdentityConflict
from intentguard.customers.services import resolve_customer
from intentguard.decisions.services import process_communication
from intentguard.domain.batch_files import RecordFields
from intentguard.orgs.context import ApiKeyActor
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import issue_api_key, revoke_api_key
from support.batches import INTERESTED, drain, jsonl, outcomes, record, zip_bytes
from support.shadow import model_cache, run_shadow_jobs, shadow_jobs, shadowed_candidate

pytestmark = pytest.mark.django_db

NO_DEFAULTS = BatchDefaults()


def _fields(*records: dict[str, object]) -> list[RecordFields]:
    return [RecordFields.model_validate(r) for r in records]


def _jobs_of(batch: Batch) -> QuerySet[ProcrastinateJob]:
    """The batch's record jobs (transactional tests leave other jobs in the queue)."""
    ids = [str(pk) for pk in BatchRecord.objects.filter(batch=batch).values_list("pk", flat=True)]
    return ProcrastinateJob.objects.filter(task_name="ingest_batch_record", args__record_id__in=ids)


def _batch(actor: Membership | ApiKeyActor, *records: dict[str, object]) -> Batch:
    return create_batch(actor=actor, defaults=NO_DEFAULTS, records=_fields(*records), finalize=True)


def test_every_record_gets_its_outcome(owner: Membership, product: Product) -> None:
    earlier = ingest(actor=owner, request=IngestRequest(**record(9))).communication  # type: ignore[arg-type]
    holder_a = resolve_customer(actor=owner, phone="+91 98765 11111").customer
    holder_b = resolve_customer(actor=owner, email="b@example.com").customer
    batch = _batch(
        owner,
        record(1),  # new
        record(1),  # the same call again in the batch: a duplicate of record 1
        record(9),  # a replay of a communication stored before the batch
        record(2, phone=None),  # no identifier: rejected
        record(3, phone="+91 98765 11111", email="b@example.com"),  # two customers
        record(4, product_code="no-such-card"),  # unknown product: rejected
    )
    assert batch.status == BatchStatus.PROCESSING
    assert _jobs_of(batch).count() == 6

    drain(batch)

    batch.refresh_from_db()
    assert batch.status == BatchStatus.COMPLETED and batch.completed_at is not None
    rows = {r.position: r for r in BatchRecord.objects.filter(batch=batch)}
    assert [rows[p].outcome for p in sorted(rows)] == [
        "created",
        "duplicate",
        "duplicate",
        "rejected",
        "identity_conflict",
        "rejected",
    ]
    created = Communication.objects.get(batch=batch)
    assert rows[1].communication_id == created.pk and created.source == "batch"
    assert rows[2].communication_id == created.pk
    assert rows[3].communication_id == earlier.pk and earlier.batch_id is None
    assert rows[4].error_code == "invalid_input" and rows[4].errors
    assert {e["field"] for e in rows[4].errors} == {"phone"}
    conflict = IdentityConflict.objects.get()
    assert rows[5].conflict_id == conflict.pk and rows[5].error_code == "identity_conflict"
    assert {holder_a.mid, holder_b.mid} <= set(conflict.candidate_mids)
    assert rows[6].error_code == "not_found"
    # The staged text is gone, except where a retry may need it.
    assert [p for p in sorted(rows) if rows[p].payload is not None] == [5]
    assert all(rows[p].finished_at is not None and rows[p].attempts == 1 for p in rows)
    [completed] = AuditEvent.objects.filter(action="batch.completed")
    assert completed.actor_kind == "system" and completed.actor_display == "batches"
    assert completed.context["records"]["created"] == 1
    assert completed.context["records"]["duplicate"] == 2
    assert completed.context["scoring"]["scored"] == 1


def test_the_created_outcome_commits_with_its_communication(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure inside the write transaction leaves the record pending and nothing
    else; the next run creates the communication and settles the record together."""
    batch = _batch(owner, record(1))
    [row] = BatchRecord.objects.filter(batch=batch)

    def queue_down(communication: Communication) -> None:
        raise RuntimeError("queue unavailable")

    monkeypatch.setattr(ingestion, "enqueue_scoring", queue_down)
    with pytest.raises(RuntimeError):
        ingest_record(row.pk)
    row.refresh_from_db()
    assert row.outcome == "pending" and row.payload is not None and row.communication is None
    assert not Communication.objects.exists()

    monkeypatch.undo()
    assert ingest_record(row.pk, attempt=2) == "created"
    row.refresh_from_db()
    assert row.outcome == "created" and row.payload is None and row.attempts == 2
    assert row.communication == Communication.objects.get(batch=batch)


def test_a_settled_record_is_never_ingested_again(owner: Membership, product: Product) -> None:
    batch = _batch(owner, record(1), record(2))
    first, second = BatchRecord.objects.filter(batch=batch).order_by("position")
    assert ingest_record(first.pk) == "created"
    assert ingest_record(first.pk) is None  # a job that runs twice
    BatchRecord.objects.filter(pk=second.pk).update(outcome="cancelled", payload=None)
    assert ingest_record(second.pk) is None
    assert Communication.objects.count() == 1


def test_a_record_cancelled_mid_run_writes_nothing(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The job read the record pending; a cancel commits before its write transaction
    claims the row: the claim sees the cancel, and nothing is stored."""
    batch = _batch(owner, record(1))
    [row] = BatchRecord.objects.filter(batch=batch)
    stale = communication_selectors.record_for_ingest(row.pk)
    BatchRecord.objects.filter(pk=row.pk).update(outcome="cancelled", payload=None)
    monkeypatch.setattr(communication_selectors, "record_for_ingest", lambda _: stale)
    assert ingest_record(row.pk) is None
    assert not Communication.objects.exists()


def test_a_creator_who_can_no_longer_ingest_stops_the_batch(
    analyst: Membership, product: Product
) -> None:
    batch = _batch(analyst, record(1), record(2))
    Membership.objects.filter(pk=analyst.pk).update(role="reviewer")
    drain(batch)
    rows = BatchRecord.objects.filter(batch=batch)
    assert {r.outcome for r in rows} == {"rejected"}
    assert {r.error_code for r in rows} == {"forbidden"}
    assert not Communication.objects.exists()


def test_a_revoked_key_stops_its_batch(org: Organization, product: Product) -> None:
    issued = issue_api_key(org=org, name="crm", scopes=[], created_by=None)
    actor = ApiKeyActor(issued.api_key)
    batch = _batch(actor, record(1), record(2))
    assert batch.api_key_id == issued.api_key.pk and batch.created_by_id is None
    first, second = BatchRecord.objects.filter(batch=batch).order_by("position")
    assert ingest_record(first.pk) == "created"
    revoke_api_key(issued.api_key)
    assert ingest_record(second.pk) == "rejected"
    second.refresh_from_db()
    assert second.error_code == "forbidden"


def test_the_last_failure_keeps_the_text_for_a_retry(owner: Membership, product: Product) -> None:
    batch = _batch(owner, record(1))
    [row] = BatchRecord.objects.filter(batch=batch)
    mark_record_failed(row.pk, "OperationalError: SQLSTATE 08006", attempt=4)
    row.refresh_from_db()
    assert row.outcome == "failed" and row.payload is not None and row.attempts == 4
    assert row.error == "OperationalError: SQLSTATE 08006"
    batch.refresh_from_db()
    assert batch.status == BatchStatus.COMPLETED  # nothing left pending


def test_the_batch_completes_only_once_its_communications_are_scored(
    owner: Membership, product: Product
) -> None:
    batch = _batch(owner, record(1), record(2))
    for row in BatchRecord.objects.filter(batch=batch):
        ingest_record(row.pk)
    batch.refresh_from_db()
    assert batch.status == BatchStatus.PROCESSING  # two communications wait for scoring
    assert not finish_batch_if_done(batch.pk)
    drain(batch)
    batch.refresh_from_db()
    assert batch.status == BatchStatus.COMPLETED
    assert AuditEvent.objects.filter(action="batch.completed").count() == 1
    assert not finish_batch_if_done(batch.pk)  # once only


def test_the_sweep_completes_what_no_finisher_saw_and_expires_stale_open_batches(
    owner: Membership, product: Product
) -> None:
    done = _batch(owner, record(1))
    BatchRecord.objects.filter(batch=done).update(outcome="rejected", payload=None)
    stale = create_batch(actor=owner, defaults=NO_DEFAULTS, records=_fields(record(2)))
    fresh = create_batch(actor=owner, defaults=NO_DEFAULTS, records=_fields(record(3)))
    Batch.objects.filter(pk=stale.pk).update(created_at=timezone.now() - timedelta(hours=25))

    report = sweep_batches()

    assert report.completed == 1 and report.expired == 1
    done.refresh_from_db()
    stale.refresh_from_db()
    fresh.refresh_from_db()
    assert done.status == "completed" and stale.status == "expired" and fresh.status == "open"
    [row] = BatchRecord.objects.filter(batch=stale)
    assert row.outcome == "cancelled" and row.payload is None and row.error_code == "expired"
    assert AuditEvent.objects.filter(action="batch.expired", subject_id=stale.pk).exists()
    assert sweep_batches().completed == 0


def test_open_batches_take_records_until_finalized(owner: Membership, product: Product) -> None:
    batch = create_batch(actor=owner, defaults=NO_DEFAULTS, name="  Monday calls  ")
    assert batch.status == BatchStatus.OPEN and batch.name == "Monday calls"
    with pytest.raises(BatchEmptyError):
        finalize_batch(actor=owner, batch_id=batch.pk)
    add_records(actor=owner, batch_id=batch.pk, records=_fields(record(1)))
    add_records(actor=owner, batch_id=batch.pk, records=_fields(record(2), record(3)))
    assert [r.position for r in BatchRecord.objects.filter(batch=batch)] == [1, 2, 3]
    finalized = finalize_batch(actor=owner, batch_id=batch.pk)
    assert finalized.status == BatchStatus.PROCESSING and finalized.record_count == 3
    again = finalize_batch(actor=owner, batch_id=batch.pk)  # idempotent
    assert again.status == BatchStatus.PROCESSING
    assert AuditEvent.objects.filter(action="batch.finalized").count() == 1
    with pytest.raises(BatchNotOpenError):
        add_records(actor=owner, batch_id=batch.pk, records=_fields(record(4)))
    Batch.objects.filter(pk=batch.pk).update(status="cancelled")
    with pytest.raises(BatchNotOpenError):
        finalize_batch(actor=owner, batch_id=batch.pk)


def test_limits(owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(batch_services, "MAX_RECORDS", 3)
    batch = create_batch(actor=owner, defaults=NO_DEFAULTS, records=_fields(record(1), record(2)))
    with pytest.raises(BatchTooLargeError):
        add_records(actor=owner, batch_id=batch.pk, records=_fields(record(3), record(4)))
    monkeypatch.setattr(batch_services, "MAX_RECORDS_PER_REQUEST", 1)
    with pytest.raises(InvalidInputError, match="at most 1 records"):
        add_records(actor=owner, batch_id=batch.pk, records=_fields(record(3), record(4)))
    with pytest.raises(InvalidInputError, match="at least one"):
        add_records(actor=owner, batch_id=batch.pk, records=[])


def test_defaults_are_checked_and_fill_only_what_records_leave_out(
    owner: Membership, product: Product
) -> None:
    other = create_product(actor=owner, code="silver-card", name="Silver Card")
    with pytest.raises(NotFoundError):
        create_batch(actor=owner, defaults=BatchDefaults(product_code="no-such-card"))
    with pytest.raises(InvalidInputError):
        create_batch(actor=owner, defaults=BatchDefaults(channel="pigeon"))
    batch = create_batch(
        actor=owner,
        defaults=BatchDefaults(product_code="silver-card", model="baseline"),
        records=_fields(record(1), record(2, product_code=None)),
        finalize=True,
    )
    assert batch.defaults == {"product_code": "silver-card", "model": "baseline"}
    drain(batch)
    by_position = {r.position: r.communication for r in BatchRecord.objects.filter(batch=batch)}
    assert by_position[1] is not None and by_position[1].campaign.product == product
    assert by_position[2] is not None and by_position[2].campaign.product == other


def test_zip_transcripts_are_read_from_their_headers(owner: Membership, product: Product) -> None:
    header = "Customer Phone: +91 98765 22222\nProduct ID: gold-card\nDate of Call: 2026-11-02\n\n"
    data = zip_bytes(
        {
            "calls/one.txt": header + INTERESTED,
            "calls/two.txt": INTERESTED,  # no header: no identifier, rejected
            "calls/notes.pdf": b"%PDF",
        }
    )
    batch = upload_batch(actor=owner, filename="calls.zip", data=data, defaults=NO_DEFAULTS)
    assert batch.format == "zip" and batch.source == "upload" and batch.source_name == "calls.zip"
    drain(batch)
    one, two, pdf = BatchRecord.objects.filter(batch=batch).order_by("position")
    assert one.outcome == "created" and one.member == "calls/one.txt"
    assert one.communication is not None
    assert one.communication.customer.identifiers.filter(value_normalized="+919876522222").exists()
    assert one.communication.event_date_only and one.communication.raw_filename == "calls/one.txt"
    assert two.outcome == "rejected"
    assert pdf.outcome == "rejected" and pdf.error.startswith("The member is not a .txt file")
    assert outcomes(batch)["created"] == 1


def test_an_unreadable_file_stores_nothing(owner: Membership, product: Product) -> None:
    with pytest.raises(InvalidInputError, match="Unknown column"):
        upload_batch(
            actor=owner, filename="calls.csv", data=b"text,colour\na,b\n", defaults=NO_DEFAULTS
        )
    assert not Batch.objects.exists() and not BatchRecord.objects.exists()


def test_rows_that_cannot_be_read_alone_are_rejected_at_once(
    owner: Membership, product: Product
) -> None:
    data = jsonl([record(1)]) + b"not json\n" + jsonl([record(2, campaign_id="nope")])
    batch = upload_batch(actor=owner, filename="calls.jsonl", data=data, defaults=NO_DEFAULTS)
    rows = list(BatchRecord.objects.filter(batch=batch).order_by("position"))
    assert [r.outcome for r in rows] == ["pending", "rejected", "rejected"]
    assert rows[1].error == "Line 2 is not a JSON object" and rows[1].payload is None
    assert rows[2].errors == [{"field": "campaign_id", "message": "is not a valid UUID"}]
    # Only the readable record was queued.
    assert _jobs_of(batch).count() == 1
    [created] = AuditEvent.objects.filter(action="batch.created")
    assert created.context == {"source": "upload", "format": "jsonl", "records": 3, "rejected": 2}


def test_a_file_of_unreadable_rows_completes_at_once(owner: Membership, product: Product) -> None:
    batch = upload_batch(
        actor=owner, filename="calls.jsonl", data=b"[]\n[]\n", defaults=NO_DEFAULTS
    )
    batch.refresh_from_db()
    assert batch.status == BatchStatus.COMPLETED


def test_names_are_masked_when_the_organization_masks(owner: Membership, product: Product) -> None:
    owner.org.mask_pii = True
    owner.org.save(update_fields=["mask_pii"])
    data = zip_bytes({"call 9876543210.txt": "Customer Phone: +91 98765 22222\n\n" + INTERESTED})
    batch = upload_batch(
        actor=owner, filename="riya@example.com.zip", data=data, defaults=NO_DEFAULTS
    )
    assert "riya" not in batch.source_name and "[email]" in batch.source_name
    [row] = BatchRecord.objects.filter(batch=batch)
    assert "9876543210" not in row.member


def test_scoring_jobs_of_batches_wait_behind_single_uploads(
    owner: Membership, product: Product
) -> None:
    single = ingest(actor=owner, request=IngestRequest(**record(50))).communication  # type: ignore[arg-type]
    batch = _batch(owner, record(1))
    drain_records = BatchRecord.objects.filter(batch=batch).values_list("pk", flat=True)
    for record_id in drain_records:
        ingest_record(record_id)
    batched = Communication.objects.get(batch=batch)
    priorities = {
        job.args.get("communication_id") or job.args.get("record_id"): job.priority
        for job in ProcrastinateJob.objects.all()
    }
    assert priorities[str(single.pk)] == ingestion.INTERACTIVE_SCORING_PRIORITY
    assert priorities[str(batched.pk)] == ingestion.BATCH_SCORING_PRIORITY
    assert priorities[str(drain_records[0])] == batch_services.BATCH_INGEST_PRIORITY
    assert (
        ingestion.INTERACTIVE_SCORING_PRIORITY
        > ingestion.BATCH_SCORING_PRIORITY
        > batch_services.BATCH_INGEST_PRIORITY
    )
    assert services.SCORING_QUEUE == "scoring" and batch_services.BATCH_QUEUE == "batches"


class _RefusingConnector:
    """Stands in for the pooled connector a worker swaps into Procrastinate's app: any
    use of it means a job went around the caller's transaction."""

    def __getattr__(self, name: str) -> object:
        raise AssertionError(f"the app's connector was used ({name})")


def test_jobs_are_queued_in_the_callers_transaction_even_inside_a_worker(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A worker replaces the app's connector with a pool of its own, so a job deferred
    through the app from inside a record's job would commit before (or without) the
    communication it scores. Jobs go through Django's connection (`core.queue`)."""
    batch = _batch(owner, record(1), record(2))
    first, second = BatchRecord.objects.filter(batch=batch).order_by("position")
    last_job = ProcrastinateJob.objects.order_by("-id").values_list("id", flat=True).first() or 0

    def fail_after_queueing(actor: object, communication: Communication) -> None:
        raise RuntimeError("audit store unavailable")

    with app.replace_connector(_RefusingConnector()):  # type: ignore[arg-type]
        assert ingest_record(first.pk) == "created"
        monkeypatch.setattr(ingestion, "_record_ingested", fail_after_queueing)
        with pytest.raises(RuntimeError):
            ingest_record(second.pk)

    created = Communication.objects.get(batch=batch)
    scoring = ProcrastinateJob.objects.filter(task_name="score_communication", id__gt=last_job)
    # The rolled-back record left no scoring job behind; the created one has its own.
    assert [job.args["communication_id"] for job in scoring] == [str(created.pk)]
    assert scoring.get().lock == f"score:{created.pk}" == scoring.get().queueing_lock
    second.refresh_from_db()
    assert second.outcome == "pending" and second.payload is not None


def test_a_deactivated_creator_stops_the_batch(analyst: Membership, product: Product) -> None:
    batch = _batch(analyst, record(1))
    analyst.user.is_active = False
    analyst.user.save(update_fields=["is_active"])
    drain(batch)
    [row] = BatchRecord.objects.filter(batch=batch)
    assert (row.outcome, row.error_code) == ("rejected", "forbidden")


def test_only_the_creator_adds_records_or_finalizes(
    owner: Membership, analyst: Membership, product: Product
) -> None:
    batch = create_batch(actor=analyst, defaults=NO_DEFAULTS, records=_fields(record(1)))
    with pytest.raises(ForbiddenError):
        add_records(actor=owner, batch_id=batch.pk, records=_fields(record(2)))
    with pytest.raises(ForbiddenError):
        finalize_batch(actor=owner, batch_id=batch.pk)
    issued = issue_api_key(org=owner.org, name="crm", scopes=[], created_by=None)
    with pytest.raises(ForbiddenError):
        finalize_batch(actor=ApiKeyActor(issued.api_key), batch_id=batch.pk)
    assert finalize_batch(actor=analyst, batch_id=batch.pk).status == "processing"


def test_the_sweep_queues_again_what_no_job_attends(owner: Membership, product: Product) -> None:
    """A record whose job is gone and a communication whose scoring job is gone are queued
    again; work a job waits for or runs is left alone."""
    batch = _batch(owner, record(1), record(2), record(3))
    first, second, third = BatchRecord.objects.filter(batch=batch).order_by("position")
    ingest_record(first.pk)
    created = Communication.objects.get(batch=batch)
    ProcrastinateJob.objects.filter(
        lock__in=[f"batch-record:{second.pk}", f"score:{created.pk}"]
    ).delete()
    # The third record's job is running (a lock, no queueing lock).
    ProcrastinateJob.objects.filter(lock=f"batch-record:{third.pk}").update(
        status="doing", queueing_lock=None
    )
    jobs_before = ProcrastinateJob.objects.count()

    report = sweep_batches()

    assert (report.requeued_records, report.requeued_scoring) == (1, 1)
    assert ProcrastinateJob.objects.count() == jobs_before + 2
    assert ProcrastinateJob.objects.filter(
        status="todo", queueing_lock=f"batch-record:{second.pk}", priority=10
    ).exists()
    assert ProcrastinateJob.objects.filter(
        status="todo", queueing_lock=f"score:{created.pk}", priority=50
    ).exists()
    again = sweep_batches()
    assert (again.requeued_records, again.requeued_scoring) == (0, 0)


def test_records_are_staged_in_inserts_bounded_by_size(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(batch_services, "INSERT_BYTES", 200)
    batch = create_batch(
        actor=owner, defaults=NO_DEFAULTS, records=_fields(*(record(n) for n in range(1, 8)))
    )
    assert list(
        BatchRecord.objects.filter(batch=batch)
        .order_by("position")
        .values_list("position", flat=True)
    ) == [1, 2, 3, 4, 5, 6, 7]


def test_a_job_already_queued_under_its_key_leaves_the_transaction_usable(
    owner: Membership, product: Product
) -> None:
    batch = _batch(owner, record(1))
    [row] = BatchRecord.objects.filter(batch=batch)
    with pytest.raises(queue.AlreadyQueued):
        queue.defer(batch_services.record_job(row.pk))  # its job is already waiting
    sweep.defer_once(batch_services.record_job(row.pk))  # swallowed
    assert BatchRecord.objects.filter(batch=batch).count() == 1  # the transaction lives
    assert _jobs_of(batch).count() == 1


def test_a_scoring_job_without_its_communication_is_retried_not_a_success() -> None:
    from types import SimpleNamespace

    from intentguard.worker import tasks

    context = SimpleNamespace(job=SimpleNamespace(id=7, attempts=0, queue="scoring"))
    with pytest.raises(Communication.DoesNotExist):
        tasks.score_communication(context, str(uuid.uuid4()))  # type: ignore[arg-type]


def test_maintenance_tasks_outrank_batch_ingestion() -> None:
    from intentguard.worker import tasks

    for name in ("sweep_batches", "purge_expired_text"):
        assert app.tasks[name].priority == tasks.MAINTENANCE_PRIORITY
    assert batch_services.BATCH_INGEST_PRIORITY < tasks.MAINTENANCE_PRIORITY
    assert tasks.MAINTENANCE_PRIORITY < ingestion.BATCH_SCORING_PRIORITY


def test_a_batch_completes_without_waiting_for_its_shadow_jobs(
    owner: Membership, product: Product, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Shadow jobs (ADR-0032) are nothing a batch waits for: its scored calls complete it
    while their shadow jobs still wait, one even stuck running on a dead worker, and the
    sweep neither queues nor settles any of them."""
    model_cache(monkeypatch, tmp_path)
    shadowed_candidate(owner, Campaign.objects.get(product=product, is_default=True), tmp_path)
    batch = _batch(owner, record(1), record(2))

    drain(batch)  # ingest and scoring only: no shadow job runs

    batch.refresh_from_db()
    assert batch.status == BatchStatus.COMPLETED
    created = list(Communication.objects.filter(batch=batch).values_list("pk", flat=True))
    waiting = list(shadow_jobs(created))
    assert len(waiting) == 2 and {job.priority for job in waiting} == {5}
    ProcrastinateJob.objects.filter(pk=waiting[0].id).update(status="doing", queueing_lock=None)
    queued = set(ProcrastinateJob.objects.values_list("id", "status"))

    assert sweep_batches() == services.SweepReport()
    assert set(ProcrastinateJob.objects.values_list("id", "status")) == queued
    assert not finish_batch_if_done(batch.pk)  # completed once, and stays so
    assert AuditEvent.objects.filter(action="batch.completed", subject_id=batch.pk).count() == 1


def test_shadow_work_never_moves_a_batchs_completion(
    owner: Membership, product: Product, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A batch's `completed_at` is when its last record or communication became final.
    Shadow jobs that run before the last finisher change none of its communications'
    state, their `updated_at` included, so the moment stays the scoring's."""
    model_cache(monkeypatch, tmp_path)
    shadowed_candidate(owner, Campaign.objects.get(product=product, is_default=True), tmp_path)
    batch = _batch(owner, record(1), record(2))
    for row in BatchRecord.objects.filter(batch=batch):
        ingest_record(row.pk)
    for pk in Communication.objects.filter(batch=batch).values_list("pk", flat=True):
        assert process_communication(pk).status == "scored"  # no finisher yet
    scored = dict(Communication.objects.filter(batch=batch).values_list("pk", "updated_at"))

    assert set(run_shadow_jobs([*scored])) == {"scored"}
    assert finish_batch_if_done(batch.pk)

    batch.refresh_from_db()
    assert dict(Communication.objects.filter(batch=batch).values_list("pk", "updated_at")) == (
        scored
    )
    assert batch.completed_at == max(scored.values())

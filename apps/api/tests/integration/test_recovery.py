"""Retrying what failed, and giving up on what keeps killing its worker (ADR-0026)."""

from __future__ import annotations

import io
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import connection
from django.utils import timezone
from procrastinate.contrib.django.models import ProcrastinateJob
from procrastinate.jobs import Job

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.communications.models import Batch, BatchRecord, Communication
from intentguard.communications.services import (
    BatchDefaults,
    BatchNotRetryableError,
    IngestRequest,
    cancel_batch,
    create_batch,
    ingest,
    ingest_record,
    mark_failed,
    mark_record_failed,
    retry_batch,
    retry_failed_scoring,
)
from intentguard.core import queue
from intentguard.customers.services import resolve_customer
from intentguard.domain.batch_files import RecordFields
from intentguard.orgs.models import Membership
from intentguard.worker import tasks
from support.batches import drain, outcomes, record
from support.subprocess_worker import recover_stalled_jobs
from support.worker import clear_queue

pytestmark = pytest.mark.django_db


def _batch(owner: Membership, *records: dict[str, object]) -> Batch:
    return create_batch(
        actor=owner,
        defaults=BatchDefaults(),
        records=[RecordFields.model_validate(r) for r in records],
        finalize=True,
    )


def _waiting(*rows: BatchRecord) -> int:
    """How many of these records have a job waiting."""
    ids = [str(row.pk) for row in rows]
    return ProcrastinateJob.objects.filter(
        task_name="ingest_batch_record", args__record_id__in=ids, status="todo"
    ).count()


def test_a_batch_retries_its_failed_and_conflicting_records_and_failed_scoring(
    owner: Membership, product: Product
) -> None:
    resolve_customer(actor=owner, phone="+91 98765 11111")
    resolve_customer(actor=owner, email="b@example.com")
    batch = _batch(
        owner,
        record(1),  # created, then its scoring fails
        record(2),  # fails to ingest
        record(3, phone="+91 98765 11111", email="b@example.com"),  # an identity conflict
    )
    first, second, third = BatchRecord.objects.filter(batch=batch).order_by("position")
    ingest_record(first.pk)
    created = Communication.objects.get(batch=batch)
    mark_failed(created.pk, "TimeoutError: no answer")
    mark_record_failed(second.pk, "OperationalError: SQLSTATE 08006", attempt=4)
    ingest_record(third.pk)
    drain(batch)
    batch.refresh_from_db()
    assert batch.status == "completed"
    assert outcomes(batch)["failed"] == 1 and outcomes(batch)["identity_conflict"] == 1

    report = retry_batch(actor=owner, batch_id=batch.pk)

    assert (report.records, report.scoring) == (2, 1)
    batch.refresh_from_db()
    assert batch.status == "processing" and batch.completed_at is None
    second.refresh_from_db()
    third.refresh_from_db()
    assert (second.outcome, second.error, second.payload is not None) == ("pending", "", True)
    assert (third.outcome, third.conflict_id) == ("pending", None)
    assert _waiting(second, third) == 2
    created.refresh_from_db()
    assert created.status == "pending" and created.error == ""
    [event] = AuditEvent.objects.filter(action="batch.retried")
    assert event.context == {"records": 2, "scoring": 1}

    drain(batch)

    batch.refresh_from_db()
    assert batch.status == "completed"
    assert outcomes(batch)["created"] == 2  # the failed one ingested this time
    assert outcomes(batch)["identity_conflict"] == 1  # still conflicting: resolve it first
    created.refresh_from_db()
    assert created.status == "scored"


def test_only_processing_or_completed_batches_are_retried(
    owner: Membership, product: Product
) -> None:
    open_batch = create_batch(actor=owner, defaults=BatchDefaults())
    with pytest.raises(BatchNotRetryableError):
        retry_batch(actor=owner, batch_id=open_batch.pk)
    cancelled = _batch(owner, record(1))
    cancel_batch(actor=owner, batch_id=cancelled.pk)
    with pytest.raises(BatchNotRetryableError):
        retry_batch(actor=owner, batch_id=cancelled.pk)


def test_a_record_without_its_text_is_not_retried(owner: Membership, product: Product) -> None:
    batch = _batch(owner, record(1))
    [row] = BatchRecord.objects.filter(batch=batch)
    mark_record_failed(row.pk, "OperationalError", attempt=4)
    BatchRecord.objects.filter(pk=row.pk).update(payload=None)  # past the retention window
    report = retry_batch(actor=owner, batch_id=batch.pk)
    assert (report.records, report.scoring) == (0, 0)
    row.refresh_from_db()
    assert row.outcome == "failed"
    batch.refresh_from_db()
    assert batch.status == "completed"


def test_operators_score_failed_communications_again(owner: Membership, product: Product) -> None:
    single = ingest(actor=owner, request=IngestRequest(**record(1))).communication  # type: ignore[arg-type]
    old = ingest(actor=owner, request=IngestRequest(**record(2))).communication  # type: ignore[arg-type]
    purged = ingest(actor=owner, request=IngestRequest(**record(3))).communication  # type: ignore[arg-type]
    batch = _batch(owner, record(4))
    staged = BatchRecord.objects.get(batch=batch)
    ingest_record(staged.pk)  # created, its scoring not run
    batched = Communication.objects.get(batch=batch)
    for communication in (single, old, purged, batched):
        mark_failed(communication.pk, "RuntimeError: model not loaded")
    Communication.objects.filter(pk=old.pk).update(updated_at=timezone.now() - timedelta(days=3))
    Communication.objects.filter(pk=purged.pk).update(text=None)
    clear_queue()

    dry = retry_failed_scoring(dry_run=True)
    assert dry == {owner.org.pk: 2}
    assert not ProcrastinateJob.objects.exists()

    recent = retry_failed_scoring(since=timezone.now() - timedelta(hours=24))
    assert recent == {owner.org.pk: 1}
    single.refresh_from_db()
    assert single.status == "pending"
    [job] = ProcrastinateJob.objects.all()
    assert job.args == {"communication_id": str(single.pk)} and job.priority == 100
    [event] = AuditEvent.objects.filter(action="scoring.retried")
    assert event.actor_kind == "system" and event.context == {"communications": 1}

    out = io.StringIO()
    call_command("retry_failed_scoring", "--org", owner.org.slug, stdout=out)
    assert out.getvalue().startswith("queued scoring for 1 communications in 1 organizations")
    # A batch's communication is retried with its batch, which keeps its counts right.
    assert "1 batches hold failed communications" in out.getvalue()
    purged.refresh_from_db()
    batched.refresh_from_db()
    assert purged.status == "failed"  # its text is gone: nothing to score
    assert batched.status == "failed"


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("clean_queue")
def test_a_job_that_keeps_killing_its_worker_is_given_up(
    owner: Membership, product: Product
) -> None:
    """A stalled job that already used its runs ends `failed`, and its record with it: the
    batch sweep then has nothing to queue again (ADR-0026's dead letter). Committed: the
    recovery reads the queue on the worker's own connection."""
    batch = _batch(owner, record(1), record(2))
    poison, ordinary = BatchRecord.objects.filter(batch=batch).order_by("position")
    ProcrastinateJob.objects.filter(args__record_id=str(poison.pk)).update(
        status="doing", attempts=tasks.MAX_RETRIES, queueing_lock=None
    )
    ProcrastinateJob.objects.filter(args__record_id=str(ordinary.pk)).update(
        status="doing", attempts=0, queueing_lock=None
    )

    report = recover_stalled_jobs(seconds=0)

    assert (report.given_up, report.retried) == (1, 1)
    poison.refresh_from_db()
    assert poison.outcome == "failed" and "the worker stopped" in poison.error
    assert poison.payload is not None  # still retryable by a person
    [given_up] = ProcrastinateJob.objects.filter(args__record_id=str(poison.pk))
    assert given_up.status == "failed"
    [retried] = ProcrastinateJob.objects.filter(args__record_id=str(ordinary.pk))
    assert retried.status == "todo" and retried.attempts == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("clean_queue")
def test_a_stalled_run_whose_successor_waits_gives_way_to_it() -> None:
    """A periodic task killed mid-run, whose next tick already waits under the same key:
    the stalled run cannot go back to the queue (the key's waiting job is unique), so it
    ends `failed`, its lock goes, and the waiting one can run. The jobs after it in the
    pass are still recovered."""
    queue.defer(queue.job(task="sweep_batches", queue="default", priority=20, key="tick", n=1))
    ProcrastinateJob.objects.filter(args={"n": 1}).update(status="doing")
    queue.defer(queue.job(task="sweep_batches", queue="default", priority=20, key="tick", n=2))
    queue.defer(queue.job(task="sweep_batches", queue="default", priority=20, key="other", n=3))
    ProcrastinateJob.objects.filter(args={"n": 3}).update(status="doing")

    report = recover_stalled_jobs(seconds=0)

    assert (report.superseded, report.retried, report.skipped) == (1, 1, 0)
    statuses = dict(ProcrastinateJob.objects.values_list("args__n", "status"))
    assert statuses == {1: "failed", 2: "todo", 3: "todo"}
    assert not ProcrastinateJob.objects.filter(status="doing", lock="tick").exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("clean_queue")
def test_the_jobs_of_a_live_worker_are_left_alone() -> None:
    """Only a worker silent past the threshold is taken for dead: the jobs of one that
    beat a moment ago keep running, and only the silent worker is pruned."""
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO procrastinate_workers (last_heartbeat) VALUES (now()), "
            "(now() - interval '5 minutes') RETURNING id"
        )
        live, silent = (row[0] for row in cursor.fetchall())
    for n, worker in ((1, live), (2, silent)):
        queue.defer(queue.job(task="sweep_batches", queue="default", priority=20, n=n))
        ProcrastinateJob.objects.filter(args={"n": n}).update(status="doing", worker_id=worker)

    report = recover_stalled_jobs(seconds=60)

    assert (report.retried, report.skipped) == (1, 0)
    statuses = dict(ProcrastinateJob.objects.values_list("args__n", "status"))
    assert statuses == {1: "doing", 2: "todo"}
    with connection.cursor() as cursor:
        cursor.execute("SELECT id FROM procrastinate_workers ORDER BY id")
        assert [row[0] for row in cursor.fetchall()] == [live]
        cursor.execute("DELETE FROM procrastinate_workers")


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("clean_queue")
@pytest.mark.parametrize(
    ("silent", "llm_recovered", "scoring_recovered"),
    [(61, False, True), (90, False, True), (151, True, True), (30, False, False)],
)
def test_an_llm_job_waits_out_the_llm_workers_shutdown_and_no_other_job_does(
    silent: int, llm_recovered: bool, scoring_recovered: bool
) -> None:
    """ADR-0036: a job on the `llm` queue is taken for dead only once its worker has been
    silent past the llm-worker's graceful shutdown (150 s), and its worker is not pruned
    before then; a `scoring` job keeps the minute (ADR-0026)."""
    thresholds = {"seconds": 60.0, "llm_seconds": 150.0}
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO procrastinate_workers (last_heartbeat)"
            " VALUES (now() - make_interval(secs => %s)) RETURNING id",
            [silent],
        )
        (worker,) = cursor.fetchone() or (None,)
    for n, job_queue in ((1, "llm"), (2, "scoring")):
        queue.defer(queue.job(task="sweep_batches", queue=job_queue, priority=20, n=n))
        ProcrastinateJob.objects.filter(args={"n": n}).update(status="doing", worker_id=worker)

    report = recover_stalled_jobs(**thresholds)

    statuses = dict(ProcrastinateJob.objects.values_list("args__n", "status"))
    assert statuses == {
        1: "todo" if llm_recovered else "doing",
        2: "todo" if scoring_recovered else "doing",
    }
    assert report.retried == llm_recovered + scoring_recovered
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM procrastinate_workers WHERE id = %s", [worker])
        (kept,) = cursor.fetchone() or (0,)
        cursor.execute("DELETE FROM procrastinate_workers")
    assert kept == (0 if silent > 150 else 1)  # pruned only past the longer threshold


def test_settling_what_an_abandoned_job_was_for(owner: Membership, product: Product) -> None:
    communication = ingest(actor=owner, request=IngestRequest(**record(1))).communication  # type: ignore[arg-type]
    scoring = Job(
        id=1,
        queue="scoring",
        lock=None,
        queueing_lock=None,
        task_name="score_communication",
        task_kwargs={"communication_id": str(communication.pk)},
        attempts=3,
    )
    tasks.settle_abandoned(scoring)
    communication.refresh_from_db()
    assert communication.status == "failed"
    assert communication.error == "the worker stopped while running it, 4 times"
    other = Job(
        id=2, queue="default", lock=None, queueing_lock=None, task_name="sweep_batches", attempts=3
    )
    tasks.settle_abandoned(other)  # nothing to settle for maintenance
    unknown = Job(
        id=3,
        queue="batches",
        lock=None,
        queueing_lock=None,
        task_name="ingest_batch_record",
        task_kwargs={"record_id": str(uuid.uuid4())},
        attempts=3,
    )
    tasks.settle_abandoned(unknown)  # a record that is gone: nothing happens


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("clean_queue")
def test_a_stalled_shadow_job_is_retried_or_given_up_and_settles_nothing(
    owner: Membership, product: Product, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A shadow job (ADR-0032) that stalled runs again; one that used its runs is given up
    and settles nothing: its call stays scored, and nothing waits for it."""
    from intentguard.catalog.models import Campaign
    from intentguard.decisions.services import process_communication
    from support.shadow import model_cache, shadow_jobs, shadowed_candidate

    model_cache(monkeypatch, tmp_path)  # and the built-ins' rows, which the flush dropped
    shadowed_candidate(owner, Campaign.objects.get(product=product, is_default=True), tmp_path)
    calls = [ingest(actor=owner, request=IngestRequest(**record(n))).communication for n in (1, 2)]  # type: ignore[arg-type]
    for call in calls:
        assert process_communication(call.pk).status == "scored"
    poison, ordinary = (shadow_jobs([call.pk]).get() for call in calls)
    ProcrastinateJob.objects.filter(pk=poison.id).update(
        status="doing", attempts=tasks.MAX_RETRIES, queueing_lock=None
    )
    ProcrastinateJob.objects.filter(pk=ordinary.id).update(
        status="doing", attempts=0, queueing_lock=None
    )

    report = recover_stalled_jobs(seconds=0)

    assert (report.given_up, report.retried) == (1, 1)
    assert ProcrastinateJob.objects.get(pk=poison.id).status == "failed"
    assert ProcrastinateJob.objects.get(pk=ordinary.id).status == "todo"
    assert set(
        Communication.objects.filter(pk__in=[c.pk for c in calls]).values_list("status", "error")
    ) == {("scored", "")}

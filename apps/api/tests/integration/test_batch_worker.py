"""Batches through the real worker (ADR-0025): the record jobs, the scoring jobs and
the finisher hooks as Procrastinate runs them, in priority order."""

from __future__ import annotations

import json
import time
from typing import Any

import pytest
from django.db import connection
from procrastinate.contrib.django import app
from procrastinate.contrib.django.django_connector import DjangoConnector
from procrastinate.contrib.django.models import ProcrastinateJob

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.communications.models import BatchStatus, Communication
from intentguard.communications.services import (
    BatchDefaults,
    IngestRequest,
    create_batch,
    ingest,
    ingestion,
)
from intentguard.domain.batch_files import RecordFields
from intentguard.orgs.models import Membership
from intentguard.worker import tasks
from support.batches import outcomes, record
from support.worker import clear_queue


def _run_worker_one_job_at_a_time() -> None:
    connector = app.connector
    assert isinstance(connector, DjangoConnector)
    with app.replace_connector(connector.get_worker_connector()):
        app.run_worker(
            wait=False, install_signal_handlers=False, listen_notify=False, concurrency=1
        )


def _started_tasks() -> list[tuple[str, dict[str, str]]]:
    """The jobs the worker started, in the order it started them."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT j.task_name, j.args
              FROM procrastinate_events e JOIN procrastinate_jobs j ON j.id = e.job_id
             WHERE e.type = 'started'
             ORDER BY e.at, e.id
            """
        )
        # Django reads jsonb as text on a raw cursor.
        return [(name, json.loads(args)) for name, args in cursor.fetchall()]


@pytest.mark.django_db(transaction=True)
def test_a_batch_runs_through_the_worker_behind_single_uploads(
    owner: Membership, product: Product
) -> None:
    clear_queue()
    batch = create_batch(
        actor=owner,
        defaults=BatchDefaults(),
        records=[RecordFields.model_validate(record(n)) for n in (1, 2, 3)],
        finalize=True,
    )
    single = ingest(actor=owner, request=IngestRequest(**record(50))).communication  # type: ignore[arg-type]

    _run_worker_one_job_at_a_time()

    # Periodic maintenance may run in between (it outranks batch ingestion): set aside.
    started = [
        job for job in _started_tasks() if job[0] in ("ingest_batch_record", "score_communication")
    ]
    # The single upload was queued last and ran first.
    assert started[0] == ("score_communication", {"communication_id": str(single.pk)})
    names = [name for name, _ in started]
    assert names.count("ingest_batch_record") == 3 and names.count("score_communication") == 4
    # A batch's scoring outranks its remaining ingestion: the first record's scoring
    # runs before the second record is ingested.
    assert names[1:4] == ["ingest_batch_record", "score_communication", "ingest_batch_record"]
    batch.refresh_from_db()
    assert batch.status == BatchStatus.COMPLETED
    assert outcomes(batch)["created"] == 3
    assert Communication.objects.filter(batch=batch, status="scored").count() == 3
    assert AuditEvent.objects.filter(action="batch.completed", subject_id=batch.pk).exists()


def test_the_record_task_and_the_sweep_are_registered() -> None:
    ingest_task = app.tasks["ingest_batch_record"]
    assert ingest_task.queue == "batches" and ingest_task.retry_strategy is not None
    sweep = app.tasks["sweep_batches"]
    assert sweep.lock == "sweep_batches" and sweep.queueing_lock == "sweep_batches"
    periodic = {
        entry.task.name: entry.cron for entry in app.periodic_registry.periodic_tasks.values()
    }
    assert periodic["sweep_batches"] == "* * * * *"
    assert tasks.ingest_batch_record.name == "ingest_batch_record"


@pytest.mark.django_db(transaction=True)
def test_a_batch_completes_through_concurrent_workers(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Four jobs at a time, as in the stack. The first record's transaction stays open
    half a second after its scoring job is queued, while the other slots work through
    the rest: the job commits with the communication, so no slot picks it up before the
    row it scores exists, and no job runs twice."""
    clear_queue()
    batch = create_batch(
        actor=owner,
        defaults=BatchDefaults(),
        records=[RecordFields.model_validate(record(n)) for n in range(1, 41)],
        finalize=True,
    )
    audited = ingestion._record_ingested
    held: list[str] = []

    def audit_slowly(actor: Any, communication: Communication) -> None:
        audited(actor, communication)
        if not held:  # the first record only: the others overtake it
            held.append(str(communication.pk))
            time.sleep(0.5)  # still inside the record's transaction

    monkeypatch.setattr(ingestion, "_record_ingested", audit_slowly)

    connector = app.connector
    assert isinstance(connector, DjangoConnector)
    with app.replace_connector(connector.get_worker_connector()):
        # Without `wait`, a worker stops once nothing is queued: the held record's scoring
        # job, queued when it commits, may come after that, for a second run.
        for _ in range(3):
            app.run_worker(
                wait=False, install_signal_handlers=False, listen_notify=False, concurrency=4
            )
            if not ProcrastinateJob.objects.filter(status="todo").exists():
                break

    batch.refresh_from_db()
    assert batch.status == BatchStatus.COMPLETED, outcomes(batch)
    assert outcomes(batch)["created"] == 40
    assert Communication.objects.filter(batch=batch, status="scored").count() == 40
    with connection.cursor() as cursor:
        # A finished run counts as an attempt: every job ran exactly once.
        cursor.execute(
            "SELECT count(*) FROM procrastinate_jobs WHERE status <> 'succeeded' OR attempts <> 1"
        )
        assert cursor.fetchone() == (0,)

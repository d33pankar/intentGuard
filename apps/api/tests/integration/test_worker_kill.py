"""EC2b of Phase 3: a worker killed mid-batch loses no records after restart
(10-phase-3-plan.md, ADR-0026). A real worker process runs the batch at concurrency 4
and is killed with SIGKILL in the middle of it; its running jobs are recovered as
stalled, another worker finishes, and every record has exactly one outcome and every
communication exactly one assessment and one decision version."""

from __future__ import annotations

from pathlib import Path

import pytest
from django.db.models import Count
from procrastinate.contrib.django.models import ProcrastinateJob

from intentguard.catalog.models import Product
from intentguard.communications.models import (
    Assessment,
    BatchRecord,
    BatchStatus,
    Communication,
)
from intentguard.communications.services import BatchDefaults, create_batch
from intentguard.decisions.models import Decision
from intentguard.domain.batch_files import RecordFields
from intentguard.orgs.models import Membership
from support.batches import outcomes, record
from support.subprocess_worker import (
    drain_queue,
    recover_stalled_jobs,
    wait_until,
    worker_process,
)

SIZE = 80


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("clean_queue")
def test_a_worker_killed_mid_batch_loses_no_records(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    batch = create_batch(
        actor=owner,
        defaults=BatchDefaults(),
        records=[RecordFields.model_validate(record(n)) for n in range(1, SIZE + 1)],
        finalize=True,
    )

    def settled() -> int:
        return SIZE - outcomes(batch)["pending"]

    with worker_process(tmp_path) as worker:
        wait_until(lambda: settled() >= 15, timeout=90, what="the worker to settle records")
        worker.kill()  # SIGKILL: no shutdown, transactions cut off mid-flight
        worker.wait(timeout=30)

    running = ProcrastinateJob.objects.filter(status="doing").count()
    assert running >= 1, "the worker was killed with no job running; nothing was tested"
    assert settled() < SIZE

    # Its heartbeat has stopped: the stalled jobs run again (a minute later, in the stack).
    report = recover_stalled_jobs(seconds=0)
    # A periodic job running at the kill whose next tick already waits under its
    # queueing lock (the minutely batch sweep) is superseded rather than retried.
    assert report.retried + report.superseded == running and report.skipped == 0
    assert not ProcrastinateJob.objects.filter(status="doing").exists()

    drain_queue()

    batch.refresh_from_db()
    assert batch.status == BatchStatus.COMPLETED, outcomes(batch)
    assert outcomes(batch)["created"] == SIZE
    communications = Communication.objects.filter(batch=batch)
    assert communications.count() == SIZE
    assert communications.filter(status="scored").count() == SIZE
    # Exactly once: one creator per communication, one assessment and one engine
    # decision version per communication, whatever the kill interrupted.
    assert BatchRecord.objects.filter(batch=batch, outcome="created").count() == SIZE
    per_communication = (
        Assessment.objects.filter(communication__batch=batch)
        .values("communication")
        .annotate(n=Count("id"))
    )
    assert {row["n"] for row in per_communication} == {1}
    assert Decision.objects.filter(customer__communications__batch=batch).count() == SIZE

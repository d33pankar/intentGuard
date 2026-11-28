"""A worker's database connections are cut mid-batch (a failover, a restart, an idle
timeout killing them). The jobs that were using them fail and are retried. Then either
the pool replaces the connections and the same worker goes on, or the worker stops on
the database error, as a container would see it, and the next worker recovers what it
held. Both happen, depending on which connection meets the cut first; either way the
batch completes exactly once (10-phase-3-plan.md 3.2, ADR-0026)."""

from __future__ import annotations

from pathlib import Path

import pytest
from django.db import connection
from django.db.models import Count

from intentguard.catalog.models import Product
from intentguard.communications.models import Assessment, BatchStatus, Communication
from intentguard.communications.services import BatchDefaults, create_batch
from intentguard.domain.batch_files import RecordFields
from intentguard.orgs.models import Membership
from support.batches import outcomes, record
from support.subprocess_worker import (
    WORKER_APPLICATION_NAME,
    drain_queue,
    recover_stalled_jobs,
    wait_until,
    worker_process,
)

SIZE = 60


def _cut_worker_connections() -> int:
    """Cut the worker's connections to the test database, as a failover would; the
    test's own stay (the pool would hand out the dead ones afterwards)."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity "
            "WHERE datname = current_database() AND application_name = %s",
            [WORKER_APPLICATION_NAME],
        )
        row = cursor.fetchone()
    return int(row[0]) if row else 0


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("clean_queue")
def test_cut_connections_mid_batch_lose_nothing_and_do_nothing_twice(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    batch = create_batch(
        actor=owner,
        defaults=BatchDefaults(),
        records=[RecordFields.model_validate(record(n)) for n in range(1, SIZE + 1)],
        finalize=True,
    )

    with worker_process(tmp_path) as worker:
        wait_until(
            lambda: SIZE - outcomes(batch)["pending"] >= 10,
            timeout=90,
            what="the worker to settle records",
        )
        assert _cut_worker_connections() >= 1

        def finished() -> bool:
            batch.refresh_from_db()
            return batch.status == BatchStatus.COMPLETED or worker.poll() is not None

        wait_until(finished, timeout=180, what="the worker to finish or stop")
        stopped = worker.poll() is not None

    if stopped:  # its container restarts it: what it held is recovered and finished
        recover_stalled_jobs(seconds=0)
        drain_queue()
        batch.refresh_from_db()
    assert batch.status == BatchStatus.COMPLETED, (outcomes(batch), stopped)
    assert outcomes(batch)["created"] == SIZE
    communications = Communication.objects.filter(batch=batch)
    assert communications.filter(status="scored").count() == SIZE
    per_communication = (
        Assessment.objects.filter(communication__batch=batch)
        .values("communication")
        .annotate(n=Count("id"))
    )
    assert {row["n"] for row in per_communication} == {1}

"""Deferring jobs in the caller's transaction, wherever the caller runs (ADR-0003, ADR-0025).

The task port: services queue their jobs here, never through Procrastinate's app.
`manage.py procrastinate worker` swaps the app's connector for a pooled psycopg one
while the worker runs, so a job deferred through the app from inside a task commits
at once, on a connection of its own, before the transaction that needs it commits or
even when it rolls back. A batch record's job runs `ingest` in the worker, and its
scoring job could then run before the communication existed. Jobs deferred here go
through Django's own connection, so they commit or roll back with the caller's
transaction, in the API and in the worker alike.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import structlog
from django.db import connection, transaction
from procrastinate import exceptions
from procrastinate.contrib.django.django_connector import DjangoConnector
from procrastinate.jobs import Job, JobDeferrer
from procrastinate.manager import JobManager

AlreadyQueued = exceptions.AlreadyEnqueued

log = structlog.get_logger(__name__)
_manager = JobManager(DjangoConnector())


def job(
    *,
    task: str,
    queue: str,
    priority: int,
    key: str | None = None,
    **arguments: Any,
) -> Job:
    """A job for `task`. `key`, when given, is both its lock (two runs never overlap)
    and its queueing lock (one waiting job per key)."""
    return Job(
        id=None,
        queue=queue,
        task_name=task,
        priority=priority,
        lock=key,
        queueing_lock=key,
        task_kwargs=arguments,
    )


def defer(queued: Job) -> None:
    """Queue one job in the current transaction; `AlreadyQueued` when its key waits, in
    a savepoint of its own, so a caller may catch it and go on. Procrastinate's own
    deferrer, bound to Django's connection, logs it as an app-level defer would (ids
    only: a job's arguments are ids)."""
    with transaction.atomic():
        JobDeferrer(job_manager=_manager, job=queued).defer()


def defer_many(queued: Sequence[Job]) -> None:
    """Queue jobs in one statement, in the current transaction. One key already waiting
    refuses them all (`AlreadyQueued`): use `defer` where that may happen."""
    if queued:
        with transaction.atomic():
            _manager.batch_defer_jobs(jobs=list(queued))
        log.info("jobs_deferred", count=len(queued), task=queued[0].task_name)


def defer_unclaimed(queued: Sequence[Job], *, chunk: int = 500) -> list[Job]:
    """Queue jobs whose keys may already wait, in the current transaction: one statement per
    `chunk`, and a chunk that meets a waiting key job by job, each in a savepoint, so the
    waiting ones are kept. The jobs that were not queued, their key waiting already."""
    refused: list[Job] = []
    for start in range(0, len(queued), chunk):
        part = list(queued[start : start + chunk])
        try:
            defer_many(part)
        except AlreadyQueued:
            for one in part:
                try:
                    defer(one)
                except AlreadyQueued:
                    refused.append(one)
    return refused


def defer_missing(queued: Sequence[Job], *, chunk: int = 500) -> int:
    """`defer_unclaimed`, counting what was queued."""
    return len(queued) - len(defer_unclaimed(queued, chunk=chunk))


_DROP_WAITING = """
DELETE FROM procrastinate_jobs
 WHERE task_name = %s AND status = 'todo' AND args @> %s::jsonb
"""


def drop_waiting(task: str, **arguments: str) -> int:
    """Remove the jobs of `task` that wait (not one a worker has taken: that one finishes)
    and carry these arguments, in the current transaction; how many. A cancelled backfill's
    queued jobs go this way, so the keys they hold are free for the next one. The statement is
    one DELETE: a job a worker locks meanwhile is re-read after its transaction and kept."""
    with connection.cursor() as cursor:
        cursor.execute(_DROP_WAITING, [task, json.dumps(arguments)])
        return int(cursor.rowcount)


# ---- what the queue holds (the worker's metrics, slice 3.4) --------------------------------

_DEPTHS = """
SELECT queue_name, status::text, count(*)
  FROM procrastinate_jobs
 WHERE status IN ('todo', 'doing')
 GROUP BY queue_name, status
"""
# How long the oldest due job of each queue has waited: since it was deferred, or since
# the time a retry was scheduled for. A job without its `deferred` event still counts
# its queue (aged 0).
_OLDEST = """
SELECT j.queue_name, EXTRACT(EPOCH FROM now() - min(COALESCE(j.scheduled_at, e.at)))
  FROM procrastinate_jobs j
  LEFT JOIN procrastinate_events e ON e.job_id = j.id AND e.type = 'deferred'
 WHERE j.status = 'todo' AND (j.scheduled_at IS NULL OR j.scheduled_at <= now())
 GROUP BY j.queue_name
"""


def depths() -> list[tuple[str, str, int]]:
    """Jobs waiting or running, by queue and status."""
    with connection.cursor() as cursor:
        cursor.execute(_DEPTHS)
        return [(str(queue), str(status), int(count)) for queue, status, count in cursor.fetchall()]


def oldest_waiting() -> list[tuple[str, float]]:
    """Seconds the oldest due job of each queue has waited."""
    with connection.cursor() as cursor:
        cursor.execute(_OLDEST)
        return [(str(queue), float(age or 0)) for queue, age in cursor.fetchall()]

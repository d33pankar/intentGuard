"""The real Procrastinate worker, run once against the real queue table."""

from __future__ import annotations

from django.db import connection
from django.db.models.functions import Now
from procrastinate import RetryStrategy
from procrastinate.contrib.django import app
from procrastinate.contrib.django.django_connector import DjangoConnector
from procrastinate.contrib.django.models import ProcrastinateJob

from intentguard.worker import tasks


def clear_queue() -> None:
    """Queue tables are unmanaged, so jobs from transactional tests outlive the flush."""
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM procrastinate_jobs")


def run_worker_once(queues: tuple[str, ...] | None = None) -> None:
    """One pass of the real worker over `queues` (every queue when None)."""
    connector = app.connector
    assert isinstance(connector, DjangoConnector)
    with app.replace_connector(connector.get_worker_connector()):
        app.run_worker(
            queues=list(queues) if queues else None,
            wait=False,
            install_signal_handlers=False,
            listen_notify=False,
        )


def retry_budget() -> int:
    """How many times Procrastinate retries a failed scoring run, read off the task."""
    strategy = tasks.score_communication.retry_strategy
    assert isinstance(strategy, RetryStrategy) and strategy.max_attempts
    return strategy.max_attempts


def run_until_settled(job_id: int) -> str:
    """Run the worker until the job leaves `todo`, making each retry due at once; the
    status it settled in."""
    for _ in range(retry_budget() + 2):  # one run more than the budget, so a stray retry shows
        run_worker_once()
        job_status = str(ProcrastinateJob.objects.get(pk=job_id).status)
        if job_status != "todo":
            return job_status
        ProcrastinateJob.objects.filter(pk=job_id).update(scheduled_at=Now())
    raise AssertionError(f"job {job_id} was still queued after {retry_budget() + 2} runs")

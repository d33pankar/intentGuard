"""The worker's metrics (slice 3.4): queue depth and age, job durations and outcomes,
batch records by outcome, (slice 4.3) scored calls sent to review because the band
could not read their score, by outcome (the review reason's code), and (slice 4.4) shadow
scoring's jobs queued and runs ended, by task, queue, status and outcome, and (slice 4.8)
the waiting windows the cutoff sweep handled, by task and outcome, as OpenTelemetry
instruments.

They are no-ops until `config.telemetry.setup_telemetry` installs a meter provider
(`OTEL_ENABLED`), which exports them over OTLP to the observability overlay's Grafana.
No attribute names an organization, a customer or a file: a task's name, a queue's, a
status and an outcome only (the provider's views drop any other).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

import structlog
from django.db import connection
from opentelemetry import metrics
from opentelemetry.metrics import CallbackOptions, Meter, Observation
from procrastinate.exceptions import JobAborted

from intentguard.communications.models import RecordOutcome
from intentguard.communications.services import (
    BATCH_QUEUE,
    LLM_QUEUE,
    SCORING_QUEUE,
    SCORING_TASK,
    SHADOW_QUEUE,
    SHADOW_TASK,
)
from intentguard.communications.services.shadow import RUN_OUTCOMES
from intentguard.core import queue
from intentguard.decisions.services import CLOSE_OUTCOMES, REVIEW_REASONS, CloseReport

log = structlog.get_logger(__name__)

# Every queue a worker serves, so each gauge reports 0 when its queue is empty ("default":
# the periodic tasks'; LLM_QUEUE: the llm-worker's, ADR-0036).
QUEUES = (BATCH_QUEUE, SCORING_QUEUE, SHADOW_QUEUE, LLM_QUEUE, "default")
CLOSE_WINDOWS = "close_windows"  # the cutoff sweep's task (`worker.tasks`, which imports this)
STATUSES = ("todo", "doing")
DURATION_BUCKETS = [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 300]
SUCCEEDED = "succeeded"
FAILED = "failed"
ABORTED = "aborted"  # cancelled by a stopping worker, or aborted: it runs again
OUTCOMES = (SUCCEEDED, FAILED, ABORTED)
RECORD_OUTCOMES = tuple(str(o) for o in RecordOutcome if o != RecordOutcome.PENDING)
# Shadow scoring (ADR-0032), as (task, status, outcome): the scoring task queues shadow
# jobs or fails to; a shadow job's run ends with what it did, or fails and is retried or
# given up; the stalled-job recovery abandons one that kept killing its worker.
SHADOW_DEFERRED = "deferred"
SHADOW_DEFER_FAILED = "defer_failed"
SHADOW_RETRYING = "retrying"
SHADOW_GAVE_UP = "gave_up"
SHADOW_ABANDONED = "abandoned"
SHADOW_SERIES: tuple[tuple[str, str, str], ...] = (
    (SCORING_TASK, SUCCEEDED, SHADOW_DEFERRED),
    (SCORING_TASK, FAILED, SHADOW_DEFER_FAILED),
    *((SHADOW_TASK, SUCCEEDED, outcome) for outcome in RUN_OUTCOMES),
    (SHADOW_TASK, FAILED, SHADOW_RETRYING),
    (SHADOW_TASK, FAILED, SHADOW_GAVE_UP),
    ("retry_stalled_jobs", FAILED, SHADOW_ABANDONED),
)


class WorkerMetrics:
    """The instruments, on `meter`: the worker's own, or a test's."""

    def __init__(self, meter: Meter) -> None:
        self._meter = meter
        self.job_duration = meter.create_histogram(
            "intentguard.job.duration",
            unit="s",
            description="How long a job ran, by task and outcome",
            # OpenTelemetry's default buckets suit milliseconds; jobs take 5 ms to minutes.
            explicit_bucket_boundaries_advisory=DURATION_BUCKETS,
        )
        self.job_outcomes = meter.create_counter(
            "intentguard.job.outcomes",
            unit="{job}",
            description="Job runs that ended, by task and outcome",
        )
        self.batch_records = meter.create_counter(
            "intentguard.batch.records",
            unit="{record}",
            description="Batch records their job settled, by outcome",
        )
        self.shadow_outcomes = meter.create_counter(
            "intentguard.shadow.outcomes",
            unit="{job}",
            description=(
                "Shadow scoring (ADR-0032): jobs the scoring task queued, and shadow runs "
                "that ended, by task, queue, status and outcome"
            ),
        )
        self.windows_closed = meter.create_counter(
            "intentguard.windows.closed",
            unit="{item}",
            description=(
                "What the cutoff sweep handled (ADR-0035, slice 4.8), by task and outcome. "
                "Waiting windows: decided, no_input (decided with no assessment: a review), "
                "skipped (decided or merged meanwhile). Communications: adopted (the backstop "
                "gave its window, which nothing would decide, its wait), guard_retried (its "
                "opt-out guard ran again: a stop decided, or none found). failed counts "
                "either, left for the next run"
            ),
        )
        self.review_reasons = meter.create_counter(
            "intentguard.scoring.review_reasons",
            unit="{decision}",
            description=(
                "Scored calls sent to review because the band could not read their score, "
                "by task and outcome (the code: calibration_missing, "
                "calibration_missing_for_style)"
            ),
        )

    async def job_middleware(
        self, call_next: Callable[[], Awaitable[Any]], context: Any, worker: Any
    ) -> Any:
        """Procrastinate worker middleware: each job's run, timed, with its outcome: a run
        that raised failed (whether or not it is retried), one a stopping worker cancelled
        or that was aborted is `aborted`."""
        task = str(context.job.task_name)
        started = time.perf_counter()
        outcome = FAILED
        try:
            result = await call_next()
            outcome = SUCCEEDED
            return result
        except asyncio.CancelledError, JobAborted:
            outcome = ABORTED
            raise
        finally:
            attributes = {"task": task, "outcome": outcome}
            self.job_duration.record(time.perf_counter() - started, attributes)
            self.job_outcomes.add(1, attributes)

    def record_batch_record(self, outcome: str | None) -> None:
        """A plain string, not the outcome's enum member: the SDK keeps an enum value and
        an equal string as two data points, both exported with the same labels, and
        Prometheus keeps one of them (the seeded 0)."""
        if outcome is not None:
            self.batch_records.add(1, {"outcome": str(outcome)})

    def record_review_reason(self, task: str, reason: str) -> None:
        """A scored call the band could not read, sent to review: its code is the outcome
        (never an organization, a model or a call)."""
        if reason:
            self.review_reasons.add(1, {"task": task, "outcome": reason})

    def record_windows_closed(self, task: str, report: CloseReport) -> None:
        """A sweep's windows by outcome: never an organization, a customer or a window."""
        for outcome in CLOSE_OUTCOMES:
            if count := getattr(report, outcome):
                self.windows_closed.add(count, {"task": task, "outcome": outcome})

    def record_shadow(self, task: str, status: str, outcome: str, count: int = 1) -> None:
        """Shadow work by what it did: never an organization, a model or a call."""
        if count:
            attributes = {"task": task, "queue": SHADOW_QUEUE, "status": status, "outcome": outcome}
            self.shadow_outcomes.add(count, attributes)

    def seed(self, tasks: Iterable[str]) -> None:
        """Every counter series at 0 from the start. Prometheus sees a series from its
        first sample, so `rate()` never counts the jump from nothing: without the 0, a
        worker's first failure of a kind would not show."""
        for task in tasks:
            for outcome in OUTCOMES:
                self.job_outcomes.add(0, {"task": task, "outcome": outcome})
        for outcome in RECORD_OUTCOMES:
            self.batch_records.add(0, {"outcome": outcome})
        for reason in REVIEW_REASONS:  # only the scoring task decides
            self.review_reasons.add(0, {"task": SCORING_TASK, "outcome": reason})
        for outcome in CLOSE_OUTCOMES:
            self.windows_closed.add(0, {"task": CLOSE_WINDOWS, "outcome": outcome})
        for task, status, outcome in SHADOW_SERIES:
            attributes = {"task": task, "queue": SHADOW_QUEUE, "status": status, "outcome": outcome}
            self.shadow_outcomes.add(0, attributes)

    def watch_queue(self) -> None:
        """The queue's gauges, read when the metrics are exported: jobs waiting or running
        by queue and status, and the age of each queue's oldest due job."""
        self._meter.create_observable_gauge(
            "intentguard.jobs",
            callbacks=[_depths],
            unit="{job}",
            description="Jobs waiting (todo) or running (doing), by queue",
        )
        self._meter.create_observable_gauge(
            "intentguard.jobs.oldest_age",
            callbacks=[_oldest],
            unit="s",
            description="How long the oldest due job of each queue has waited",
        )


def _depths(options: CallbackOptions) -> Iterable[Observation]:
    """Every known queue and status, 0 when empty: a series that stops being reported
    keeps its last value for minutes in Prometheus, so an emptied queue would look full.
    A failed read reports nothing, never zeros: an outage must not look like a quiet
    queue."""
    rows = _read(queue.depths)
    if rows is None:
        return []
    counts = {(name, status): count for name, status, count in rows}
    keys = {(name, status) for name in QUEUES for status in STATUSES} | set(counts)
    return [
        Observation(counts.get((name, status), 0), {"queue": name, "status": status})
        for name, status in sorted(keys)
    ]


def _oldest(options: CallbackOptions) -> Iterable[Observation]:
    rows = _read(queue.oldest_waiting)
    if rows is None:
        return []
    ages = dict(rows)
    return [
        Observation(ages.get(name, 0.0), {"queue": name})
        for name in sorted(set(QUEUES) | set(ages))
    ]


def _read[T](read: Callable[[], list[T]]) -> list[T] | None:
    """A read on the exporter's thread, its connection given back after (inside a test's
    transaction it stays). None when it failed, logged by type: the exporter would log
    the database's message."""
    try:
        return read()
    except Exception as exc:
        log.warning("queue_metrics_unread", error_type=type(exc).__name__)
        return None
    finally:
        if not connection.in_atomic_block:
            connection.close()


worker_metrics = WorkerMetrics(metrics.get_meter("intentguard.worker"))

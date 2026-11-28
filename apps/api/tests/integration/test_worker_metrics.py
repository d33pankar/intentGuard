"""The worker's metrics (slice 3.4): what each instrument records, that a failed read never
looks like an empty queue, and that no attribute names an organization, a customer or a
file."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from django.db import connection
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from procrastinate.exceptions import JobAborted

from intentguard.catalog.models import Product
from intentguard.communications.models import BatchRecord, RecordOutcome
from intentguard.communications.services import BatchDefaults, create_batch
from intentguard.config import telemetry
from intentguard.core import queue
from intentguard.decisions.services import CloseReport
from intentguard.domain.batch_files import RecordFields
from intentguard.orgs.models import Membership
from intentguard.worker import metrics as worker_metrics_module
from intentguard.worker import tasks
from intentguard.worker.metrics import (
    DURATION_BUCKETS,
    RECORD_OUTCOMES,
    SHADOW_SERIES,
    WorkerMetrics,
)
from support.batches import record
from support.worker import clear_queue

ALLOWED_ATTRIBUTES = {"task", "outcome", "queue", "status"}
CONTEXT = SimpleNamespace(job=SimpleNamespace(task_name="score_communication"))


def _instruments() -> tuple[WorkerMetrics, InMemoryMetricReader]:
    reader = InMemoryMetricReader()
    return WorkerMetrics(MeterProvider(metric_readers=[reader]).get_meter("test")), reader


def _points(reader: InMemoryMetricReader) -> dict[str, list[Any]]:
    found: dict[str, list[Any]] = {}
    data = reader.get_metrics_data()
    if data is None:
        return found
    for resource in data.resource_metrics:
        for scope in resource.scope_metrics:
            for metric in scope.metrics:
                found[metric.name] = list(metric.data.data_points)
    return found


def _outcomes(points: dict[str, list[Any]]) -> dict[tuple[str, str], int]:
    return {
        (p.attributes["task"], p.attributes["outcome"]): p.value
        for p in points.get("intentguard.job.outcomes", [])
    }


def test_each_job_is_timed_with_its_outcome() -> None:
    instruments, reader = _instruments()

    async def done() -> str:
        return "done"

    async def broken() -> str:
        raise RuntimeError("a failing run")

    assert asyncio.run(instruments.job_middleware(done, CONTEXT, None)) == "done"
    with pytest.raises(RuntimeError):
        asyncio.run(instruments.job_middleware(broken, CONTEXT, None))
    instruments.record_batch_record("created")
    instruments.record_batch_record(None)  # nothing to settle: not counted

    points = _points(reader)
    assert _outcomes(points) == {
        ("score_communication", "succeeded"): 1,
        ("score_communication", "failed"): 1,
    }
    durations = points["intentguard.job.duration"]
    assert [p.count for p in durations] == [1, 1]
    assert list(durations[0].explicit_bounds) == DURATION_BUCKETS
    assert [(p.attributes, p.value) for p in points["intentguard.batch.records"]] == [
        ({"outcome": "created"}, 1)
    ]
    for name, found in points.items():
        assert all(set(p.attributes) <= ALLOWED_ATTRIBUTES for p in found), name


@pytest.mark.parametrize("stop", [asyncio.CancelledError, JobAborted])
def test_a_cancelled_or_aborted_run_is_neither_a_success_nor_a_failure(
    stop: type[BaseException],
) -> None:
    """A stopping worker cancels its async jobs and an abort ends one: they run again,
    so neither is counted a failure."""
    instruments, reader = _instruments()

    async def stopped() -> None:
        raise stop

    with pytest.raises(stop):
        asyncio.run(instruments.job_middleware(stopped, CONTEXT, None))

    assert _outcomes(_points(reader)) == {("score_communication", "aborted"): 1}


def test_counters_start_at_zero_for_every_task_and_outcome() -> None:
    """Prometheus sees a series from its first sample: seeded at 0, a worker's first
    failure shows in `rate()` instead of being the series' starting value."""
    instruments, reader = _instruments()

    instruments.seed(["score_communication", "ingest_batch_record"])

    outcomes = _outcomes(_points(reader))
    assert set(outcomes) == {
        (task, outcome)
        for task in ("score_communication", "ingest_batch_record")
        for outcome in ("succeeded", "failed", "aborted")
    }
    assert set(outcomes.values()) == {0}
    records = {
        p.attributes["outcome"]: p.value for p in _points(reader)["intentguard.batch.records"]
    }
    assert set(records) == set(RECORD_OUTCOMES) and "pending" not in records
    shadows = _points(reader)["intentguard.shadow.outcomes"]
    assert {tuple(sorted(p.attributes.items())) for p in shadows} == {
        (("outcome", outcome), ("queue", "shadow"), ("status", status), ("task", task))
        for task, status, outcome in SHADOW_SERIES
    }
    assert {p.value for p in shadows} == {0}
    assert all(set(p.attributes) <= ALLOWED_ATTRIBUTES for p in shadows)


def test_an_outcome_counts_on_its_seeded_series() -> None:
    """Seeded with plain strings, counted with the outcome's enum member: one series per
    outcome, or Prometheus would keep the seeded 0 (the stack showed it)."""
    instruments, reader = _instruments()
    instruments.seed([])

    instruments.record_batch_record(RecordOutcome.CREATED)

    created = [
        (dict(p.attributes), p.value)
        for p in _points(reader)["intentguard.batch.records"]
        if p.attributes["outcome"] == "created"
    ]
    assert created == [({"outcome": "created"}, 1)]
    assert all(type(value) is str for value in created[0][0].values())


@pytest.mark.django_db
def test_the_queue_gauges_read_depth_and_age(owner: Membership, product: Product) -> None:
    clear_queue()
    create_batch(
        actor=owner,
        defaults=BatchDefaults(),
        records=[RecordFields.model_validate(record(n)) for n in (1, 2)],
        finalize=True,
    )
    with connection.cursor() as cursor:  # deferred half a minute before the read
        cursor.execute(
            "UPDATE procrastinate_events SET at = now() - interval '30 seconds' "
            "WHERE type = 'deferred'"
        )
    instruments, reader = _instruments()
    instruments.watch_queue()

    points = _points(reader)

    depths = {
        (p.attributes["queue"], p.attributes["status"]): p.value for p in points["intentguard.jobs"]
    }
    # Every known queue and status is reported, 0 when empty, so an emptied queue reads
    # 0 at once instead of its last value.
    assert depths == {
        ("batches", "todo"): 2,
        ("batches", "doing"): 0,
        ("scoring", "todo"): 0,
        ("scoring", "doing"): 0,
        ("shadow", "todo"): 0,
        ("shadow", "doing"): 0,
        ("llm", "todo"): 0,
        ("llm", "doing"): 0,
        ("default", "todo"): 0,
        ("default", "doing"): 0,
    }
    ages = {p.attributes["queue"]: p.value for p in points["intentguard.jobs.oldest_age"]}
    assert set(ages) == {"batches", "scoring", "shadow", "llm", "default"}
    assert 29 <= ages["batches"] <= 60
    assert ages["scoring"] == ages["shadow"] == ages["llm"] == ages["default"] == 0


@pytest.mark.django_db
def test_a_failed_read_reports_nothing_rather_than_an_empty_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def down() -> list[Any]:
        raise RuntimeError("the database is away")

    monkeypatch.setattr(queue, "depths", down)
    monkeypatch.setattr(queue, "oldest_waiting", down)
    instruments, reader = _instruments()
    instruments.watch_queue()

    points = _points(reader)

    assert not points.get("intentguard.jobs") and not points.get("intentguard.jobs.oldest_age")


@pytest.mark.django_db
def test_the_ingest_job_counts_its_record_outcome(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    instruments, reader = _instruments()
    monkeypatch.setattr(tasks, "worker_metrics", instruments)
    batch = create_batch(
        actor=owner,
        defaults=BatchDefaults(),
        records=[RecordFields.model_validate(record(1))],
        finalize=True,
    )
    [row] = BatchRecord.objects.filter(batch=batch)
    context = SimpleNamespace(job=SimpleNamespace(id=5, attempts=0, queue="batches"))

    tasks.ingest_batch_record(context, str(row.pk))  # type: ignore[arg-type]

    assert [(p.attributes, p.value) for p in _points(reader)["intentguard.batch.records"]] == [
        ({"outcome": "created"}, 1)
    ]


def test_the_meter_provider_keeps_our_instruments_and_allowed_attributes_only() -> None:
    """Any other instrument (an instrumentation library's) is dropped, and an attribute
    outside the allow-list never leaves the process."""
    reader = InMemoryMetricReader()
    provider = telemetry.meter_provider(reader)
    ours = provider.get_meter("intentguard.worker").create_counter("intentguard.job.outcomes")
    theirs = provider.get_meter("library").create_counter("http.server.requests")
    ours.add(1, {"task": "t", "outcome": "succeeded", "org_id": "o-1", "file": "call.txt"})
    theirs.add(1, {"url": "/x"})

    points = _points(reader)

    assert set(points) == {"intentguard.job.outcomes"}
    assert [p.attributes for p in points["intentguard.job.outcomes"]] == [
        {"task": "t", "outcome": "succeeded"}
    ]


def test_the_worker_command_adds_the_timing_middleware_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from procrastinate.contrib.django import app

    from intentguard.cli.management.commands import scoring_worker

    instruments, reader = _instruments()
    monkeypatch.setattr(scoring_worker, "worker_metrics", instruments)
    monkeypatch.setattr(instruments, "watch_queue", lambda: None)
    monkeypatch.setitem(app.worker_defaults, "worker_middleware", [])

    scoring_worker.prepare_worker()
    scoring_worker.prepare_worker()

    assert app.worker_defaults["worker_middleware"] == [instruments.job_middleware]
    assert ("ingest_batch_record", "failed") in _outcomes(_points(reader))  # seeded
    assert worker_metrics_module.worker_metrics is not instruments


def test_every_task_runs_in_one_of_the_two_workers_and_shadow_jobs_apart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stack runs the decision path's worker on every queue but `shadow`, and shadow
    jobs in a worker of their own (ADR-0032): each task's queue is one of theirs, a
    misspelt queue is refused, and only the worker of the periodic tasks' queue reads
    the queue's gauges."""
    from django.core.management.base import CommandError
    from procrastinate.contrib.django import app

    from intentguard.cli.management.commands import scoring_worker

    assert {task.queue for task in app.tasks.values()} <= set(scoring_worker.KNOWN_QUEUES)
    assert app.tasks["shadow_score"].queue == "shadow"
    assert "shadow" not in tasks.MAIN_QUEUES and tasks.SHADOW_QUEUES == ("shadow",)
    assert scoring_worker.worker_queues(",".join(tasks.MAIN_QUEUES)) == tasks.MAIN_QUEUES
    assert scoring_worker.worker_queues(" shadow ") == ("shadow",)
    with pytest.raises(CommandError, match="unknown queues"):
        scoring_worker.worker_queues("scoring,shadows")
    with pytest.raises(CommandError):
        scoring_worker.worker_queues(",")

    watched: list[bool] = []
    instruments, _ = _instruments()
    monkeypatch.setattr(scoring_worker, "worker_metrics", instruments)
    monkeypatch.setattr(instruments, "watch_queue", lambda: watched.append(True))
    monkeypatch.setitem(app.worker_defaults, "worker_middleware", [])
    scoring_worker.prepare_worker(("shadow",))
    assert watched == []
    scoring_worker.prepare_worker(tasks.MAIN_QUEUES)
    assert watched == [True]


def test_a_misspelt_queue_is_refused_before_anything_warms(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A typo in `--queues` must not cost a warm-up (the zero-shot model's download
    included) before it is refused."""
    from django.core.management import call_command
    from django.core.management.base import CommandError

    from intentguard.scoring import registry

    def warm(*_: object) -> dict[str, str | None]:
        raise AssertionError("the scorers warmed before the queues were checked")

    monkeypatch.setattr(registry, "warm", warm)
    with pytest.raises(CommandError, match="unknown queues"):
        call_command("scoring_worker", "--queues", "scoring,shadows")


def test_the_cutoff_sweep_counts_its_windows_by_outcome() -> None:
    """Slice 4.8: every outcome seeded at 0, a run's counts added on their series, and
    nothing but the task and the outcome on them."""
    instruments, reader = _instruments()
    instruments.seed([])
    instruments.record_windows_closed("close_windows", CloseReport(decided=2, no_input=1))

    points = _points(reader)["intentguard.windows.closed"]
    counts = {(p.attributes["task"], p.attributes["outcome"]): p.value for p in points}
    assert counts == {
        ("close_windows", "decided"): 2,
        ("close_windows", "no_input"): 1,
        ("close_windows", "skipped"): 0,
        ("close_windows", "failed"): 0,
        ("close_windows", "adopted"): 0,
        ("close_windows", "guard_retried"): 0,
    }
    assert all(set(p.attributes) == {"task", "outcome"} for p in points)

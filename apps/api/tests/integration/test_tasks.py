from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.utils import timezone
from procrastinate.contrib.django import app
from procrastinate.contrib.django.models import ProcrastinateJob

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.communications.models import Communication
from intentguard.core.tasks import ping
from intentguard.decisions.services import CloseReport, process_communication
from intentguard.orgs.models import Membership
from intentguard.worker import tasks
from intentguard.worker.metrics import worker_metrics
from support.windows import (
    CLOCK_START,
    day,
    decide,
    receive,
    script_scores,
    ticking_clock,
    versions,
    waiting,
    windowed_campaign,
)
from support.worker import clear_queue, run_worker_once

pytestmark = pytest.mark.django_db


def test_ping_task_is_deferred_into_postgres() -> None:
    job_id = ping.defer(value=41)
    job = ProcrastinateJob.objects.get(id=job_id)
    assert job.task_name == "core.ping"
    assert job.args == {"value": 41}
    assert job.status == "todo"


def test_ping_task_logic() -> None:
    assert ping(value=41) == 42


# ---- the cutoff sweep (ADR-0035, slice 4.8) ------------------------------------------------


def test_close_windows_runs_every_five_minutes_under_one_lock() -> None:
    """One run at a time and one queued at a time, on the decision path's worker, at the
    stalled-job recovery's priority: a backlog of scoring must not hold a cutoff back."""
    task = app.tasks["close_windows"]
    assert (task.lock, task.queueing_lock) == ("close_windows", "close_windows")
    assert task.priority == tasks.RECOVERY_PRIORITY
    assert task.queue == tasks.DEFAULT_QUEUE and task.queue in tasks.MAIN_QUEUES
    periodic = {
        key: entry.cron
        for key, entry in app.periodic_registry.periodic_tasks.items()
        if entry.task.name == "close_windows"
    }
    assert periodic == {("close_windows", ""): "*/5 * * * *"}


def test_the_task_decides_what_was_due_at_its_tick_and_counts_it(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`now` is the tick's time: a run before the cutoff decides nothing, one after it
    decides the window and counts it by outcome; nothing is audited."""
    script_scores(monkeypatch)
    ticking_clock(monkeypatch)
    campaign = windowed_campaign(owner, product, min_channels=2)
    decide(owner, campaign, score=0.8, at=day(11, 5))
    counted: list[tuple[str, CloseReport]] = []
    monkeypatch.setattr(
        worker_metrics,
        "record_windows_closed",
        lambda task, report: counted.append((task, report)),
    )
    events = AuditEvent.objects.count()
    context = SimpleNamespace(job=SimpleNamespace(id=7))

    tasks.close_windows_task(context, int((CLOCK_START + timedelta(hours=1)).timestamp()))  # type: ignore[arg-type]
    assert versions(campaign) == []
    tasks.close_windows_task(context, int((CLOCK_START + timedelta(hours=73)).timestamp()))  # type: ignore[arg-type]

    (decided,) = versions(campaign)
    assert decided.source == "engine" and waiting(campaign) == []
    assert counted == [("close_windows", CloseReport()), ("close_windows", CloseReport(decided=1))]
    assert AuditEvent.objects.count() == events


@pytest.mark.django_db(transaction=True)
def test_a_deferred_sweep_runs_through_the_worker(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    script_scores(monkeypatch)
    campaign = windowed_campaign(owner, product, min_channels=2)
    call = receive(owner, campaign, score=0.8, at=day(11, 5))
    Communication.objects.filter(pk=call.pk).update(created_at=timezone.now() - timedelta(days=4))
    process_communication(call.pk)
    assert len(waiting(campaign)) == 1
    clear_queue()

    job_id = app.configure_task(name=tasks.close_windows_task.name).defer(
        timestamp=int(timezone.now().timestamp())
    )
    run_worker_once()

    (decided,) = versions(campaign)
    assert [i.assessment.communication_id for i in decided.inputs.all()] == [call.pk]
    assert waiting(campaign) == []
    # By its id: the worker's periodic deferrer may queue a tick of its own meanwhile.
    assert ProcrastinateJob.objects.get(id=job_id).status == "succeeded"

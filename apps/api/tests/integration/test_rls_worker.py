"""A worker starts with no scope, and every job lands in its own organization (ADR-0039).

A real worker in a process of its own, with the test settings (which define no scope, as no
settings do), runs the jobs of two organizations side by side: scoring, a batch record, the
guard retry of `close_windows`, the retention purge, the batch sweep, inbox discovery, and
the tasks that touch no tenant table. Nothing in that process ever entered a scope but the
tasks' own declarations, so what each job did, it did because its task said whose it was.
A probe job stripped of its declaration sees no communication at all, and the same probe
with one sees its organization's and no other's.

The backfill tasks and the shadow job need a provider and a bundle the subprocess cannot
reach, so their task functions run here as the worker calls them, from a thread with no
scope, on the fake batch client the other backfill tests use.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import pytest
from django.utils import timezone
from procrastinate.contrib.django import app
from procrastinate.contrib.django.models import ProcrastinateJob

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.communications.models import (
    UNGUARDED_ERROR_PREFIX,
    Batch,
    BatchRecord,
    BatchStatus,
    Communication,
    ShadowAssessment,
)
from intentguard.communications.services import (
    DISCOVERY_TASK,
    INGEST_TASK,
    LLM_QUEUE,
    POLL_TASK,
    SCORING_TASK,
    BatchDefaults,
    IngestRequest,
    batch_poll,
    create_batch,
    ingest,
)
from intentguard.communications.services import llm as llm_call_path
from intentguard.communications.services.batches import OPEN_BATCH_LIMIT
from intentguard.core import queue, tenancy
from intentguard.decisions.models import Decision
from intentguard.domain.batch_files import RecordFields
from intentguard.orgs.models import Organization
from intentguard.scoring.llm import batch as batch_api
from intentguard.worker.metrics import CLOSE_WINDOWS
from support import tenancy as scopes
from support.backfills import INTERESTED
from support.batches import record
from support.provider_batches import (
    REFUSED_TEXT,
    FakeBatches,
    answered,
    batch,
    run_poll,
    run_submit,
)
from support.shadow import model_cache
from support.subprocess_worker import wait_until, worker_process

# The probe tasks of `tests/support/scope_probe_tasks.py`, which only the worker imports:
# imported here, the one without a declaration would be a task of this process too.
PROBES = "support.scope_probe_tasks"
SCOPED_PROBE = "tests.scope_probe.scoped"
UNSCOPED_PROBE = "tests.scope_probe.unscoped"
PERIODIC = ("sweep_batches", CLOSE_WINDOWS, "purge_expired_text", "discover_inbox", POLL_TASK)
NO_TENANT = ("retry_stalled_jobs", "remove_old_jobs")


@dataclass(frozen=True, slots=True)
class Work:
    """What one organization gives the worker to do."""

    scored: uuid.UUID  # ingested: its scoring job waits
    ready: uuid.UUID  # a finalized batch of one record
    stale: uuid.UUID  # a batch left open past the limit
    unguarded: uuid.UUID  # scoring failed before the guard ran
    old: uuid.UUID  # received before the retention window
    seen: Path  # where the probe with a declaration writes
    blind: Path  # where the probe without one writes


def _defer(task: str, **arguments: str | int) -> None:
    """One job of `task`, on the queue that may run it: only the `llm` queue's jobs hold
    the permit the provider-batch poll asks for (ADR-0036)."""
    on = LLM_QUEUE if task == POLL_TASK else "default"
    queue.defer(queue.job(task=task, queue=on, priority=100, key=None, **arguments))


def _succeeded(task: str) -> int:
    return ProcrastinateJob.objects.filter(task_name=task, status="succeeded").count()


def _call(tenant: scopes.Tenant, phone: str, words: str) -> Communication:
    return ingest(
        actor=tenant.owner,
        request=IngestRequest(
            text=f"{scopes.TEXT} {words}", product_code="gold-card", phone=phone, source="ui"
        ),
    ).communication


def _work(tenant: scopes.Tenant, n: int, folder: Path) -> Work:
    with tenancy.org_scope(tenant.org.pk):
        ready = create_batch(
            actor=tenant.owner,
            defaults=BatchDefaults(),
            records=[RecordFields.model_validate(record(n))],
            finalize=True,
        )
        stale = create_batch(
            actor=tenant.owner,
            defaults=BatchDefaults(),
            records=[RecordFields.model_validate(record(n + 50))],
            finalize=False,
        )
        Batch.objects.filter(pk=stale.pk).update(
            created_at=timezone.now() - OPEN_BATCH_LIMIT - timedelta(hours=1)
        )
        unguarded = _call(tenant, f"+91 98765 3000{n}", "A call the guard never read.")
        # As its last scoring run left it: failed before the guard ran, and no job waiting.
        queue.drop_waiting(SCORING_TASK, communication_id=str(unguarded.pk))
        Communication.objects.filter(pk=unguarded.pk).update(
            status="failed", error=f"{UNGUARDED_ERROR_PREFIX}probe"
        )
        old = _call(tenant, f"+91 98765 4000{n}", "An old call.")
        Communication.objects.filter(pk=old.pk).update(
            created_at=timezone.now() - timedelta(days=9)
        )
    work = Work(
        scored=tenant.communication.pk,
        ready=ready.pk,
        stale=stale.pk,
        unguarded=unguarded.pk,
        old=old.pk,
        seen=folder / f"scoped-{n}.json",
        blind=folder / f"unscoped-{n}.json",
    )
    target = str(tenant.communication.pk)
    _defer(SCOPED_PROBE, communication_id=target, out=str(work.seen))
    _defer(UNSCOPED_PROBE, communication_id=target, out=str(work.blind))
    return work


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("clean_queue")
def test_a_worker_with_no_scope_runs_each_organizations_jobs_in_its_own(tmp_path: Path) -> None:
    tenants = scopes.two_tenants()  # each one's ingest queued its scoring job
    Organization.objects.update(retention_days=7, inbox_enabled=True)
    work = {tenant.org.pk: _work(tenant, n, tmp_path) for n, tenant in enumerate(tenants, 1)}
    now = int(time.time())
    for task in (*PERIODIC, *NO_TENANT):
        _defer(task, timestamp=now)
    _defer("core.ping", value=41)

    def done() -> bool:
        due = ProcrastinateJob.objects.filter(status__in=["todo", "doing"]).exclude(
            scheduled_at__gt=timezone.now()
        )
        return (
            not due.exists()
            and all(_succeeded(task) >= 1 for task in (*PERIODIC, *NO_TENANT, "core.ping"))
            and _succeeded(DISCOVERY_TASK) >= 2
            and all(w.seen.exists() and w.blind.exists() for w in work.values())
        )

    with worker_process(tmp_path, task_modules=(PROBES,)) as worker:
        try:
            wait_until(done, timeout=150, what="the worker to run every job")
        finally:
            worker.terminate()
            worker.wait(timeout=60)
    log = (tmp_path / "worker.log").read_text()
    assert "tenancy_refused" not in log and "tenancy_scope" not in log, log[-3000:]
    assert not ProcrastinateJob.objects.filter(status="failed").exists(), log[-3000:]
    assert _succeeded(SCORING_TASK) >= 4 and _succeeded(INGEST_TASK) == 2

    for tenant in tenants:
        mine = tenant.org.pk
        own = work[mine]
        every_own = {
            str(pk) for pk in Communication.objects.filter(org_id=mine).values_list("pk", flat=True)
        }
        # score_communication: scored, and its decision is its own organization's.
        direct = Communication.objects.get(pk=own.scored)
        assert (direct.status, direct.org_id) == ("scored", mine)
        decided = Decision.objects.filter(customer=direct.customer).values_list("org_id", flat=True)
        assert set(decided) == {mine}
        # ingest_batch_record, then its scoring: the record's communication, in the batch's.
        created = Communication.objects.get(batch_id=own.ready)
        assert (created.status, created.org_id) == ("scored", mine)
        assert BatchRecord.objects.get(batch_id=own.ready).outcome == "created"
        assert Batch.objects.get(pk=own.ready).status == BatchStatus.COMPLETED
        # sweep_batches: the batch left open expired, with its organization's event.
        assert Batch.objects.get(pk=own.stale).status == BatchStatus.EXPIRED
        expired = AuditEvent.objects.filter(action="batch.expired", subject_id=own.stale)
        assert set(expired.values_list("org_id", flat=True)) == {mine}
        # close_windows' guard pass: the guard ran again, found no opt-out, cleared the code.
        assert Communication.objects.get(pk=own.unguarded).error == "probe"
        # purge_expired_text: the old call's text is gone, a young one's is not.
        assert Communication.objects.get(pk=own.old).text is None
        assert Communication.objects.get(pk=own.unguarded).text is not None
        assert AuditEvent.objects.filter(org_id=mine, action="retention.purged").exists()
        # discover_inbox queued the organization's scan, which read its (empty) inbox.
        assert Organization.objects.get(pk=mine).inbox_scanned_at is not None
        # The probes. With its declaration a job sees its organization's communications and
        # no other's; stripped of it, none at all.
        seen = json.loads(own.seen.read_text())
        assert (seen["kind"], seen["org_id"], seen["found"]) == ("org", str(mine), True)
        assert seen["seen"] and set(seen["seen"]) <= every_own
        assert json.loads(own.blind.read_text()) == {
            "kind": "",
            "org_id": None,
            "seen": [],
            "found": False,
        }


def test_every_task_this_process_runs_carries_its_declaration() -> None:
    """What `tests/unit/test_task_scopes.py` reads off the source, read off the app: the
    function each task registered is the scoped one."""
    ours = {
        name: task
        for name, task in app.tasks.items()
        if task.func.__module__.startswith("intentguard.")
    }
    assert len(ours) == 14, sorted(ours)
    assert {name for name, task in ours.items() if not hasattr(task.func, "tenancy_scope")} == set()


class PerBatch(FakeBatches):
    """A provider that answers each batch with its own requests."""

    def results(self, batch_id: str, *, expected: int | None = None) -> list[batch_api.BatchItem]:
        sent = self.submitted[int(batch_id.removeprefix("batch-")) - 1]
        return [answered(request.key) for request in sent]


@pytest.mark.django_db
@pytest.mark.usefixtures("llm_enabled", "clean_queue")
def test_the_backfill_tasks_run_each_organizations_batch_in_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`submit_backfill_batch` and `poll_backfill_batches`, and the shadow rows they store,
    for two organizations, each task called as the worker calls it from a thread with no
    scope: each batch holds its own organization's communications, and each answer becomes
    a shadow row of its own organization. System scope would store the same rows, so the
    poll's units and their writes are also held to their organization's scope by a spy."""
    model_cache(monkeypatch, tmp_path)
    provider = PerBatch()
    monkeypatch.setattr(llm_call_path, "BATCH_CLIENT", provider)
    started = {}
    for tenant in scopes.two_tenants():
        with tenancy.org_scope(tenant.org.pk):
            product = Product.objects.get(org=tenant.org, code="gold-card")
            started[tenant.org.pk] = batch(tenant.owner, product, [INTERESTED, REFUSED_TEXT])
    with tenancy.no_scope():
        for backfill, _, _ in started.values():
            run_submit(backfill)
    assert len(provider.submitted) == 2
    for org_id, (backfill, past, _) in started.items():
        backfill.refresh_from_db()
        assert backfill.org_id == org_id and backfill.provider_batch_id
        sent = provider.submitted[int(backfill.provider_batch_id.removeprefix("batch-")) - 1]
        assert {uuid.UUID(request.key) for request in sent} <= {call.pk for call in past.calls}
        assert sent, "the batch holds this organization's own communications"
    provider.state = batch_api.ENDED
    polled = scopes.scopes_at(monkeypatch, batch_poll, "_poll_one")
    with tenancy.no_scope(), scopes.written() as writes:
        run_poll()
    owner_of = {backfill.pk: org_id for org_id, (backfill, _, _) in started.items()}
    assert len(polled) == 2
    assert all(scopes.in_org(scope, owner_of[args[0]]) for args, scope in polled)
    assert {(w.kind, w.org_id) for w in writes} == {(tenancy.ORG, org_id) for org_id in started}
    for org_id, (_, past, model) in started.items():
        rows = ShadowAssessment.objects.filter(model_version=model)
        assert {row.communication_id for row in rows} == {call.pk for call in past.calls}
        assert {row.org_id for row in rows} == {org_id}

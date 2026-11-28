"""Work that crosses organizations selects in system scope and works in each organization's
own (ADR-0039): the batch sweep, the windows' sweep, the retention purge, the operator's
retry and the settling of an abandoned job.

Two things the rest of the suite cannot show, because a test's own work runs in system
scope and system scope sees every row:

- **A unit that forgot its organization's scope.** Each entry starts its body with no scope
  whatever its caller held, and here each is also called from `tenancy.no_scope()`, as a
  worker's thread calls it. Without its unit's scope the unit sees no communication: an
  abandoned job's communication stays pending, a due window is closed as having no input,
  nothing is adopted, and a batch whose communication still waits is completed.
- **A unit widened to system scope.** Nothing it does would change, so a spy records the
  scope each unit ran in and the scope of every write: the unit's organization's, never
  system and never another's.

And one organization's failure never stops the others' work: the purge and the batch sweep
pass a unit that fails, finish the rest, then fail with the first error.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import timedelta
from types import ModuleType
from typing import TYPE_CHECKING, Any, NamedTuple

import pytest
from django.db import OperationalError
from django.utils import timezone
from procrastinate.contrib.django.models import ProcrastinateJob
from procrastinate.jobs import Job

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Campaign, Product
from intentguard.communications.models import (
    UNGUARDED_ERROR_PREFIX,
    Batch,
    BatchRecord,
    BatchStatus,
    Communication,
)
from intentguard.communications.services import (
    SCORING_TASK,
    BatchDefaults,
    IngestRequest,
    PurgeReport,
    batch_poll,
    create_batch,
    discovery,
    ingest,
    ingest_record,
    purge_expired,
    recovery,
    retention,
    retry_failed_scoring,
    sweep,
    sweep_batches,
)
from intentguard.communications.services.batches import OPEN_BATCH_LIMIT
from intentguard.core import tenancy
from intentguard.decisions.models import PendingWindow
from intentguard.decisions.services import CloseReport, close_windows, closing, unscored
from intentguard.domain.batch_files import RecordFields
from intentguard.domain.fusion import NO_VALID_INPUT
from intentguard.orgs.models import Organization
from intentguard.worker import tasks
from support import tenancy as scopes
from support.batches import record
from support.windows import (
    BREAKS,
    CLOCK_START,
    day,
    decide,
    receive,
    run_last_job,
    script_scores,
    ticking_clock,
    versions,
    waiting,
    windowed_campaign,
)

if TYPE_CHECKING:
    from conftest import RenderedLogs

pytestmark = pytest.mark.django_db

BEFORE_CUTOFF = CLOCK_START + timedelta(hours=71)
AFTER_CUTOFF = CLOCK_START + timedelta(hours=73)
Tenants = tuple[scopes.Tenant, scopes.Tenant]


@pytest.fixture
def tenants() -> Tenants:
    return scopes.two_tenants()


def _product(tenant: scopes.Tenant) -> Product:
    return Product.objects.get(org=tenant.org, code="gold-card")


def _only_their_own(writes: list[scopes.Write], tenants: Tenants) -> bool:
    """Every write ran in an organization's scope, one of these two: none in system scope,
    none with no scope, none in a third organization's."""
    theirs = {tenant.org.pk for tenant in tenants}
    return bool(writes) and all(w.kind == tenancy.ORG and w.org_id in theirs for w in writes)


def _each_in_its_own(
    calls: list[tuple[tuple[Any, ...], tenancy.Scope]], org_of: Mapping[Any, uuid.UUID]
) -> bool:
    """Each spied unit ran in the scope of the organization its first argument belongs to."""
    return bool(calls) and all(scopes.in_org(scope, org_of[args[0]]) for args, scope in calls)


# ---- an abandoned job (the sync part of the async `retry_stalled_jobs`) ----------------------


def _abandoned(communication: Communication) -> Job:
    """A scoring job that used its runs on a worker that stopped: what the recovery gives up."""
    return Job(
        id=1,
        queue="scoring",
        lock=None,
        queueing_lock=None,
        task_name=SCORING_TASK,
        task_kwargs={"communication_id": str(communication.pk)},
        attempts=tasks.MAX_RETRIES,
    )


def test_an_abandoned_scoring_job_is_settled_in_its_organization(
    tenants: Tenants, monkeypatch: pytest.MonkeyPatch
) -> None:
    alpha, bravo = tenants
    settled = scopes.scopes_at(monkeypatch, tasks, "fail_scoring")
    with tenancy.no_scope(), scopes.written() as writes:
        tasks.settle_abandoned(_abandoned(alpha.communication))
        assert tenancy.current_scope() == tenancy.NO_SCOPE
    # Without its organization's scope the communication is not found, stays pending and
    # nothing raises: the poison job would never be settled.
    assert Communication.objects.get(pk=alpha.communication.pk).status == "failed"
    assert Communication.objects.get(pk=bravo.communication.pk).status == "pending"
    assert _each_in_its_own(settled, {alpha.communication.pk: alpha.org.pk})
    assert _only_their_own(writes, tenants) and {w.org_id for w in writes} == {alpha.org.pk}


# ---- the windows' sweep ------------------------------------------------------------------------


@pytest.fixture
def scripted(monkeypatch: pytest.MonkeyPatch) -> None:
    script_scores(monkeypatch)
    ticking_clock(monkeypatch)  # received "now": 22 November 2026


def _waiting_on_a_second_channel(tenant: scopes.Tenant, phone: str) -> Campaign:
    """A monthly campaign that needs two channels, holding one scored call: its window waits."""
    campaign = windowed_campaign(
        tenant.owner,
        _product(tenant),
        "monthly",
        min_channels=2,
        expected_channels=["call", "email"],
    )
    decide(tenant.owner, campaign, score=0.8, at=day(11, 5), phone=phone)
    return campaign


@pytest.mark.usefixtures("scripted")
def test_a_due_window_is_decided_in_its_organization(
    tenants: Tenants, monkeypatch: pytest.MonkeyPatch
) -> None:
    campaigns = [
        _waiting_on_a_second_channel(tenant, f"+91 90000 2000{n}")
        for n, tenant in enumerate(tenants)
    ]
    owner_of = dict(PendingWindow.objects.values_list("pk", "org_id"))
    assert len(owner_of) == 2
    closed = scopes.scopes_at(monkeypatch, closing, "close_window")
    with tenancy.no_scope(), scopes.written() as writes:
        report = close_windows(now=AFTER_CUTOFF)
    # Without its organization's scope a window's scored call is not seen, and the window
    # is closed as a review with no input: a wrong version in append-only history.
    assert report == CloseReport(decided=2)
    for campaign in campaigns:
        (version,) = versions(campaign)
        assert (version.status, version.review_reason) == ("DECIDED", "")
        assert version.review_reason != NO_VALID_INPUT and len(version.inputs.all()) == 1
        assert waiting(campaign) == []
    assert _each_in_its_own(closed, owner_of)
    assert _only_their_own(writes, tenants) and {w.org_id for w in writes} == set(owner_of.values())


def _failed_with_no_window_step(
    tenant: scopes.Tenant, phone: str, monkeypatch: pytest.MonkeyPatch
) -> Communication:
    """A windowed communication whose scoring failed for good and whose window step failed
    too: failed, with neither a version nor a pending row. Only the backstop adopts it."""
    campaign = windowed_campaign(tenant.owner, _product(tenant))
    failed = receive(tenant.owner, campaign, text=BREAKS, at=day(11, 5), phone=phone)

    def timed_out(*_args: object, **_kwargs: object) -> None:
        raise OperationalError("lock timeout")

    with monkeypatch.context() as patched:
        patched.setattr(unscored, "wait_unscored", timed_out)
        run_last_job(failed)
    assert failed.status == "failed" and waiting(campaign) == []
    return failed


@pytest.mark.usefixtures("scripted")
def test_the_backstop_adopts_a_window_in_its_organization(
    tenants: Tenants, monkeypatch: pytest.MonkeyPatch
) -> None:
    failed = [
        _failed_with_no_window_step(tenant, f"+91 90000 3000{n}", monkeypatch)
        for n, tenant in enumerate(tenants)
    ]
    owner_of = {c.pk: c.org_id for c in failed}
    adopted = scopes.scopes_at(monkeypatch, closing, "adopt")
    with tenancy.no_scope(), scopes.written() as writes:
        report = close_windows(now=BEFORE_CUTOFF)
    # Without its organization's scope the communication is not found and nothing is
    # adopted: the window would wait for ever.
    assert report == CloseReport(adopted=2)
    assert {row.org_id for row in PendingWindow.objects.all()} == set(owner_of.values())
    assert _each_in_its_own(adopted, owner_of)
    assert _only_their_own(writes, tenants)


def test_the_guard_pass_retries_in_each_communications_organization(
    tenants: Tenants, monkeypatch: pytest.MonkeyPatch
) -> None:
    for tenant in tenants:
        Communication.objects.filter(pk=tenant.communication.pk).update(
            status="failed", error=f"{UNGUARDED_ERROR_PREFIX}probe"
        )
    owner_of = {t.communication.pk: t.org.pk for t in tenants}
    retried = scopes.scopes_at(monkeypatch, unscored, "retry_guard")
    with tenancy.no_scope(), scopes.written() as writes:
        report = close_windows(now=timezone.now())
    assert report == CloseReport(guard_retried=2)
    assert set(Communication.objects.values_list("error", flat=True)) == {"probe"}
    assert _each_in_its_own(retried, owner_of)
    assert _only_their_own(writes, tenants)


# ---- the batch sweep -----------------------------------------------------------------------------


def _batches(tenant: scopes.Tenant, n: int) -> tuple[Batch, Batch, Communication]:
    """A processing batch whose one communication waits with no job left to score it, and
    a batch left open past the limit."""
    working = create_batch(
        actor=tenant.owner,
        defaults=BatchDefaults(),
        records=[RecordFields.model_validate(record(n))],
        finalize=True,
    )
    (first,) = BatchRecord.objects.filter(batch=working)
    ingest_record(first.pk)
    created = Communication.objects.get(batch=working)
    ProcrastinateJob.objects.filter(lock=f"score:{created.pk}").delete()
    stale = create_batch(
        actor=tenant.owner,
        defaults=BatchDefaults(),
        records=[RecordFields.model_validate(record(n + 50))],
    )
    Batch.objects.filter(pk=stale.pk).update(
        created_at=timezone.now() - OPEN_BATCH_LIMIT - timedelta(hours=1)
    )
    return working, stale, created


@pytest.mark.usefixtures("clean_queue")
def test_the_batch_sweep_works_in_each_batchs_organization(
    tenants: Tenants, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = [_batches(tenant, n) for n, tenant in enumerate(tenants, 1)]
    owner_of: dict[uuid.UUID, uuid.UUID] = {}
    for tenant, (working, stale, _) in zip(tenants, made, strict=True):
        owner_of[working.pk] = owner_of[stale.pk] = tenant.org.pk
    spied = [
        scopes.scopes_at(monkeypatch, sweep, name)
        for name in ("_requeue_orphans", "finish_batch_if_done", "_expire")
    ]
    with tenancy.no_scope(), scopes.written() as writes:
        report = sweep_batches()
    # Without its organization's scope the sweep sees no communication of the batch: none
    # is queued again, and the batch is completed while its communication still waits.
    assert (report.requeued_scoring, report.completed, report.expired) == (2, 0, 2)
    for working, stale, created in made:
        assert Batch.objects.get(pk=working.pk).status == BatchStatus.PROCESSING
        assert Batch.objects.get(pk=stale.pk).status == BatchStatus.EXPIRED
        assert ProcrastinateJob.objects.filter(queueing_lock=f"score:{created.pk}").exists()
    assert all(_each_in_its_own(calls, owner_of) for calls in spied)
    assert _only_their_own(writes, tenants) and {w.org_id for w in writes} == set(owner_of.values())
    assert sorted(
        AuditEvent.objects.filter(action="batch.expired").values_list("org_id", flat=True)
    ) == sorted(tenant.org.pk for tenant in tenants)


@pytest.mark.usefixtures("clean_queue")
def test_one_batchs_failure_does_not_stop_the_sweep(
    tenants: Tenants, monkeypatch: pytest.MonkeyPatch, rendered_logs: RenderedLogs
) -> None:
    made = [_batches(tenant, n) for n, tenant in enumerate(tenants, 1)]
    real_expire = sweep._expire
    seen: list[uuid.UUID] = []

    def first_fails(batch_id: uuid.UUID) -> bool:
        seen.append(batch_id)
        if len(seen) == 1:
            raise RuntimeError("the first batch cannot be expired")
        return real_expire(batch_id)

    monkeypatch.setattr(sweep, "_expire", first_fails)
    with pytest.raises(RuntimeError, match="the first batch cannot be expired"):
        sweep_batches()
    assert len(seen) == 2, "the batch after the one that failed was still swept"
    statuses = {stale.pk: Batch.objects.get(pk=stale.pk).status for _, stale, _ in made}
    assert statuses == {seen[0]: BatchStatus.OPEN, seen[1]: BatchStatus.EXPIRED}
    [passed] = rendered_logs.named("batch_not_swept")
    assert (passed["batch_id"], passed["error_type"]) == (str(seen[0]), "RuntimeError")
    [summary] = rendered_logs.named("batches_sweep_incomplete")
    assert (summary["failed"], summary["expired"]) == (1, 1)
    assert "cannot be expired" not in str(passed)  # by type, never the message


@pytest.mark.usefixtures("clean_queue")
def test_a_processing_batchs_failure_stops_neither_the_next_nor_the_expiry(
    tenants: Tenants, monkeypatch: pytest.MonkeyPatch, rendered_logs: RenderedLogs
) -> None:
    made = [_batches(tenant, n) for n, tenant in enumerate(tenants, 1)]
    real_requeue = sweep._requeue_orphans
    seen: list[uuid.UUID] = []

    def first_fails(batch_id: uuid.UUID) -> tuple[int, int]:
        seen.append(batch_id)
        if len(seen) == 1:
            raise RuntimeError("the first batch cannot be read")
        return real_requeue(batch_id)

    monkeypatch.setattr(sweep, "_requeue_orphans", first_fails)
    with pytest.raises(RuntimeError, match="the first batch cannot be read"):
        sweep_batches()
    assert len(seen) == 2, "the batch after the one that failed was still swept"
    queued = {
        working.pk: ProcrastinateJob.objects.filter(queueing_lock=f"score:{created.pk}").exists()
        for working, _, created in made
    }
    assert queued == {seen[0]: False, seen[1]: True}  # the next batch's work was queued again
    assert {Batch.objects.get(pk=stale.pk).status for _, stale, _ in made} == {BatchStatus.EXPIRED}
    [passed] = rendered_logs.named("batch_not_swept")
    assert (passed["batch_id"], passed["error_type"]) == (str(seen[0]), "RuntimeError")
    [summary] = rendered_logs.named("batches_sweep_incomplete")
    assert (summary["failed"], summary["expired"]) == (1, 2)


# ---- the retention purge -------------------------------------------------------------------------


def _old_call(tenant: scopes.Tenant, phone: str) -> Communication:
    """A communication received before its organization's retention window."""
    made = ingest(
        actor=tenant.owner,
        request=IngestRequest(
            text=f"{scopes.TEXT} An old call.", product_code="gold-card", phone=phone, source="ui"
        ),
    ).communication
    Communication.objects.filter(pk=made.pk).update(created_at=timezone.now() - timedelta(days=9))
    return made


@pytest.fixture
def expiring(tenants: Tenants) -> dict[uuid.UUID, Communication]:
    """Both organizations with a seven-day window and one call past it."""
    Organization.objects.update(retention_days=7)
    return {
        tenant.org.pk: _old_call(tenant, f"+91 98765 4100{n}") for n, tenant in enumerate(tenants)
    }


def test_the_purge_works_in_each_organizations_scope(
    tenants: Tenants, expiring: dict[uuid.UUID, Communication], monkeypatch: pytest.MonkeyPatch
) -> None:
    purged = scopes.scopes_at(monkeypatch, retention, "_purge_organization")
    with tenancy.no_scope(), scopes.written() as writes:
        report = purge_expired()
    assert report.communications == 2
    assert set(Communication.objects.filter(text__isnull=True).values_list("pk", flat=True)) == {
        old.pk for old in expiring.values()
    }
    assert purged and all(scopes.in_org(scope, args[0].pk) for args, scope in purged)
    assert _only_their_own(writes, tenants) and {w.org_id for w in writes} == set(expiring)


def test_one_organizations_failure_does_not_stop_the_purge(
    tenants: Tenants,
    expiring: dict[uuid.UUID, Communication],
    monkeypatch: pytest.MonkeyPatch,
    rendered_logs: RenderedLogs,
) -> None:
    """The organizations come in the same order every night (by slug), so without this the
    first one that fails would keep every later one's text past its window for good."""
    alpha, bravo = tenants
    real = retention._purge_organization

    def first_fails(org: Organization, *args: object, **kwargs: object) -> object:
        if org.pk == alpha.org.pk:  # `alpha` sorts first
            raise RuntimeError("alpha's store is away")
        return real(org, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(retention, "_purge_organization", first_fails)
    with pytest.raises(RuntimeError, match="alpha's store is away"):
        purge_expired()
    assert Communication.objects.get(pk=expiring[alpha.org.pk].pk).text is not None
    assert Communication.objects.get(pk=expiring[bravo.org.pk].pk).text is None  # still purged
    [passed] = rendered_logs.named("retention_purge_failed")
    assert (passed["org_id"], passed["error_type"]) == (str(alpha.org.pk), "RuntimeError")
    [summary] = rendered_logs.named("retention_purge_incomplete")
    assert (summary["failed"], summary["communications"]) == (1, 1)
    assert "store is away" not in str(passed)  # by type, never the message


def test_a_parked_objects_failure_stops_neither_the_next_organization_nor_the_purge(
    tenants: Tenants,
    expiring: dict[uuid.UUID, Communication],
    monkeypatch: pytest.MonkeyPatch,
    rendered_logs: RenderedLogs,
) -> None:
    """The first pass retries the raw objects earlier runs could not delete: an organization
    whose retry fails is passed, the next one's still runs, and so does the purge itself."""
    alpha, bravo = tenants
    for tenant in tenants:
        Communication.objects.filter(pk=tenant.communication.pk).update(
            raw_object_pending_delete=f"raw/{tenant.org.pk}/parked"
        )
    retried: list[tuple[uuid.UUID, tenancy.Scope]] = []

    def first_fails(org: Organization, *, dry_run: bool) -> PurgeReport:
        retried.append((org.pk, tenancy.current_scope()))
        if org.pk == alpha.org.pk:
            raise RuntimeError("alpha's store is away")
        return PurgeReport()

    monkeypatch.setattr(retention, "_retry_parked", first_fails)
    with pytest.raises(RuntimeError, match="alpha's store is away"):
        purge_expired()
    assert [org_id for org_id, _ in retried] == [alpha.org.pk, bravo.org.pk]
    assert all(scopes.in_org(scope, org_id) for org_id, scope in retried)
    assert not Communication.objects.filter(pk__in=[old.pk for old in expiring.values()]).exclude(
        text__isnull=True
    )  # both organizations were still purged
    [passed] = rendered_logs.named("retention_purge_failed")
    assert (passed["org_id"], passed["error_type"]) == (str(alpha.org.pk), "RuntimeError")
    [summary] = rendered_logs.named("retention_purge_incomplete")
    assert (summary["failed"], summary["communications"]) == (1, 2)


# ---- the operator's retry ------------------------------------------------------------------------


@pytest.mark.usefixtures("clean_queue")
def test_the_operators_retry_selects_for_itself_and_works_per_organization(
    tenants: Tenants, monkeypatch: pytest.MonkeyPatch
) -> None:
    Communication.objects.update(status="failed", error="the model was away")
    chunks = scopes.scopes_at(monkeypatch, recovery, "_retry_scoring_chunk")
    with tenancy.no_scope(), scopes.written() as writes:  # no caller's system scope to lean on
        counts = retry_failed_scoring()
    assert counts == {tenant.org.pk: 1 for tenant in tenants}
    assert set(Communication.objects.values_list("status", flat=True)) == {"pending"}
    assert chunks and all(scopes.in_org(scope, args[0]) for args, scope in chunks)
    assert _only_their_own(writes, tenants)


# ---- every entry starts with no scope ----------------------------------------------------------


def test_only_sync_work_starts_unscoped() -> None:
    """A scope is changed on the thread that runs the queries: an async entry's body is on
    the event loop, where a scope would reach no connection, so it is refused where it is
    declared."""

    async def entry() -> None:
        return None

    with pytest.raises(TypeError, match="sync"):
        tenancy.starts_unscoped(entry)


class _ReachedError(Exception):
    """The entry reached the first scope it enters: far enough."""


class Entry(NamedTuple):
    module: ModuleType
    name: str
    arguments: dict[str, object]
    first_scope: str  # the first thing its body enters, in its module


ENTRIES = [
    Entry(sweep, "sweep_batches", {}, "system_scope"),
    Entry(closing, "close_windows", {"now": AFTER_CUTOFF}, "system_scope"),
    Entry(closing, "retry_unguarded", {"now": AFTER_CUTOFF}, "system_scope"),
    Entry(closing, "adopt_unscored", {"now": AFTER_CUTOFF}, "system_scope"),
    Entry(retention, "purge_expired", {}, "system_scope"),
    Entry(recovery, "retry_failed_scoring", {}, "system_scope"),
    Entry(batch_poll, "poll", {}, "system_scope"),
    Entry(discovery, "queue_discovery", {}, "system_scope"),
    Entry(tasks, "settle_abandoned", {"job": None}, "entity_scope"),
]


@pytest.mark.usefixtures("llm_calls_allowed")
@pytest.mark.parametrize(
    "entry", ENTRIES, ids=[f"{e.module.__name__.rpartition('.')[2]}.{e.name}" for e in ENTRIES]
)
def test_an_entry_starts_with_no_scope_whatever_its_caller_held(
    tenants: Tenants, monkeypatch: pytest.MonkeyPatch, entry: Entry
) -> None:
    """The suite's own scope is system, and so is a command's: neither stands in for a
    scope the service forgot to enter, because its body starts with none."""
    held: list[tenancy.Scope] = []

    def reached(*_args: object, **_kwargs: object) -> None:
        held.append(tenancy.current_scope())
        raise _ReachedError

    monkeypatch.setattr(entry.module, entry.first_scope, reached)
    arguments = entry.arguments
    if "job" in arguments:
        arguments = {"job": _abandoned(tenants[0].communication)}
    assert tenancy.current_scope().kind == tenancy.SYSTEM  # the caller's
    with pytest.raises(_ReachedError):
        getattr(entry.module, entry.name)(**arguments)
    assert held == [tenancy.NO_SCOPE]
    assert tenancy.current_scope().kind == tenancy.SYSTEM  # and the caller's again

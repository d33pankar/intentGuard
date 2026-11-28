"""The spike of slice 5.1a (ADR-0039): the facts the tenancy scope stands on, each proven
against PostgreSQL, Django, psycopg-pool, asgiref and Procrastinate as they are installed.

1. A deferred constraint trigger reads, at commit, under the scope the session holds then.
2. The scope survives `sync_to_async` in the three async views; a stream's reads run in the
   context of whoever consumes the stream; a job's thread starts with a copy of the worker's
   context.
3. `reset` in `OPTIONS["pool"]`, the checkout signal and Procrastinate's cleanup behave as
   read in their source.
4. A `SET` made inside a transaction or a savepoint is undone by its rollback, and the next
   statement still runs in the thread's scope.
5. The `execute_wrapper` check costs no round trip while the session is in step; a known
   difference is repaired where the settings say so and fails the statement in the suite.
6. The suite's run time is measured outside the suite (the progress log has both figures).
"""

from __future__ import annotations

import contextvars
import time
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django.db import IntegrityError, connection, transaction
from django.db.backends.signals import connection_created
from django.test import AsyncClient, Client, override_settings
from procrastinate.contrib.django import DjangoApp, app
from procrastinate.contrib.django.django_connector import DjangoConnector

from intentguard.communications import api as communications_api
from intentguard.communications import services as communication_services
from intentguard.communications.models import Communication
from intentguard.communications.services import BatchDefaults, create_batch
from intentguard.core import sse, tenancy
from intentguard.core.tenancy_session import clear_session
from intentguard.decisions import selectors as decision_selectors
from intentguard.domain.batch_files import RecordFields
from intentguard.orgs.services import issue_api_key
from support import tenancy as scopes
from support.batches import record
from support.subprocess_worker import wait_until

JSON = "application/json"

# ---- 1. a deferred constraint trigger at commit ----------------------------------------------

SPIKE_DROP = """
DROP TABLE IF EXISTS spike_child;
DROP TABLE IF EXISTS spike_parent;
DROP FUNCTION IF EXISTS spike_child_has_parent();
"""
SPIKE_CREATE = """
CREATE TABLE spike_parent (id uuid PRIMARY KEY, org_id uuid NOT NULL);
ALTER TABLE spike_parent ENABLE ROW LEVEL SECURITY;
ALTER TABLE spike_parent FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant ON spike_parent
    USING (org_id = (SELECT intentguard_org()) OR (SELECT intentguard_scope()) = 'system')
    WITH CHECK (org_id = (SELECT intentguard_org()) OR (SELECT intentguard_scope()) = 'system');
CREATE TABLE spike_child (id uuid PRIMARY KEY, parent_id uuid NOT NULL);
CREATE FUNCTION spike_child_has_parent() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.spike_parent WHERE id = NEW.parent_id) THEN
        RAISE EXCEPTION 'spike_child % has no parent it can see', NEW.id
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NULL;
END;
$$;
CREATE CONSTRAINT TRIGGER ctrg_spike_child_parent AFTER INSERT ON spike_child
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION spike_child_has_parent();
"""


@pytest.fixture
def spike_tables(transactional_db: None) -> Iterator[None]:
    """A table under the pilot's policy and a child whose deferred constraint trigger reads
    it, as `reviews_review` and `audit_auditevent` will stand from 5.1b on."""
    with connection.cursor() as cursor:
        cursor.execute(SPIKE_DROP)
        cursor.execute(SPIKE_CREATE)
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute(SPIKE_DROP)


def _write_pair(org_id: uuid.UUID) -> uuid.UUID:
    parent, child = uuid.uuid4(), uuid.uuid4()
    with connection.cursor() as cursor:
        cursor.execute("INSERT INTO spike_parent (id, org_id) VALUES (%s, %s)", [parent, org_id])
        cursor.execute("INSERT INTO spike_child (id, parent_id) VALUES (%s, %s)", [child, parent])
    return child


def _children() -> int:
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM spike_child")
        return int(cursor.fetchone()[0])


def test_1_a_deferred_trigger_reads_under_a_scope_entered_inside_the_transaction(
    spike_tables: None,
) -> None:
    """The scope is entered after the transaction began and is still held at its commit:
    the trigger, which runs at commit, sees the parent."""
    org_id = uuid.uuid4()
    with tenancy.no_scope():
        scope = tenancy.org_scope(org_id)
        with transaction.atomic():
            scope.__enter__()
            _write_pair(org_id)
        try:
            assert scopes.session_scope() == (str(org_id), "org")
        finally:
            scope.__exit__(None, None, None)
    assert _children() == 1


def test_1_a_scope_left_before_the_commit_is_not_the_triggers(spike_tables: None) -> None:
    """The same writes with the scope left before the commit: the trigger reads with no
    scope, sees no parent and refuses the commit. So a scope is left after the transaction
    it wrote in, never before its commit."""
    org_id = uuid.uuid4()
    with (
        tenancy.no_scope(),
        pytest.raises(IntegrityError),
        transaction.atomic(),
        tenancy.org_scope(org_id),
    ):
        _write_pair(org_id)
    assert _children() == 0


def test_1_set_constraints_immediate_reads_under_the_scope_of_that_statement(
    spike_tables: None,
) -> None:
    """What the services do before they commit (`SET CONSTRAINTS ... IMMEDIATE`) and what
    pytest-django's teardown does (`check_constraints`): the trigger runs in that
    statement's scope."""
    org_id = uuid.uuid4()
    with tenancy.no_scope(), transaction.atomic():
        with tenancy.org_scope(org_id):
            _write_pair(org_id)
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")  # sees the parent
                cursor.execute("SET CONSTRAINTS ALL DEFERRED")
            _write_pair(org_id)
        with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")  # no scope: no parent
        transaction.set_rollback(True)


# ---- 2. sync_to_async, a stream's reads, a job's thread ---------------------------------------


@pytest.fixture
def tenants(transactional_db: None) -> tuple[scopes.Tenant, scopes.Tenant]:
    return scopes.two_tenants()


def _body(n: int) -> dict[str, Any]:
    return {
        "text": scopes.TEXT + f" Reference {n}.",
        "product_code": "gold-card",
        "customer": {"phone": f"+91 98765 1{n:04d}"},
    }


def test_2_the_scope_survives_sync_to_async_in_the_async_views(
    tenants: tuple[scopes.Tenant, scopes.Tenant], monkeypatch: pytest.MonkeyPatch
) -> None:
    """`communications_create` and `communications_upload` are async and reach the database
    through `sync_to_async` and the async ORM: each call there runs in the request's scope,
    on the thread that holds the connection, and the session agrees."""
    alpha, _ = tenants
    client = Client()
    client.force_login(alpha.owner.user)
    seen: list[tuple[str, tuple[str, str]]] = []
    real_ingest = communication_services.ingest
    real_detail = decision_selectors.communication_detail

    def ingest(**kwargs: Any) -> Any:
        seen.append(("ingest", scopes.session_scope()))
        return real_ingest(**kwargs)

    def detail(*args: Any) -> Any:
        seen.append(("detail", scopes.session_scope()))
        return real_detail(*args)

    monkeypatch.setattr(communication_services, "ingest", ingest)
    monkeypatch.setattr(decision_selectors, "communication_detail", detail)
    created = client.post("/api/v1/communications?wait=0.2", _body(1), content_type=JSON)
    assert created.status_code in (201, 202), created.json()
    uploaded = client.post(
        "/api/v1/communications/upload?wait=0.2",
        {"file": _upload(), "product_code": "gold-card", "phone": "+91 98765 10002"},
    )
    assert uploaded.status_code in (201, 202), uploaded.json()
    held = (str(alpha.org.pk), "org")
    assert seen == [("ingest", held), ("detail", held), ("ingest", held), ("detail", held)]
    with tenancy.org_scope(alpha.org.pk):
        assert Communication.objects.count() == 3  # the tenant's own, and the two created


def _upload() -> Any:
    from django.core.files.uploadedfile import SimpleUploadedFile

    return SimpleUploadedFile("call.txt", (scopes.TEXT + " Reference 2.").encode(), "text/plain")


def test_2_an_api_keys_scope_reaches_an_async_view_under_the_async_handler(
    tenants: tuple[scopes.Tenant, scopes.Tenant], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The path an integrator takes on a deployed server: the async handler, the sync
    middleware adapted around it, Ninja's key auth run through `sync_to_async`, and an async
    view. The scope the key enters reaches the view's own calls and its polls, and nothing
    of it is left once the request is over."""
    _, bravo = tenants
    with tenancy.org_scope(bravo.org.pk):
        key = issue_api_key(
            org=bravo.org, name="sdk", scopes=["communications.ingest"], created_by=None
        )
    held: list[tuple[str, str]] = []
    real_ingest = communication_services.ingest

    def ingest(**kwargs: Any) -> Any:
        held.append(scopes.session_scope())
        return real_ingest(**kwargs)

    monkeypatch.setattr(communication_services, "ingest", ingest)

    async def submit() -> tuple[int, str]:
        client = AsyncClient()
        bearer = {"Authorization": f"Bearer {key.secret}"}
        created = await client.post(
            "/api/v1/communications?wait=0.1", _body(9), content_type=JSON, headers=bearer
        )
        assert created.status_code in (201, 202), created.json()
        listed = await client.get("/api/v1/communications", headers=bearer)
        assert listed.status_code == 200, listed.json()
        ids = [item["id"] for item in listed.json()["data"]["items"]]
        return created.status_code, ",".join(sorted(ids))

    with tenancy.no_scope():  # the server's thread holds no scope of its own
        status, listed = async_to_sync(submit)()
        assert scopes.session_scope() == ("", "") and tenancy.current_scope() == tenancy.NO_SCOPE
    assert status in (201, 202)
    assert held == [(str(bravo.org.pk), "org")]
    with tenancy.org_scope(bravo.org.pk):
        own = sorted(str(pk) for pk in scopes.seen())
    assert listed == ",".join(own) and len(own) == 2  # the tenant's own, and the one it sent


def test_2_a_streams_reads_run_after_the_middleware_returned(
    tenants: tuple[scopes.Tenant, scopes.Tenant], monkeypatch: pytest.MonkeyPatch
) -> None:
    """`batches_events` answers with a stream that is read after the view and the middleware
    have returned, so the request's scope is gone by then: each read enters the
    organization's scope itself, and sees the batch."""
    alpha, _ = tenants
    with tenancy.org_scope(alpha.org.pk):
        batch = create_batch(
            actor=alpha.owner,
            defaults=BatchDefaults(),
            records=[RecordFields.model_validate(record(1))],
            finalize=True,
        )
    reads: list[tuple[str, str]] = []
    real = communications_api._snapshot

    def snapshot(org: Any, batch_id: uuid.UUID) -> Any:
        reads.append(scopes.session_scope())
        return real(org, batch_id)

    monkeypatch.setattr(communications_api, "_snapshot", snapshot)
    monkeypatch.setattr(sse, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(sse, "STREAM_SECONDS", 0.2)

    async def read() -> str:
        client = AsyncClient()
        await sync_to_async(client.force_login)(alpha.owner.user)
        response = await client.get(f"/api/v1/batches/{batch.pk}/events")
        assert response.status_code == 200
        text = ""
        async for chunk in response.streaming_content:  # type: ignore[attr-defined]
            text += chunk.decode() if isinstance(chunk, bytes) else chunk
        return text

    with tenancy.no_scope():  # whoever consumes the stream holds no scope, as the server does
        body = async_to_sync(read)()
        assert scopes.session_scope() == ("", "")  # and each read left none behind
    assert "event: progress" in body
    assert len(reads) >= 3, "the stream read the batch again after the view returned"
    assert set(reads) == {(str(alpha.org.pk), "org")}


SPIKE_QUEUE = "tenancy-spike"
probe: contextvars.ContextVar[str] = contextvars.ContextVar("tenancy_spike_probe", default="unset")
spike_app = DjangoApp(connector=app.connector)
observed: list[tuple[str, str, bool]] = []
checkouts: list[int] = []


@spike_app.task(name="tenancy_spike.observe", queue=SPIKE_QUEUE)
def observe(mark: str) -> None:
    """What a job's thread starts with: the probe, the scope, and whether Procrastinate's
    cleanup left it without a connection. Then it changes both, to show the next job that
    nothing of it is handed on."""
    observed.append((probe.get(), tenancy.current_scope().kind, connection.connection is None))
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    probe.set(f"changed by {mark}")


def _run_spike_worker() -> None:
    connector = app.connector
    assert isinstance(connector, DjangoConnector)
    with spike_app.replace_connector(connector.get_worker_connector()):
        spike_app.run_worker(
            queues=[SPIKE_QUEUE],
            wait=False,
            install_signal_handlers=False,
            listen_notify=False,
            concurrency=1,
        )


def test_2_a_jobs_thread_starts_with_a_copy_of_the_workers_context(
    transactional_db: None, clean_queue: None
) -> None:
    """Procrastinate runs a sync task through `sync_to_async(thread_sensitive=False)`, which
    copies the caller's context into the task's thread: a scope the worker's process had
    would be every job's (so `scoring_worker` enters none). What a job changes stays in its
    copy. And its cleanup closes Django's connection before and after each task, so a job's
    first query is a checkout (fact 3)."""
    observed.clear()
    checkouts.clear()

    def count(sender: object, connection: Any, **kwargs: object) -> None:
        checkouts.append(1)

    observe.defer(mark="first")
    observe.defer(mark="second")
    connection_created.connect(count)
    try:
        token = probe.set("the worker's")
        try:
            with tenancy.system_scope("the spike's worker: what a job inherits"):
                _run_spike_worker()
            assert probe.get() == "the worker's"  # nothing a job changed came back
        finally:
            probe.reset(token)
    finally:
        connection_created.disconnect(count)
    assert observed == [("the worker's", "system", True), ("the worker's", "system", True)]
    assert len(checkouts) >= 2, "each job's first query took a connection"


# ---- 3. the pool's reset and the checkout signal ----------------------------------------------


def test_3_django_hands_reset_to_the_pool_and_a_returned_connection_is_cleared(
    transactional_db: None,
) -> None:
    """`OPTIONS["pool"]` reaches psycopg's `ConnectionPool` as keyword arguments, `reset`
    included; the pool runs it when a connection comes back, before anyone can take it."""
    pool = connection.pool  # type: ignore[attr-defined]  # the PostgreSQL backend's
    assert pool is not None and pool._reset is clear_session
    with tenancy.system_scope("the spike: a session that holds a scope"):
        pid = scopes.backend_pid()
        assert scopes.session_scope() == ("", "system")
        connection.close()  # handed back while the scope is still entered
        held: list[tuple[str, str]] = []

        def returned() -> bool:
            """The same session taken straight from the pool: layer 1 is not in the way."""
            raw = pool.getconn()
            try:
                if raw.info.backend_pid != pid:
                    return False
                row = raw.execute(
                    "SELECT current_setting('app.org_id', true), current_setting('app.scope', true)"
                ).fetchone()
                held.append((str(row[0]), str(row[1])))
                return True
            finally:
                pool.putconn(raw)

        wait_until(returned, timeout=10, what="the returned connection")
    assert held == [("", "")]


def test_3_every_checkout_sends_connection_created(transactional_db: None) -> None:
    """With a pool, `connect()` is a checkout, and Django sends `connection_created` on
    every one: the same session, taken twice, is announced twice."""
    announced: list[int] = []

    def note(sender: object, connection: Any, **kwargs: object) -> None:
        announced.append(connection.connection.info.backend_pid)

    connection.close()
    connection_created.connect(note)
    try:
        for _ in range(3):
            scopes.backend_pid()
            connection.close()
            time.sleep(0.05)  # the pool's worker puts it back
    finally:
        connection_created.disconnect(note)
    assert len(announced) == 3


# ---- 4. a SET that a rollback undid ----------------------------------------------------------


def test_4_postgres_undoes_a_set_made_in_a_transaction_that_rolls_back(
    transactional_db: None,
) -> None:
    """The fact itself, on the driver alone: `set_config(..., false)` is a session setting,
    and still a rollback of the transaction or the savepoint it was made in undoes it."""
    connection.ensure_connection()
    raw = connection.connection
    read = "SELECT current_setting('app.scope', true)"
    raw.execute("SELECT set_config('app.scope', 'before', false)")
    with pytest.raises(RuntimeError), transaction.atomic():
        raw.execute("SELECT set_config('app.scope', 'inside', false)")
        assert raw.execute(read).fetchone()[0] == "inside"
        raise RuntimeError
    assert raw.execute(read).fetchone()[0] == "before"
    with transaction.atomic():
        raw.execute("SAVEPOINT spike")
        raw.execute("SELECT set_config('app.scope', 'in the savepoint', false)")
        raw.execute("ROLLBACK TO SAVEPOINT spike")
        assert raw.execute(read).fetchone()[0] == "before"
        raw.execute("SAVEPOINT kept")
        raw.execute("SELECT set_config('app.scope', 'released', false)")
        raw.execute("RELEASE SAVEPOINT kept")
        assert raw.execute(read).fetchone()[0] == "released"  # a release keeps it
    assert raw.execute(read).fetchone()[0] == "released"  # and so does the commit
    connection.close()  # the next checkout starts from the thread's scope again


def test_4_the_next_statement_runs_in_the_scope_after_a_rollback_undid_the_set(
    tenants: tuple[scopes.Tenant, scopes.Tenant],
) -> None:
    """The scope is entered inside a transaction, and inside a savepoint, that then rolls
    back while the scope is still entered: Postgres put the session back, the record of
    what was applied is no longer trusted, and the next statement applies the scope first.
    After a savepoint that statement is Django's own `RELEASE`."""
    alpha, _ = tenants
    held = (str(alpha.org.pk), "org")
    with tenancy.no_scope():
        for savepoint in (False, True):
            outer = transaction.atomic() if savepoint else None
            if outer is not None:
                outer.__enter__()
            block = transaction.atomic()
            block.__enter__()
            scope = tenancy.org_scope(alpha.org.pk)
            scope.__enter__()
            try:
                assert scopes.seen() == {alpha.communication.pk}
                transaction.set_rollback(True)
                block.__exit__(None, None, None)  # the SET is undone with it
                # What Postgres holds now: nothing after a transaction; after a savepoint
                # the scope again, applied before the `RELEASE` that followed its rollback.
                assert scopes.session_scope() == (held if savepoint else ("", ""))
                assert scopes.seen() == {alpha.communication.pk}  # never in another scope
                assert scopes.session_scope() == held
            finally:
                scope.__exit__(None, None, None)
                if outer is not None:
                    outer.__exit__(None, None, None)
            assert scopes.seen() == set()
            assert scopes.session_scope() == ("", "")


# ---- 5. the execute_wrapper ------------------------------------------------------------------


def test_5_the_check_costs_no_round_trip_while_the_session_is_in_step(
    tenants: tuple[scopes.Tenant, scopes.Tenant], monkeypatch: pytest.MonkeyPatch
) -> None:
    alpha, _ = tenants
    applied: list[tuple[str, str]] = []
    real = tenancy._apply

    def counting(wrapper: Any, scope: tenancy.Scope) -> None:
        applied.append(scope.settings)
        real(wrapper, scope)

    monkeypatch.setattr(tenancy, "_apply", counting)
    with tenancy.org_scope(alpha.org.pk):
        assert applied == [(str(alpha.org.pk), "org")]
        for _ in range(200):
            assert Communication.objects.count() == 1
        with transaction.atomic():
            for _ in range(200):
                assert Communication.objects.count() == 1
        assert applied == [(str(alpha.org.pk), "org")]  # entering was the only statement


def _in_another_scope(org_id: uuid.UUID) -> set[uuid.UUID]:
    """A statement on this thread's connection from a context whose scope was never applied
    to it: what a scope entered on the event loop looks like to the thread."""

    def run() -> set[uuid.UUID]:
        tenancy._scope.set(tenancy.Scope(kind=tenancy.ORG, org_id=org_id))
        return scopes.seen()

    return contextvars.copy_context().run(run)


def test_5_a_known_difference_is_repaired_in_production_and_fails_in_the_suite(
    tenants: tuple[scopes.Tenant, scopes.Tenant], rendered_logs: Any
) -> None:
    alpha, bravo = tenants
    with tenancy.org_scope(alpha.org.pk):
        assert scopes.seen() == {alpha.communication.pk}
        with pytest.raises(tenancy.ScopeOutOfStepError):
            _in_another_scope(bravo.org.pk)  # the suite's settings: a difference fails
        assert tenancy.out_of_step.pop() == ((str(alpha.org.pk), "org"), (str(bravo.org.pk), "org"))
        with override_settings(TENANCY_FAIL_OUT_OF_STEP=False):
            # A deployment's settings: the statement runs in the thread's scope, never the
            # session's, and the repair is logged (and kept in no list that could grow).
            assert _in_another_scope(bravo.org.pk) == {bravo.communication.pk}
        assert tenancy.out_of_step == []
        with pytest.raises(tenancy.ScopeOutOfStepError):
            scopes.seen()  # back in alpha's context, the session holds bravo's
        tenancy.out_of_step.clear()
        with override_settings(TENANCY_FAIL_OUT_OF_STEP=False):
            assert scopes.seen() == {alpha.communication.pk}
        tenancy.out_of_step.clear()
    [repaired, _again] = rendered_logs.named("tenancy_scope_repaired")
    assert repaired["held"] == "org" and repaired["wanted"] == "org"

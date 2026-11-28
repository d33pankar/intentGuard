"""The pool never hands a session on with a scope (ADR-0039).

The scope is a session setting, and the pool gives one session to many threads in turn.
Three things stand between one tenant's session and the next thread: the pool's `reset`
clears a connection that comes back, a connection that cannot be cleared is discarded, and
every checkout applies the scope of the thread that takes it. Each is shown here on the
pool Django runs, and the last on a pool of one session that two threads in two
organizations' scopes take in turn."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

import psycopg
import pytest
from django.db import connection, connections, transaction
from psycopg_pool import ConnectionPool

from intentguard.core import tenancy
from intentguard.core.tenancy_session import SET_SCOPE, ScopeNotClearedError, clear_session
from support import tenancy as scopes
from support.subprocess_worker import wait_until

if TYPE_CHECKING:
    from conftest import Race, RenderedLogs

pytestmark = pytest.mark.django_db(transaction=True)

READ = "SELECT current_setting('app.org_id', true), current_setting('app.scope', true)"


def _pool() -> ConnectionPool[Any]:
    pool = connection.pool  # type: ignore[attr-defined]  # the PostgreSQL backend's
    assert isinstance(pool, ConnectionPool)
    return pool


def _held_by(pool: ConnectionPool[Any], pid: int) -> list[tuple[str, str]]:
    """What the session `pid` holds once it is back in the pool, read straight from the
    pool so no checkout of Django's stands in the way."""
    held: list[tuple[str, str]] = []

    def returned() -> bool:
        raw = pool.getconn()
        try:
            if raw.info.backend_pid != pid:
                return False
            row = raw.execute(READ).fetchone()
            held.append((str(row[0] or ""), str(row[1] or "")))
            return True
        finally:
            pool.putconn(raw)

    wait_until(returned, timeout=10, what=f"session {pid} to come back to the pool")
    return held


def _alive(pid: int) -> bool:
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM pg_stat_activity WHERE pid = %s", [pid])
        return bool(cursor.fetchone()[0])


def test_the_pool_is_given_the_reset() -> None:
    assert _pool()._reset is clear_session


def test_a_connection_returned_in_one_scope_is_checked_out_with_none() -> None:
    org_id = uuid.uuid4()
    with tenancy.org_scope(org_id):
        pid = scopes.backend_pid()
        assert scopes.session_scope() == (str(org_id), "org")
        connection.close()  # back to the pool while the scope is still entered
        assert _held_by(_pool(), pid) == [("", "")]  # the reset cleared it
    connection.close()

    def taken_with_no_scope() -> tuple[int, tuple[str, str]]:
        try:
            return scopes.backend_pid(), scopes.session_scope()
        finally:
            connection.close()

    # A thread nobody gave a scope takes it: the checkout applies none.
    seen: list[tuple[int, tuple[str, str]]] = []
    thread = threading.Thread(
        target=lambda: seen.append(taken_with_no_scope()), context=scopes.empty_context()
    )
    thread.start()
    thread.join(10)
    assert [held for _, held in seen] == [("", "")]


def test_a_checkout_applies_the_takers_scope_whatever_the_session_held() -> None:
    """Layer 1 alone: the session comes back holding another organization's scope (as if
    the reset had not run), and the thread that takes it still starts in its own."""
    pool = _pool()
    theirs, mine = uuid.uuid4(), uuid.uuid4()
    connection.close()
    raw = pool.getconn()
    pid = raw.info.backend_pid
    raw.execute(SET_SCOPE, (str(theirs), "org"))
    pool._reset = None  # nothing clears it on the way back
    try:
        pool.putconn(raw)
        with tenancy.org_scope(mine):
            for _ in range(20):  # until this thread is handed that very session
                if scopes.backend_pid() == pid:
                    break
                connection.close()
            assert scopes.backend_pid() == pid
            assert scopes.session_scope() == (str(mine), "org")
    finally:
        pool._reset = clear_session
        connection.close()


def test_a_connection_whose_reset_fails_is_discarded(rendered_logs: RenderedLogs) -> None:
    pool = _pool()

    def failing(raw: psycopg.Connection[Any]) -> None:
        raise ScopeNotClearedError("the session's scope could not be cleared")

    with tenancy.org_scope(uuid.uuid4()):
        pid = scopes.backend_pid()
        pool._reset = failing
        try:
            connection.close()
            wait_until(lambda: not _alive(pid), timeout=10, what="the session to be closed")
        finally:
            pool._reset = clear_session
    assert scopes.backend_pid() != pid
    assert "error resetting connection: the session's scope could not be cleared" in (
        rendered_logs.text
    )


def test_the_reset_refuses_a_connection_it_cannot_clear_with_a_fixed_message() -> None:
    """The pool logs what the reset raises, and a driver's message may not be logged
    (ADR-0015): the error is ours, with fixed words."""
    connection.ensure_connection()
    raw = psycopg.connect(connection.connection.info.dsn, password=_password(), autocommit=True)
    raw.close()
    with pytest.raises(ScopeNotClearedError) as refused:
        clear_session(raw)
    assert str(refused.value) == "the session's scope could not be cleared"


def _password() -> str:
    return str(connection.settings_dict["PASSWORD"])


def test_a_connection_handed_back_inside_a_transaction_is_cleared_all_the_same() -> None:
    """Closed inside `atomic()`, the connection goes back with autocommit off; the pool
    rolls its transaction back and the reset commits its own statement, which a rollback
    would undo."""
    org_id = uuid.uuid4()
    pid = 0
    with tenancy.org_scope(org_id):
        try:
            with transaction.atomic():
                pid = scopes.backend_pid()
                with connection.cursor() as cursor:
                    cursor.execute("SELECT 1")
                connection.close()
        finally:
            connection.close()
        assert _held_by(_pool(), pid) == [("", "")]


@pytest.fixture
def pool_of_two() -> Iterator[ConnectionPool[Any]]:
    """Django's pool replaced by one of two sessions: the test's thread keeps one (the race
    reads `pg_stat_activity` on it), so the racing threads have one session between them.
    Django's own pool is put back before anything else of the test is torn down."""
    connection.close()
    wrapper = connections[connection.alias]
    parameters = wrapper.get_connection_params()
    parameters["autocommit"] = True
    pool: ConnectionPool[Any] = ConnectionPool(
        kwargs=parameters,
        open=False,
        min_size=2,
        max_size=2,
        reset=clear_session,
        configure=wrapper._configure_connection,  # type: ignore[attr-defined]
    )
    pools = type(wrapper)._connection_pools  # type: ignore[attr-defined]
    djangos = pools[wrapper.alias]
    pools[wrapper.alias] = pool
    pool.open(wait=True)
    try:
        yield pool
    finally:
        connection.close()
        pools[wrapper.alias] = djangos
        pool.close()


@pytest.mark.usefixtures("clean_queue")
def test_two_threads_in_two_scopes_on_one_session_never_read_each_others_rows(
    race: Race, request: pytest.FixtureRequest
) -> None:
    alpha, bravo = scopes.two_tenants()
    request.getfixturevalue("pool_of_two")  # after the rows exist, on Django's own pool
    test_pid = scopes.backend_pid()  # the test's thread keeps this one
    pids: set[int] = set()
    rounds = 40

    def work(tenant: scopes.Tenant, other: scopes.Tenant) -> int:
        with tenancy.org_scope(tenant.org.pk):
            for _ in range(rounds):
                pids.add(scopes.backend_pid())
                assert scopes.seen() == {tenant.communication.pk}
                assert other.communication.pk not in scopes.seen()
                connection.close()  # the other thread takes the session next
        return rounds

    outcomes = race.run(lambda: work(alpha, bravo), lambda: work(bravo, alpha))
    assert outcomes == [rounds, rounds], outcomes
    assert len(pids) == 1 and test_pid not in pids, "the two threads shared one session"

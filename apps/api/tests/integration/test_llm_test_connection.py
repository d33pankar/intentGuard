"""A credential's test holds no pooled database connection while it waits for the provider
(ADR-0036, fix round 3).

The API's pool holds a few connections (`database_pool_max`, 8). A test call waits on the
provider for up to its budget (90 s); had it kept its request's connection meanwhile, eight
slow tests would take the whole pool and every other request would queue behind them.
`try_credential` reads, hands its connection back (`core.db.release_connection`), waits,
and writes its call row and event on a connection of its own. The pool's own counters show
it, during a mocked call held open."""

from __future__ import annotations

import threading
import time
from typing import Any, cast

import httpx
import pytest
from django.db import connection, connections

from intentguard.audit.models import AuditEvent
from intentguard.communications.models import LlmCall
from intentguard.communications.services import try_credential
from intentguard.core.db import release_connection
from intentguard.orgs.models import Membership
from support.llm import Provider, answering, credential

WAIT = 10.0


def _checked_out(stats: dict[str, Any]) -> int:
    """Connections in use: those the pool made, less those it holds idle."""
    return int(stats["pool_size"]) - int(stats["pool_available"])


def _settled(pool: Any, at_most: int, within: float = 5.0) -> int:
    """The connections in use once the pool's books have caught up with the returns just
    made (its accounting lags a moment behind a `close()`), or what they still are after
    `within` seconds: a call that held its connection never gets down to `at_most`."""
    deadline = time.monotonic() + within
    used = _checked_out(pool.get_stats())
    while used > at_most and time.monotonic() < deadline:
        time.sleep(0.02)
        used = _checked_out(pool.get_stats())
    return used


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("llm_enabled", "clean_queue")
def test_a_slow_test_call_holds_no_pool_slot(owner: Membership, provider: Provider) -> None:
    pool = cast(Any, connections["default"]).pool
    chosen = credential(owner)
    entered, release = threading.Event(), threading.Event()

    def slow(request: httpx.Request) -> httpx.Response:
        entered.set()
        assert release.wait(WAIT), "the test never released the call"
        return answering(request)

    provider.handler = slow
    outcome: list[str] = []

    def run() -> None:
        try:
            outcome.append(try_credential(actor=owner, credential_id=chosen.pk).outcome)
        finally:
            connections.close_all()  # a request's thread gives its connection back as it ends

    before = _checked_out(pool.get_stats())
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    try:
        assert entered.wait(WAIT), "the call never reached its provider"
        during = _settled(pool, before)
    finally:
        release.set()
        worker.join(WAIT)

    assert not worker.is_alive() and outcome == ["ok"]
    assert during == before  # the waiting call holds none: the test's own connection only
    assert LlmCall.objects.get().purpose == "test"  # and it wrote its row, on a new one
    assert AuditEvent.objects.filter(action="llm_credential.tested").count() == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("llm_enabled", "clean_queue")
def test_a_pool_of_slow_tests_leaves_room_for_every_other_request(
    owner: Membership, provider: Provider
) -> None:
    """As many slow tests as the pool has connections, held open at once: a request that
    needs a connection of its own still gets one at once."""
    pool = cast(Any, connections["default"]).pool
    chosen = credential(owner)
    slow_tests = int(pool.max_size)
    entered = threading.Semaphore(0)
    release = threading.Event()

    def slow(request: httpx.Request) -> httpx.Response:
        entered.release()
        assert release.wait(WAIT), "the test never released the calls"
        return answering(request)

    provider.handler = slow
    workers = []

    def run() -> None:
        try:
            try_credential(actor=owner, credential_id=chosen.pk)
        finally:
            connections.close_all()

    before = _checked_out(pool.get_stats())  # the test's own, and any a neighbour left
    for _ in range(slow_tests):
        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        workers.append(worker)
    try:
        for _ in range(slow_tests):
            assert entered.acquire(timeout=WAIT), "a call never reached its provider"
        # Eight calls are in flight, and no connection is out for any of them.
        assert _settled(pool, before) <= before
        assert pool.get_stats().get("requests_waiting", 0) == 0
        with connection.cursor() as cursor:  # a request meanwhile: no wait for a slot
            cursor.execute("SELECT 1")
            assert cursor.fetchone() == (1,)
    finally:
        release.set()
        for worker in workers:
            worker.join(WAIT)

    assert LlmCall.objects.filter(purpose="test").count() == slow_tests


@pytest.mark.django_db
@pytest.mark.usefixtures("llm_enabled")
def test_a_caller_inside_a_transaction_keeps_its_connection(
    owner: Membership, provider: Provider
) -> None:
    """A transaction that holds the connection (a test's, a caller's) is not the call's to
    end: it is left open and the call goes on inside it."""
    chosen = credential(owner)
    assert connection.in_atomic_block
    assert release_connection() is False

    trial = try_credential(actor=owner, credential_id=chosen.pk)

    assert trial.outcome == "ok" and LlmCall.objects.filter(purpose="test").count() == 1
    assert connection.in_atomic_block and connection.connection is not None

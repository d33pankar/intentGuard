from __future__ import annotations

import contextvars
import logging
import threading
import time
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING, Any

import httpx
import psycopg
import pytest
import structlog
from django.db import connection
from django.test import Client, override_settings
from ninja.testing import TestClient

from intentguard.accounts.models import User
from intentguard.api.v1 import api
from intentguard.catalog.models import Product
from intentguard.communications.services import llm as llm_call_path
from intentguard.core import tenancy
from intentguard.core.secrets import new_key
from intentguard.domain.egress import parse_allowlist
from intentguard.orgs.models import Membership, Organization, Role
from intentguard.orgs.services import create_organization
from support.llm import ANTHROPIC_HOST, GOOGLE_HOST, Provider
from support.llm import HOST as LLM_HOST
from support.roles import (
    RuntimeRoleError,
    apply_runtime_grants,
    connect_as_runtime,
    gate_problem,
)
from support.worker import clear_queue

if TYPE_CHECKING:
    from support.provider_batches import FakeBatches

PASSWORD = "correct-horse-battery-staple"
RACE_WAIT = 10.0  # seconds before a stuck race fails the test instead of hanging it


# ---- the suite's database role (ADR-0038) ---------------------------------------------


@pytest.fixture(scope="session")
def _database_role_gate() -> None:
    """The suite runs as the schema owner, never as a role that skips row security: not a
    superuser, not BYPASSRLS. One clear line and an exit, so a run as the bootstrap superuser
    can never pass for a run that tested the database's own rules. Not autouse: the
    `django_db_setup` below depends on it, so every route to the database passes through it
    (a test run alone, `runtime_connection`, a fixture that takes the blocker) and a session of
    unit tests needs no database."""
    problem = gate_problem()
    if problem is not None:
        pytest.exit(problem, returncode=1)


@pytest.fixture(scope="session")
def django_db_setup(_database_role_gate: None, django_db_setup: None) -> None:
    """pytest-django's own setup, after the gate (the gate reads the cluster before the test
    database is made, and refuses one an earlier run made as another role)."""


@pytest.fixture(scope="session")
def runtime_grants(django_db_setup: None, django_db_blocker: Any) -> None:
    """The runtime role's grants in the test database: the script's own `grants.sql`, run as
    the owner, so a test as `intentguard_app` meets what a deployment has."""
    with django_db_blocker.unblock():
        apply_runtime_grants()


@pytest.fixture
def runtime_connection(runtime_grants: None) -> Iterator[psycopg.Connection[Any]]:
    """A second connection to the test database as the runtime role (autocommit). It always
    logs in as `intentguard_app` and is checked before a test sees it: a stale DATABASE_URL
    exits the session with one line instead of letting a test run as someone else. It sees
    only what the tests above committed, so a test that needs rows uses
    `django_db(transaction=True)`."""
    try:
        conn = connect_as_runtime()
    except RuntimeRoleError as exc:
        pytest.exit(str(exc), returncode=1)
    try:
        yield conn
    finally:
        conn.close()


# ---- the tenancy scope (ADR-0039) --------------------------------------------------------
# Every process starts with no scope, the suite's included: the test settings define none,
# and the worker subprocess some tests start with those settings must start with none, or it
# would hide the job that forgot its own. A test's own work is nobody's request and nobody's
# job, so it runs in system scope, entered for the test and left after it.

TEST_SCOPE = "a test's own work: its fixtures, its body and their teardown"
THREAD_START = threading.Thread.start


def pytest_sessionstart(session: pytest.Session) -> None:
    """The process holds no scope before any test enters one: nothing at import, and no
    setting, gave it one."""
    if tenancy.current_scope() != tenancy.NO_SCOPE:
        pytest.exit("the test process began with a tenancy scope; none may be a default", 1)


def scope_context() -> contextvars.Context:
    """An empty context that holds the calling thread's tenancy scope and nothing else: what
    a thread a test starts begins with. Only the scope travels: a permit, a throttle's note
    or a log binding of the starter's stays where it is, as in a plain thread."""
    context = contextvars.Context()
    context.run(tenancy._scope.set, tenancy.current_scope())
    return context


def _start_in_the_starters_scope(thread: threading.Thread) -> None:
    """A thread a test starts keeps the scope of the test that started it. A plain thread
    begins with an empty context, so the calls many tests run on threads of their own
    (racing ingests, a job beside a request) would be made with no scope and see no row. A
    thread given a context of its own (`threading.Thread(context=...)`) keeps that one, and
    a deployment's processes keep the default: there a thread nobody gave a scope has none.

    The patch cannot tell a test's thread from one live code starts, so the suite would not
    see live code read tenant rows on a new thread, where a deployment gives it no scope and
    no row. `tests/unit/test_thread_reach.py` guards that: every place under `src/` that
    starts a thread or hands work to an executor is on its list, with what runs there."""
    if getattr(thread, "_context", None) is None:
        thread._context = scope_context()  # type: ignore[attr-defined]
    THREAD_START(thread)


@pytest.fixture(autouse=True)
def _tenancy_scope(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """System scope for the test, and no session left holding another scope than its
    thread's: a difference the `execute_wrapper` met fails the test, whoever caught the
    error it raised. `pytest_collection_modifyitems` puts this fixture first, so it also
    covers the other fixtures' set-up and teardown (pytest-django's `check_constraints`
    runs the deferred constraint triggers, which read under the session's scope)."""
    monkeypatch.setattr(threading.Thread, "start", _start_in_the_starters_scope)
    tenancy.out_of_step.clear()
    with tenancy.system_scope(TEST_SCOPE):
        yield
    met = list(tenancy.out_of_step)
    tenancy.out_of_step.clear()
    assert not met, f"a session held another scope than its thread's (held, wanted): {met}"


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """`_tenancy_scope` before every other fixture of a test, pytest-django's included."""
    for item in items:
        names = getattr(item, "fixturenames", None)
        if names is not None and "_tenancy_scope" in names:
            names.remove("_tenancy_scope")
            names.insert(0, "_tenancy_scope")


class RenderedLogs(logging.Handler):
    """Every record as the configured formatter renders it, and each structlog event."""

    def __init__(self, formatter: logging.Formatter) -> None:
        super().__init__(level=logging.DEBUG)
        self.setFormatter(formatter)
        self.lines: list[str] = []
        self.events: list[dict[str, object]] = []

    def emit(self, record: logging.LogRecord) -> None:
        if isinstance(record.msg, dict):
            self.events.append(dict(record.msg))
        self.lines.append(self.format(record))

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    def named(self, event: str) -> list[dict[str, object]]:
        """The structlog events called `event`, in the order they were logged."""
        return [logged for logged in self.events if logged.get("event") == event]


@pytest.fixture
def rendered_logs() -> Iterator[RenderedLogs]:
    """Everything logged during the test, at every level, as the project's structlog
    formatter renders it (third-party loggers included).

    caplog cannot vouch for what the logs contain. A structlog record's message holds
    `exc_info=True`, not the exception, so a leak inside an exception message never
    shows in it; and caplog's own formatter renders tracebacks the stdlib way, not as
    `render_exception` does. This handler formats each record with the configured
    formatter when it is emitted, while a `log.exception` still handles its exception.
    """
    root = logging.getLogger()
    formatter = next(
        (
            handler.formatter
            for handler in root.handlers
            if isinstance(handler.formatter, structlog.stdlib.ProcessorFormatter)
        ),
        None,
    )
    assert formatter is not None, "configure_logging puts a ProcessorFormatter on the root"
    capture = RenderedLogs(formatter)
    level = root.level
    root.addHandler(capture)
    root.setLevel(logging.DEBUG)
    try:
        yield capture
    finally:
        root.removeHandler(capture)
        root.setLevel(level)


class Race:
    """Runs calls at once, each on its own thread and database connection.

    A test patches a step of the code under test to call `hold` first. A call that
    reaches `hold` waits there until every call is held, waits for a lock that another
    transaction holds, or has finished; then the held calls go on, and a `hold` reached
    after that lets its call straight through. Held between its read and its write, a
    call lets the others read before it writes, unless a row lock makes them wait for
    its transaction and then read what it committed. `held` counts the holds reached,
    and `lock_waits` the connections that were waiting for a lock when the held calls
    went on.
    """

    def __init__(self) -> None:
        self.held = 0
        self.lock_waits = 0
        self._counting = threading.Lock()
        self._go = threading.Event()

    def hold(self) -> None:
        with self._counting:
            self.held += 1
        assert self._go.wait(RACE_WAIT), "the race never let this call go"

    def run(self, *calls: Callable[[], object], in_turn: bool = False) -> list[object]:
        """What each call returned or raised, in the calls' order. With `in_turn` a
        call starts only once those before it are held, waiting or finished."""
        outcomes: list[object] = [None] * len(calls)
        # Each racing call keeps the tenancy scope of the test that made it: its thread
        # starts with a context that holds that scope (one context per thread).
        threads = [
            threading.Thread(
                target=_record, args=(call, outcomes, index), daemon=True, context=scope_context()
            )
            for index, call in enumerate(calls)
        ]
        for started, thread in enumerate(threads, start=1):
            thread.start()
            if in_turn or started == len(threads):
                self._settle(threads[:started])
        self._go.set()
        for thread in threads:
            thread.join(RACE_WAIT)
        assert not any(thread.is_alive() for thread in threads), "a racing call is stuck"
        return outcomes

    def _settle(self, threads: list[threading.Thread]) -> None:
        deadline = time.monotonic() + RACE_WAIT
        while True:
            self.lock_waits = _lock_waiters()
            finished = sum(not thread.is_alive() for thread in threads)
            if self.held + self.lock_waits + finished >= len(threads):
                return
            assert time.monotonic() < deadline, "the racing calls never met"
            time.sleep(0.005)


def _record(call: Callable[[], object], outcomes: list[object], index: int) -> None:
    try:
        outcomes[index] = call()
    except BaseException as exc:
        outcomes[index] = exc
    finally:
        connection.close()  # this thread's connection


def _lock_waiters() -> int:
    """Connections to the test database waiting for a lock that another one holds."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM pg_stat_activity"
            " WHERE datname = current_database() AND wait_event_type = 'Lock'"
            " AND pid <> pg_backend_pid()"
        )
        row = cursor.fetchone()
    assert row is not None
    return int(row[0])


@pytest.fixture
def race() -> Race:
    """A new `Race` for the test: patch the step its calls meet at to call `race.hold()`
    first, then `race.run(...)` the calls."""
    return Race()


@pytest.fixture
def api_client() -> TestClient:
    return TestClient(api)


@pytest.fixture
def user(db: None) -> User:
    return User.objects.create_user(email="owner@example.com", password=PASSWORD)


@pytest.fixture
def org(user: User) -> Organization:
    return create_organization(name="Acme", slug="acme", owner=user)


@pytest.fixture
def owner(user: User, org: Organization) -> Membership:
    return Membership.objects.get(org=org, user=user)


@pytest.fixture
def analyst(org: Organization) -> Membership:
    member = User.objects.create_user(email="analyst@example.com", password=PASSWORD)
    return Membership.objects.create(org=org, user=member, role=Role.ANALYST)


@pytest.fixture
def owner_client(client: Client, user: User, org: Organization) -> Client:
    client.force_login(user)
    return client


@pytest.fixture
def analyst_client(analyst: Membership) -> Client:
    """A separate client: the shared `client` fixture is already the owner's session."""
    second = Client()
    second.force_login(analyst.user)
    return second


@pytest.fixture
def product(owner: Membership) -> Product:
    from intentguard.catalog.services import create_product

    return create_product(actor=owner, code="gold-card", name="Gold Card")


@pytest.fixture
def clean_queue() -> Iterator[None]:
    """An empty queue before the test and after it, also after a failure: the queue's
    tables are unmanaged, so jobs from transactional tests outlive the flush."""
    clear_queue()
    yield
    clear_queue()


# ---- LLM scorers (ADR-0036) -----------------------------------------------------------


@pytest.fixture
def llm_enabled() -> Iterator[None]:
    """A key to seal with and the test provider (and the two vendors' own hosts) on the
    allowlist."""
    with override_settings(
        CREDENTIALS_KEYS=[new_key()],
        LLM_ALLOWED_HOSTS=parse_allowlist(
            [LLM_HOST, ANTHROPIC_HOST, GOOGLE_HOST, "http://llm-stub:8090"]
        ),
    ):
        yield


@pytest.fixture
def llm_calls_allowed() -> Iterator[None]:
    """The test may call a provider, through its mocked transport: the permit a worker's
    `llm` job holds (ADR-0036). Without it the default applies, which is no call at all:
    a test that runs `process_communication` or `score_shadow` on an LLM version asks."""
    with llm_call_path.remote_calls(allowed=True):
        yield


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> Provider:
    """The call path's transport, played by a MockTransport over `Provider`."""
    played = Provider()
    monkeypatch.setattr(llm_call_path, "TRANSPORT", httpx.MockTransport(played))
    return played


@pytest.fixture
def provider_batches(monkeypatch: pytest.MonkeyPatch) -> FakeBatches:
    """A provider's batch interface played in memory (`llm.BATCH_CLIENT` is the fake)."""
    from support.provider_batches import FakeBatches

    fake = FakeBatches()
    monkeypatch.setattr(llm_call_path, "BATCH_CLIENT", fake)
    return fake

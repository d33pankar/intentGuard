"""The guards of the role tests (ADR-0038): a stale `.env` cannot turn them into something
else. With a pre-5.0 DATABASE_URL that names the superuser, the tests that open a second
connection "as the runtime role" once ran `ALTER ROLE ... SUPERUSER` and `DROP TRIGGER` as the
superuser. The connection now always logs in as `intentguard_app`, whatever the URL names, and
is checked before a test sees it; the session gate names the setting that is wrong."""

from __future__ import annotations

from typing import Any

import psycopg
import pytest

from intentguard.core.db_role import OWNER_ROLE, RUNTIME_ROLE
from support import roles

SUPERUSER_ROW = ("intentguard", True, True, True, True, False)


class FakeResult:
    def __init__(self, row: tuple[Any, ...] | None) -> None:
        self.row = row

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.row


class FakeConnection:
    """A connection that answers the identity query with `row` and the database-owner query
    with `holder`, and notes whether it was closed."""

    def __init__(
        self,
        row: tuple[Any, ...] | None = None,
        holder: tuple[Any, ...] | None = None,
    ) -> None:
        self.row, self.holder, self.closed = row, holder, False

    def execute(self, query: str, params: object = None) -> FakeResult:
        return FakeResult(self.holder if "pg_database" in query else self.row)

    def close(self) -> None:
        self.closed = True


class StaleEnv:
    """The `env` of a pre-5.0 `.env`: DATABASE_URL names the bootstrap superuser."""

    @staticmethod
    def database_settings(role: str = "runtime") -> dict[str, object]:
        return {"USER": "intentguard", "PASSWORD": "stale-password"}


@pytest.fixture
def stale_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(roles, "env", StaleEnv)


def connecting(
    monkeypatch: pytest.MonkeyPatch, conn: FakeConnection | Exception
) -> list[dict[str, Any]]:
    """`psycopg.connect` replaced: what it was asked, and `conn` (or the error) as its answer."""
    asked: list[dict[str, Any]] = []

    def connect(**kwargs: Any) -> FakeConnection:
        asked.append(kwargs)
        if isinstance(conn, Exception):
            raise conn
        return conn

    monkeypatch.setattr(psycopg, "connect", connect)
    return asked


@pytest.mark.usefixtures("stale_env")
def test_the_runtime_connection_logs_in_as_the_runtime_role_whatever_the_url_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeConnection(row=roles.RUNTIME_IDENTITY)
    asked = connecting(monkeypatch, fake)
    got: object = roles.connect_as_runtime()
    assert got is fake
    assert asked[0]["user"] == RUNTIME_ROLE
    assert asked[0]["password"] == "stale-password"  # only the password is read from the URL


@pytest.mark.usefixtures("stale_env")
@pytest.mark.parametrize(
    "row",
    [
        SUPERUSER_ROW,
        (RUNTIME_ROLE, True, False, False, False, False),
        (RUNTIME_ROLE, False, True, False, False, False),
        (RUNTIME_ROLE, False, False, True, False, False),
        (RUNTIME_ROLE, False, False, False, True, False),
        (RUNTIME_ROLE, False, False, False, False, True),  # a member of another role
        (OWNER_ROLE, False, False, False, True, False),
        None,
    ],
)
def test_a_connection_that_is_not_the_runtime_role_is_refused_and_closed(
    monkeypatch: pytest.MonkeyPatch, row: tuple[Any, ...] | None
) -> None:
    fake = FakeConnection(row=row)
    connecting(monkeypatch, fake)
    with pytest.raises(roles.RuntimeRoleError, match="DATABASE_URL"):
        roles.connect_as_runtime()
    assert fake.closed


@pytest.mark.usefixtures("stale_env")
def test_a_password_that_does_not_log_in_as_the_runtime_role_names_database_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connecting(monkeypatch, psycopg.OperationalError("password authentication failed"))
    with pytest.raises(roles.RuntimeRoleError, match="DATABASE_URL") as refused:
        roles.connect_as_runtime()
    assert "stale-password" not in str(refused.value)


def test_the_identity_the_tests_expect_is_the_least_a_role_can_be() -> None:
    assert roles.runtime_identity_problem(roles.RUNTIME_IDENTITY) is None
    assert roles.RUNTIME_IDENTITY == (RUNTIME_ROLE, False, False, False, False, False)


@pytest.mark.parametrize(
    ("role", "named"),
    [((True, False, True), "a superuser"), ((False, True, True), "BYPASSRLS")],
)
def test_the_gate_refuses_a_suite_role_that_skips_row_security_and_names_the_setting(
    role: tuple[bool, bool, bool], named: str
) -> None:
    problem = roles._suite_role_problem(FakeConnection(row=role), "intentguard", "test_x")  # type: ignore[arg-type]
    assert problem is not None
    assert named in problem
    assert "OWNER_DATABASE_URL" in problem
    assert "just db-roles" in problem


def test_the_gate_refuses_another_roles_test_database_with_a_command_that_works() -> None:
    admin = FakeConnection(row=(False, False, True), holder=("intentguard",))
    problem = roles._suite_role_problem(admin, OWNER_ROLE, "test_intentguard")  # type: ignore[arg-type]
    assert problem is not None
    assert "'test_intentguard' belongs to 'intentguard'" in problem
    assert "just drop-test-db test_intentguard" in problem
    assert "docker compose" not in problem
    assert "before ADR-0038" in problem  # one of the two ways it can have been made


def test_the_gate_refuses_a_suite_role_that_cannot_create_the_missing_database() -> None:
    admin = FakeConnection(row=(False, False, False), holder=None)
    problem = roles._suite_role_problem(admin, OWNER_ROLE, "test_intentguard")  # type: ignore[arg-type]
    assert problem is not None
    assert "may not create databases" in problem
    assert "OWNER_DATABASE_URL" in problem


def test_the_gate_lets_the_owner_run_with_its_own_database_or_none() -> None:
    mine = FakeConnection(row=(False, False, True), holder=(OWNER_ROLE,))
    none_yet = FakeConnection(row=(False, False, True), holder=None)
    assert roles._suite_role_problem(mine, OWNER_ROLE, "test_x") is None  # type: ignore[arg-type]
    assert roles._suite_role_problem(none_yet, OWNER_ROLE, "test_x") is None  # type: ignore[arg-type]

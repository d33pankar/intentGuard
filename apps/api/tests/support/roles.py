"""The database roles of ADR-0038 as the suite meets them.

The suite connects as the schema owner (`intentguard_owner`): it creates the test database,
owns its tables, and may disable a table's own triggers and truncate. The runtime role
(`intentguard_app`) is what the API and the workers connect as; the tests that need it open a
second connection as that role, after the same `infra/postgres/grants.sql` that makes its
grants in a deployment has run in the test database.

Two guards keep a stale `.env` from turning these tests into something else. The session gate
(`gate_problem`) refuses to start unless the suite's own role is neither a superuser nor
BYPASSRLS and owns its database; the runtime connection (`connect_as_runtime`) always logs in
as `intentguard_app` (only the password comes from DATABASE_URL, never the name) and checks
what it got before any test runs a statement on it.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psycopg
from django.db import connection, connections
from django.db.backends.base.base import BaseDatabaseWrapper
from django.db.utils import ConnectionHandler

from intentguard.config.env import env
from intentguard.core.db_role import OWNER_ROLE, RUNTIME_ROLE

REPO_ROOT = Path(__file__).resolve().parents[4]
GRANTS_SQL = REPO_ROOT / "infra" / "postgres" / "grants.sql"
# What `intentguard_app` is: name, superuser, bypassrls, createrole, createdb, and a member of
# no role (a membership would lend it another role's rights).
RUNTIME_IDENTITY = (RUNTIME_ROLE, False, False, False, False, False)


class RuntimeRoleError(Exception):
    """The runtime connection is not what the tests that use it assume. The message is one
    line that names the setting to change."""


def suite_database_name() -> str:
    """The name Django gives the suite's database: `TEST.NAME`, else `test_` and the
    database's own name (no connection is made)."""
    settings = connections["default"].settings_dict
    return str(settings["TEST"].get("NAME") or f"test_{settings['NAME']}")


def maintenance_connection() -> psycopg.Connection[Any]:
    """A connection as the suite's role to the cluster's `postgres` database, which Django
    itself uses to create the test database; `template1` when `postgres` refuses."""
    settings = connections["default"].settings_dict
    last: psycopg.OperationalError | None = None
    for dbname in ("postgres", "template1"):
        try:
            return psycopg.connect(
                host=settings["HOST"],
                port=settings["PORT"],
                dbname=dbname,
                user=settings["USER"],
                password=settings["PASSWORD"],
                autocommit=True,
                connect_timeout=10,
            )
        except psycopg.OperationalError as exc:
            last = exc
    assert last is not None
    raise last


def _suite_role_problem(admin: psycopg.Connection[Any], user: str, name: str) -> str | None:
    """Why the suite's role may not run the suite, from its own attributes and the test
    database's owner; None when it may."""
    role = admin.execute(
        "SELECT rolsuper, rolbypassrls, rolcreatedb FROM pg_roles WHERE rolname = current_user"
    ).fetchone()
    assert role is not None
    superuser, bypassrls, createdb = role
    if superuser or bypassrls:
        what = "a superuser" if superuser else "a role with BYPASSRLS"
        return (
            f"the suite runs as '{user}', {what}, so it would not test row security: set "
            f"OWNER_DATABASE_URL in .env to {OWNER_ROLE}'s URL (`just db-roles` prints the line)."
        )
    holder = admin.execute(
        "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = %s", [name]
    ).fetchone()
    if holder is None and not createdb:
        return (
            f"the suite's role '{user}' may not create databases, and '{name}' does not exist:"
            f" set OWNER_DATABASE_URL in .env to {OWNER_ROLE}'s URL (`just db-roles` makes the"
            " role, with CREATEDB)."
        )
    if holder is not None and holder[0] != user:
        return (
            f"the test database '{name}' belongs to '{holder[0]}', not to the suite's role "
            f"'{user}', which can neither use nor drop it (it was made by another role: the "
            "superuser before ADR-0038, or the role OWNER_DATABASE_URL named then). Drop it as "
            f"the superuser, once: `just drop-test-db {name}`; the next run creates it as '{user}'."
        )
    return None


def gate_problem() -> str | None:
    """Why this session must not touch the database, or None: the suite's role is neither a
    superuser nor BYPASSRLS, may create its database if it must, and owns an existing one. It
    reads the cluster through a connection of its own, before pytest-django creates anything."""
    user = connections["default"].settings_dict["USER"]
    try:
        admin = maintenance_connection()
    except psycopg.OperationalError as exc:
        return (
            f"the suite cannot connect to the database as '{user}' ({type(exc).__name__}): is it "
            "running (`just db`), and do the roles exist (`just db-roles`)? OWNER_DATABASE_URL in "
            f".env must be {OWNER_ROLE}'s URL."
        )
    with admin:
        return _suite_role_problem(admin, user, suite_database_name())


def apply_runtime_grants() -> None:
    """`infra/postgres/grants.sql`, as the suite's role (the test database's owner), in the
    test database: the runtime role's privileges, and the default privileges for what the
    owner creates later. Idempotent."""
    with connection.cursor() as cursor:
        cursor.execute(GRANTS_SQL.read_text(encoding="utf-8"))


def runtime_identity_problem(row: tuple[Any, ...] | None) -> str | None:
    """Why a connection that says it is the runtime role is not one (`current_user` with its
    superuser, bypassrls, createrole and createdb attributes, and whether it is a member of any
    role); None when it is."""
    if tuple(row or ()) == RUNTIME_IDENTITY:
        return None
    return (
        f"the runtime connection is {row!r}, not {RUNTIME_IDENTITY!r} (name, superuser, "
        "bypassrls, createrole, createdb, member of a role): DATABASE_URL in .env must be "
        f"{RUNTIME_ROLE}'s URL (`just db-roles` prints the line), or a hand-made change to the "
        "role must be undone "
        "(`just db-roles` does)."
    )


def connect_as_runtime() -> psycopg.Connection[Any]:
    """A second connection to the test database as the runtime role (autocommit). The name is
    always `intentguard_app`: only the password comes from DATABASE_URL, so a stale URL that
    names the superuser cannot make the tests that use this connection run as the superuser.
    It is checked before it is returned; a RuntimeRoleError says what is wrong."""
    runtime = env.database_settings(role="runtime")
    try:
        conn = psycopg.connect(
            host=connection.settings_dict["HOST"],
            port=connection.settings_dict["PORT"],
            dbname=connection.settings_dict["NAME"],
            user=RUNTIME_ROLE,
            password=str(runtime["PASSWORD"]),
            autocommit=True,
            connect_timeout=10,
        )
    except psycopg.OperationalError as exc:
        msg = (
            f"the suite cannot log in as {RUNTIME_ROLE} ({type(exc).__name__}): the password in "
            f"DATABASE_URL in .env must be {RUNTIME_ROLE}'s (`just db-roles` prints the line)."
        )
        raise RuntimeRoleError(msg) from None
    row = conn.execute(
        "SELECT current_user, r.rolsuper, r.rolbypassrls, r.rolcreaterole, r.rolcreatedb,"
        " EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.member = r.oid)"
        " FROM pg_roles r WHERE r.rolname = current_user"
    ).fetchone()
    problem = runtime_identity_problem(row)
    if problem is not None:
        conn.close()
        raise RuntimeRoleError(problem)
    return conn


@contextmanager
def runtime_wrapper() -> Iterator[BaseDatabaseWrapper]:
    """A Django connection to the test database as the runtime role, on a handler of its own
    (a global alias would be seen by every test's database setup), so the command and the
    readiness check can be run through it. Needs `runtime_grants`."""
    runtime = env.database_settings(role="runtime")
    settings = copy.deepcopy(connections["default"].settings_dict)
    settings.update({"USER": RUNTIME_ROLE, "PASSWORD": runtime["PASSWORD"], "OPTIONS": {}})
    wrapper = ConnectionHandler({"default": settings})["default"]
    try:
        yield wrapper
    finally:
        wrapper.close()

"""The database roles of ADR-0038, seen from the runtime role's own connection.

`intentguard_app` is what the API and the workers connect as: it reads and writes rows and
changes nothing else. These tests open a second connection to the test database as that role
(after the same `infra/postgres/grants.sql` that makes its grants in a deployment) and try
what it must not do, each statement refused by the database itself, then what it must do,
append-only history included. The suite itself runs as `intentguard_owner`.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest
from django.db import connection
from psycopg.errors import InsufficientPrivilege

from intentguard.core.db_role import OWNER_ROLE, RUNTIME_ROLE
from intentguard.orgs.models import Organization
from support.roles import GRANTS_SQL, apply_runtime_grants

INSUFFICIENT_PRIVILEGE = "42501"
INTEGRITY_CONSTRAINT_VIOLATION = "23000"  # what intentguard_forbid_change() raises

# Every one needs a privilege the runtime role does not have: ownership, CREATE, a superuser's
# setting or the right to alter a role. The tables are ones every database has: `orgs_organization`
# an ordinary one, `catalog_policy` an append-only one with a trigger of its own.
FORBIDDEN = {
    "create a table": "CREATE TABLE ig_role_probe (id integer)",
    "create a schema": "CREATE SCHEMA ig_role_probe",
    "alter a table": "ALTER TABLE orgs_organization ADD COLUMN ig_role_probe integer",
    "drop a table": "DROP TABLE orgs_organization",
    "truncate": "TRUNCATE orgs_organization",
    "truncate an append-only table": "TRUNCATE catalog_policy",
    "disable a table's triggers": "ALTER TABLE catalog_policy DISABLE TRIGGER USER",
    "drop an append-only trigger": "DROP TRIGGER trg_policy_append_only ON catalog_policy",
    "create an index": "CREATE INDEX ig_role_probe ON orgs_organization (id)",
    "set session_replication_role": "SET session_replication_role = replica",
    "make itself bypass row security": f"ALTER ROLE {RUNTIME_ROLE} BYPASSRLS",
    "make itself a superuser": f"ALTER ROLE {RUNTIME_ROLE} SUPERUSER",
}


def test_the_runtime_role_is_the_least_a_role_can_be(
    runtime_connection: psycopg.Connection[Any],
) -> None:
    row = runtime_connection.execute(
        "SELECT rolname, rolsuper, rolbypassrls, rolcreatedb, rolcreaterole, rolreplication,"
        " rolcanlogin FROM pg_roles WHERE rolname = current_user"
    ).fetchone()
    assert row == (RUNTIME_ROLE, False, False, False, False, False, True)


@pytest.mark.django_db
def test_the_suite_runs_as_the_owner_which_is_not_a_superuser() -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT rolname, rolsuper, rolbypassrls, rolcreaterole FROM pg_roles"
            " WHERE rolname = current_user"
        )
        assert cursor.fetchone() == (OWNER_ROLE, False, False, False)


@pytest.mark.parametrize("statement", FORBIDDEN.values(), ids=FORBIDDEN.keys())
def test_the_runtime_role_cannot_change_the_schema_or_skip_the_rules(
    runtime_connection: psycopg.Connection[Any], statement: str
) -> None:
    with pytest.raises(InsufficientPrivilege) as refused:
        runtime_connection.execute(statement)
    assert refused.value.sqlstate == INSUFFICIENT_PRIVILEGE


def test_every_object_of_public_belongs_to_the_owner_and_the_runtime_role_gets_only_rows(
    runtime_connection: psycopg.Connection[Any],
) -> None:
    """Tables get SELECT, INSERT, UPDATE and DELETE and nothing else (a view only SELECT:
    the test below), sequences USAGE, and the runtime role owns nothing, nor does any
    superuser."""
    owners = runtime_connection.execute(
        "SELECT c.relname, pg_get_userbyid(c.relowner) FROM pg_class c"
        " JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')"
        " AND pg_get_userbyid(c.relowner) <> %s",
        [OWNER_ROLE],
    ).fetchall()
    assert owners == []
    routine_owners = runtime_connection.execute(
        "SELECT p.proname, pg_get_userbyid(p.proowner) FROM pg_proc p"
        " JOIN pg_namespace n ON n.oid = p.pronamespace"
        " WHERE n.nspname = 'public' AND pg_get_userbyid(p.proowner) <> %s",
        [OWNER_ROLE],
    ).fetchall()
    assert routine_owners == []
    missing_rows = runtime_connection.execute(
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm')"
        " AND NOT (has_table_privilege(%(role)s, c.oid, 'SELECT')"
        " AND (c.relkind IN ('v', 'm') OR (has_table_privilege(%(role)s, c.oid, 'INSERT')"
        " AND has_table_privilege(%(role)s, c.oid, 'UPDATE')"
        " AND has_table_privilege(%(role)s, c.oid, 'DELETE'))))",
        {"role": RUNTIME_ROLE},
    ).fetchall()
    assert missing_rows == []
    too_much = runtime_connection.execute(
        "SELECT c.relname, p FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace,"
        " unnest(ARRAY['TRUNCATE', 'REFERENCES', 'TRIGGER', 'MAINTAIN']) AS p"
        " WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm')"
        " AND has_table_privilege(%s, c.oid, p)",
        [RUNTIME_ROLE],
    ).fetchall()
    assert too_much == []
    sequences = runtime_connection.execute(
        "WITH sequences AS MATERIALIZED (SELECT c.oid, c.relname FROM pg_class c"
        " JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname = 'public' AND c.relkind = 'S')"
        " SELECT relname FROM sequences WHERE NOT has_sequence_privilege(%s, oid, 'USAGE')",
        [RUNTIME_ROLE],
    ).fetchall()
    assert sequences == []
    schema = runtime_connection.execute(
        "SELECT has_schema_privilege(%(role)s, 'public', 'USAGE'),"
        " has_schema_privilege(%(role)s, 'public', 'CREATE'),"
        " has_schema_privilege('public', 'public', 'CREATE')",
        {"role": RUNTIME_ROLE},
    ).fetchone()
    assert schema == (True, False, False)


@pytest.mark.django_db(transaction=True)
def test_reads_and_writes_on_an_ordinary_table_work(
    org: Organization, runtime_connection: psycopg.Connection[Any]
) -> None:
    key = f"ig-roles-{uuid.uuid4().hex[:24]}"
    inserted = runtime_connection.execute(
        "INSERT INTO django_session (session_key, session_data, expire_date)"
        " VALUES (%s, 'x', now()) RETURNING session_key",
        [key],
    ).fetchone()
    assert inserted == (key,)
    runtime_connection.execute(
        "UPDATE django_session SET session_data = 'y' WHERE session_key = %s", [key]
    )
    assert runtime_connection.execute(
        "SELECT session_data FROM django_session WHERE session_key = %s", [key]
    ).fetchone() == ("y",)
    runtime_connection.execute("DELETE FROM django_session WHERE session_key = %s", [key])
    renamed = runtime_connection.execute(
        "UPDATE orgs_organization SET name = 'Renamed' WHERE id = %s RETURNING name", [org.pk]
    ).fetchone()
    assert renamed == ("Renamed",)
    sequence = runtime_connection.execute(
        "SELECT c.oid::regclass::text FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname = 'public' AND c.relkind = 'S' ORDER BY c.relname LIMIT 1"
    ).fetchone()
    assert sequence is not None, "the schema has no sequence to draw from"
    drawn = runtime_connection.execute("SELECT nextval(%s::regclass) > 0", [sequence[0]])
    assert drawn.fetchone() == (True,)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("statement", ["UPDATE", "DELETE"])
def test_an_append_only_table_still_refuses_update_and_delete(
    org: Organization, runtime_connection: psycopg.Connection[Any], statement: str
) -> None:
    """The row trigger binds the runtime role too (ADR-0014), and it can neither disable it
    nor go around it with a replica session (the statements above)."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM audit_auditevent")
        row = cursor.fetchone()
    assert row is not None
    assert row[0] > 0, "creating the organization recorded no audit event to try this on"
    sql = {
        "UPDATE": "UPDATE audit_auditevent SET id = id",
        "DELETE": "DELETE FROM audit_auditevent",
    }[statement]
    with pytest.raises(psycopg.errors.IntegrityError) as refused:
        runtime_connection.execute(sql)
    assert refused.value.sqlstate == INTEGRITY_CONSTRAINT_VIOLATION
    assert "append-only" in str(refused.value)


@pytest.mark.django_db(transaction=True)
def test_a_table_the_owner_creates_later_is_open_to_the_runtime_role_with_no_grant(
    runtime_connection: psycopg.Connection[Any],
) -> None:
    """Default privileges, which `grants.sql` sets for what the owner creates: a migration
    names no role, and the runtime role still reads and writes its new table."""
    with connection.cursor() as cursor:
        cursor.execute("CREATE TABLE ig_default_privileges_probe (id serial PRIMARY KEY, n int)")
    try:
        row = runtime_connection.execute(
            "INSERT INTO ig_default_privileges_probe (n) VALUES (1) RETURNING id, n"
        ).fetchone()
        assert row == (1, 1)
        runtime_connection.execute("UPDATE ig_default_privileges_probe SET n = 2")
        runtime_connection.execute("DELETE FROM ig_default_privileges_probe")
        with pytest.raises(InsufficientPrivilege):
            runtime_connection.execute("TRUNCATE ig_default_privileges_probe")
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE ig_default_privileges_probe")


def test_the_runtime_role_has_no_temporary_tables_and_public_none_either(
    runtime_connection: psycopg.Connection[Any],
) -> None:
    """PUBLIC holds TEMPORARY on every database by default, and a temp table named like a
    table that a trigger function reads unqualified shadows it (pg_temp comes first in the
    search path): so nobody but the owner may make one."""
    with pytest.raises(InsufficientPrivilege):
        runtime_connection.execute("CREATE TEMPORARY TABLE audit_auditevent (id integer)")
    row = runtime_connection.execute(
        "SELECT has_database_privilege(%(role)s, current_database(), 'TEMPORARY'),"
        " has_database_privilege('public', current_database(), 'TEMPORARY'),"
        " has_database_privilege(%(role)s, current_database(), 'CONNECT')",
        {"role": RUNTIME_ROLE},
    ).fetchone()
    assert row == (False, False, True)


def test_neither_role_carries_settings_or_memberships(
    runtime_connection: psycopg.Connection[Any],
) -> None:
    """`roles.sql` resets what `ALTER ROLE ... SET` stored for the two roles, in every
    database, and revokes the roles they were made members of: what runs as them is what the
    script says. (They are cluster-wide, so a cluster with a stale setting fails here until
    `just db-roles` runs.)"""
    both = [[RUNTIME_ROLE, OWNER_ROLE]]
    settings = runtime_connection.execute(
        "SELECT r.rolname, s.setconfig FROM pg_db_role_setting s"
        " JOIN pg_roles r ON r.oid = s.setrole WHERE r.rolname = ANY(%s)",
        both,
    ).fetchall()
    assert settings == []
    memberships = runtime_connection.execute(
        "SELECT g.rolname, m.rolname FROM pg_auth_members am"
        " JOIN pg_roles g ON g.oid = am.roleid JOIN pg_roles m ON m.oid = am.member"
        " WHERE m.rolname = ANY(%s)",
        both,
    ).fetchall()
    assert memberships == []


@pytest.mark.django_db(transaction=True)
def test_the_runtime_role_only_reads_a_view_and_no_view_can_be_written_through(
    runtime_connection: psycopg.Connection[Any],
) -> None:
    """A view or materialized view of `public` is read, never written through: once the script
    has run, the runtime role has SELECT on it and nothing else, and none is automatically
    updatable, so even a view whose privileges are the defaults' (default privileges cannot tell
    a view from a table: a migration that re-creates one, as the migration tests above do, gets
    INSERT, UPDATE and DELETE until the next run) cannot be written through."""
    apply_runtime_grants()  # the loop over the views in grants.sql, as `just db-roles` runs it
    views = runtime_connection.execute(
        "WITH views AS MATERIALIZED (SELECT c.oid, c.relname FROM pg_class c"
        " JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname = 'public' AND c.relkind IN ('v', 'm'))"
        " SELECT relname, has_table_privilege(%(role)s, oid, 'SELECT'),"
        " has_table_privilege(%(role)s, oid, 'INSERT'),"
        " has_table_privilege(%(role)s, oid, 'UPDATE'),"
        " has_table_privilege(%(role)s, oid, 'DELETE'),"
        " pg_relation_is_updatable(oid, true) FROM views ORDER BY relname",
        {"role": RUNTIME_ROLE},
    ).fetchall()
    assert views, "the schema has no view to check"
    assert [row for row in views if tuple(row[1:]) != (True, False, False, False, 0)] == []


def test_a_routine_is_executable_by_the_runtime_role_and_not_by_public(
    runtime_connection: psycopg.Connection[Any],
) -> None:
    """A function is executable by PUBLIC unless it says otherwise; here it says so, for what
    exists (the REVOKE in `grants.sql`)."""
    routines = runtime_connection.execute(
        "WITH routines AS MATERIALIZED (SELECT p.oid, p.proname FROM pg_proc p"
        " JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'public')"
        " SELECT proname, has_function_privilege(%(role)s, oid, 'EXECUTE'),"
        " has_function_privilege('public', oid, 'EXECUTE') FROM routines ORDER BY proname",
        {"role": RUNTIME_ROLE},
    ).fetchall()
    assert routines, "the schema has no routine to check"
    assert [row for row in routines if tuple(row[1:]) != (True, False)] == []


@pytest.mark.django_db(transaction=True)
def test_a_function_the_owner_creates_later_is_executable_by_the_runtime_role_only(
    runtime_connection: psycopg.Connection[Any],
) -> None:
    """Default privileges again, for routines: the owner's new function is open to the
    runtime role and closed to PUBLIC, with no grant in a migration."""
    probe = "ig_default_privileges_probe()"
    with connection.cursor() as cursor:
        cursor.execute(f"CREATE FUNCTION {probe} RETURNS integer LANGUAGE sql AS 'SELECT 1'")
    try:
        row = runtime_connection.execute(
            "SELECT has_function_privilege(%(role)s, %(f)s, 'EXECUTE'),"
            " has_function_privilege('public', %(f)s, 'EXECUTE')",
            {"role": RUNTIME_ROLE, "f": probe},
        ).fetchone()
        assert row == (True, False)
        assert runtime_connection.execute(f"SELECT {probe}").fetchone() == (1,)
    finally:
        with connection.cursor() as cursor:
            cursor.execute(f"DROP FUNCTION {probe}")


def test_the_grants_script_is_plain_sql_without_psql_commands() -> None:
    """The suite runs `grants.sql` through the driver, so it holds no psql command (a line
    that starts with a backslash) and no variable."""
    lines = GRANTS_SQL.read_text(encoding="utf-8").splitlines()
    assert not [line for line in lines if line.lstrip().startswith("\\")]
    assert "intentguard_app" in "\n".join(lines)

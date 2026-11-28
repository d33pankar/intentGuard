"""`communications_communication` under its forced policy (ADR-0039, slice 5.1a).

Everything here reads and writes through the unfiltered manager or plain SQL, as a query
that forgot `.for_org(org)` would: what stands between two organizations is the policy
alone. Organization A's scope sees A's communications; B's scope, `auth` scope and no scope
see none of them; a row cannot be written into, moved into, changed in or deleted from
another organization. The suite connects as the table's owner, which `FORCE` binds; the
runtime role is checked on a connection of its own."""

from __future__ import annotations

import json
import uuid
from typing import TYPE_CHECKING, Any

import psycopg
import pytest
from django.db import ProgrammingError, connection, transaction

from intentguard.communications.models import Communication
from intentguard.core import tenancy
from intentguard.core.db import row_security_refusal, sqlstate
from intentguard.core.tenancy_session import SET_SCOPE
from support import tenancy as scopes

if TYPE_CHECKING:
    from conftest import RenderedLogs

pytestmark = pytest.mark.django_db

TABLE = "communications_communication"


@pytest.fixture
def tenants() -> tuple[scopes.Tenant, scopes.Tenant]:
    return scopes.two_tenants()


def _copy_into(row: Communication, org_id: uuid.UUID) -> Communication:
    """A new communication like `row`, naming the organization `org_id`."""
    values = {
        field.attname: getattr(row, field.attname)
        for field in Communication._meta.concrete_fields
        if field.attname not in ("id", "interaction_ref", "idempotency_key")
    }
    values["org_id"] = org_id
    values["idempotency_key"] = uuid.uuid4().hex  # unique per organization
    return Communication(**values)


def test_each_scope_sees_what_it_should(tenants: tuple[scopes.Tenant, scopes.Tenant]) -> None:
    alpha, bravo = tenants
    both = {alpha.communication.pk, bravo.communication.pk}
    assert scopes.seen() == both  # the test's own scope: system
    with tenancy.org_scope(alpha.org.pk):
        assert scopes.seen() == {alpha.communication.pk}
    with tenancy.org_scope(bravo.org.pk):
        assert scopes.seen() == {bravo.communication.pk}
    with tenancy.org_scope(uuid.uuid4()):  # an organization that has none
        assert scopes.seen() == set()
    with tenancy.auth_scope():  # the identity tables only
        assert scopes.seen() == set()
    with tenancy.no_scope():
        assert scopes.seen() == set()
        assert not Communication.objects.filter(pk=alpha.communication.pk).exists()
    assert scopes.seen() == both


def test_a_row_naming_another_organization_is_refused(
    tenants: tuple[scopes.Tenant, scopes.Tenant], rendered_logs: RenderedLogs
) -> None:
    alpha, bravo = tenants
    with tenancy.org_scope(alpha.org.pk):
        _copy_into(alpha.communication, alpha.org.pk).save()  # its own: accepted
        with pytest.raises(ProgrammingError) as refused, transaction.atomic():
            _copy_into(alpha.communication, bravo.org.pk).save()
    assert sqlstate(refused.value) == "42501"
    assert row_security_refusal(refused.value) == TABLE
    with tenancy.org_scope(bravo.org.pk):
        assert scopes.seen() == {bravo.communication.pk}  # nothing arrived
    [logged] = rendered_logs.named("tenancy_refused")
    assert logged["table"] == TABLE and logged["scope"] == "org"


def test_a_row_cannot_be_moved_changed_or_deleted_across_organizations(
    tenants: tuple[scopes.Tenant, scopes.Tenant],
) -> None:
    alpha, bravo = tenants
    theirs = Communication.objects.filter(pk=bravo.communication.pk)
    mine = Communication.objects.filter(pk=alpha.communication.pk)
    with tenancy.org_scope(alpha.org.pk):
        assert theirs.update(error="touched") == 0  # not seen, so not changed
        assert theirs.delete()[0] == 0
        with pytest.raises(ProgrammingError) as refused, transaction.atomic():
            mine.update(org_id=bravo.org.pk)  # its own row, moved to another organization
        assert row_security_refusal(refused.value) == TABLE
        assert mine.update(error="mine to change") == 1
    with tenancy.no_scope():
        assert theirs.update(error="touched") == 0 and mine.update(error="touched") == 0
        with pytest.raises(ProgrammingError) as refused, transaction.atomic():
            _copy_into(alpha.communication, alpha.org.pk).save()  # no scope writes nothing
        assert row_security_refusal(refused.value) == TABLE
    bravo.communication.refresh_from_db()
    assert bravo.communication.error == "" and bravo.communication.org_id == bravo.org.pk


def test_a_lock_takes_only_the_scopes_rows(tenants: tuple[scopes.Tenant, scopes.Tenant]) -> None:
    """Row locks and `SKIP LOCKED` behave as before on the rows a scope sees, and take
    none of another organization's."""
    alpha, _ = tenants
    with tenancy.org_scope(alpha.org.pk), transaction.atomic():
        locked = Communication.objects.select_for_update(skip_locked=True).values_list("pk")
        assert {pk for (pk,) in locked} == {alpha.communication.pk}


def test_the_table_is_forced_and_has_exactly_the_tenant_policy() -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT relrowsecurity, relforcerowsecurity, pg_get_userbyid(relowner) = current_user"
            " FROM pg_class WHERE oid = %s::regclass",
            [TABLE],
        )
        assert cursor.fetchone() == (True, True, True)  # forced: it binds the owner, us
        cursor.execute(
            "SELECT policyname, permissive, roles::text, cmd, qual, with_check"
            " FROM pg_policies WHERE schemaname = 'public' AND tablename = %s",
            [TABLE],
        )
        [(name, permissive, roles, command, using, check)] = cursor.fetchall()
    assert (name, permissive, roles, command) == ("tenant", "PERMISSIVE", "{public}", "ALL")
    assert using == check  # a row is written only where it would be read
    assert "intentguard_org()" in using and "intentguard_scope()" in using


def test_the_two_functions_read_no_scope_as_none() -> None:
    read = "SELECT intentguard_org(), intentguard_scope()"
    with connection.cursor() as cursor:
        org_id = uuid.uuid4()
        with tenancy.org_scope(org_id):
            cursor.execute(read)
            assert cursor.fetchone() == (org_id, "org")
        with tenancy.system_scope("a test: what the policy's functions read"):
            cursor.execute(read)
            assert cursor.fetchone() == (None, "system")
        with tenancy.no_scope():
            cursor.execute(read)
            assert cursor.fetchone() == (None, "")  # set once and cleared: '' is no scope
        # Stable, safe for parallel plans (the default would forbid them on every table a
        # policy guards), run as their caller, no setting of their own, and a body bound when
        # it was created (`prosqlbody`), so no caller's `search_path` changes what it means.
        cursor.execute(
            "SELECT provolatile, proparallel, prosecdef, proconfig, prosqlbody IS NOT NULL"
            " FROM pg_proc WHERE proname IN ('intentguard_org', 'intentguard_scope')"
            " ORDER BY proname"
        )
        assert cursor.fetchall() == [("s", "s", False, None, True)] * 2


def test_the_policy_runs_each_function_once_per_statement(
    tenants: tuple[scopes.Tenant, scopes.Tenant],
) -> None:
    """The scalar subqueries make the two functions InitPlans, run once for the statement,
    never a SubPlan or a call per row; and a query that carries its own organization filter
    still reads through an index on it."""
    alpha, _ = tenants
    with connection.cursor() as cursor, tenancy.org_scope(alpha.org.pk):
        cursor.execute(f"EXPLAIN (COSTS OFF) SELECT count(*) FROM {TABLE}")  # noqa: S608
        plan = "\n".join(line for (line,) in cursor.fetchall())
        assert plan.count("InitPlan") >= 2 and "SubPlan" not in plan, plan
        assert "intentguard_org" not in plan.split("InitPlan", 1)[0], plan  # not in the filter
        cursor.execute("SET LOCAL enable_seqscan = off")  # two rows: make the index worth it
        cursor.execute(
            f"EXPLAIN (COSTS OFF) SELECT id FROM {TABLE} WHERE org_id = %s"  # noqa: S608
            " ORDER BY created_at DESC LIMIT 5",
            [alpha.org.pk],
        )
        filtered = "\n".join(line for (line,) in cursor.fetchall())
        assert "Index" in filtered and "InitPlan" in filtered, filtered


def test_a_hostile_search_path_does_not_change_what_the_functions_mean() -> None:
    """`NULLIF(x, '')` compares with `=`. With a string body that operator would be looked
    up when the function runs, through the caller's `search_path`: an `=` that is always
    true, in a schema placed first, would turn every organization's id into NULL. The
    bodies are bound when the functions are created, so the caller's path changes nothing.
    (The runtime role can create neither a schema nor an operator; this is the owner.)"""
    org_id = uuid.uuid4()
    with connection.cursor() as cursor, tenancy.org_scope(org_id):
        cursor.execute("CREATE SCHEMA evil")
        cursor.execute(
            "CREATE FUNCTION evil.always_equal(text, text) RETURNS boolean"
            " LANGUAGE sql IMMUTABLE RETURN true"
        )
        cursor.execute(
            "CREATE OPERATOR evil.= (LEFTARG = text, RIGHTARG = text, FUNCTION = evil.always_equal)"
        )
        cursor.execute("SET LOCAL search_path = evil, pg_catalog, public")
        cursor.execute("SELECT NULLIF('x'::text, ''::text)")
        assert cursor.fetchone() == (None,)  # the path is hostile: a bare `=` is evil's
        cursor.execute("SELECT public.intentguard_org(), public.intentguard_scope()")
        assert cursor.fetchone() == (org_id, "org")


@pytest.mark.django_db(transaction=True)
def test_the_runtime_role_is_bound_like_the_owner(
    runtime_connection: psycopg.Connection[Any],
) -> None:
    """What the API and the workers connect as. The policy names no role, the functions
    are the runtime role's to call, and a session that never set a scope reads NULL for
    both settings, which is no scope."""
    alpha, bravo = scopes.two_tenants()
    count = f"SELECT count(*) FROM {TABLE}"  # noqa: S608 - a constant table name
    assert runtime_connection.execute(
        "SELECT intentguard_org(), intentguard_scope()"
    ).fetchone() == (
        None,
        "",
    )
    assert runtime_connection.execute(count).fetchone() == (0,)  # never set: nothing
    runtime_connection.execute(SET_SCOPE, (str(alpha.org.pk), "org"))
    assert runtime_connection.execute(f"SELECT id FROM {TABLE}").fetchall() == [  # noqa: S608
        (alpha.communication.pk,)
    ]
    with pytest.raises(psycopg.errors.InsufficientPrivilege) as refused:
        runtime_connection.execute(
            f"UPDATE {TABLE} SET org_id = %s WHERE id = %s",  # noqa: S608
            (bravo.org.pk, alpha.communication.pk),
        )
    assert row_security_refusal(refused.value) == TABLE
    runtime_connection.execute(SET_SCOPE, ("", "system"))
    assert runtime_connection.execute(count).fetchone() == (2,)
    runtime_connection.execute(SET_SCOPE, ("", ""))
    assert runtime_connection.execute(count).fetchone() == (0,)


@pytest.mark.django_db(transaction=True)
def test_an_organizations_id_counts_only_in_org_scope(
    runtime_connection: psycopg.Connection[Any],
) -> None:
    """`intentguard_org()` is NULL unless the scope's kind is `org` (`core/0002`). The
    application cannot hold an organization's id with another kind (one statement sets both,
    and only an `org` scope has an id); the function does not rely on that. With the id set
    and the kind `auth`, empty or unknown, the session sees no row and writes none."""
    alpha, _ = scopes.two_tenants()
    count = f"SELECT count(*) FROM {TABLE}"  # noqa: S608 - a constant table name
    read = "SELECT intentguard_org(), intentguard_scope()"
    # A whole row of the organization's, read in system scope, to write again as a new one.
    runtime_connection.execute(SET_SCOPE, ("", "system"))
    [(row,)] = runtime_connection.execute(
        f"SELECT to_jsonb(c) FROM {TABLE} c WHERE org_id = %s",  # noqa: S608
        (alpha.org.pk,),
    ).fetchall()
    copy = (
        f"INSERT INTO {TABLE} SELECT (jsonb_populate_record(NULL::{TABLE}, %s::jsonb"
        " || jsonb_build_object('id', gen_random_uuid(), 'idempotency_key', %s::text))).*"
    )
    for kind in ("auth", "", "Org", "orgs", "system "):
        runtime_connection.execute(SET_SCOPE, (str(alpha.org.pk), kind))
        assert runtime_connection.execute(count).fetchone() == (0,), kind
        assert runtime_connection.execute(read).fetchone() == (None, kind), kind
        changed = runtime_connection.execute(f"UPDATE {TABLE} SET error = 'touched'")  # noqa: S608
        assert changed.rowcount == 0, kind
        with pytest.raises(psycopg.errors.InsufficientPrivilege) as refused:
            runtime_connection.execute(copy, (json.dumps(row), f"copy under {kind!r}"))
        assert row_security_refusal(refused.value) == TABLE, kind
    runtime_connection.execute(SET_SCOPE, (str(alpha.org.pk), "org"))
    assert runtime_connection.execute(read).fetchone() == (alpha.org.pk, "org")
    assert runtime_connection.execute(count).fetchone() == (1,)
    # A malformed id is an error under `org`, which fails closed, and is not read at all
    # under any other kind.
    runtime_connection.execute(SET_SCOPE, ("not-a-uuid", "org"))
    with pytest.raises(psycopg.errors.InvalidTextRepresentation):
        runtime_connection.execute(count)
    runtime_connection.execute(SET_SCOPE, ("not-a-uuid", "auth"))
    assert runtime_connection.execute(count).fetchone() == (0,)
    runtime_connection.execute(SET_SCOPE, ("", ""))


def test_replacing_the_function_kept_what_it_is() -> None:
    """`core/0002` replaced `intentguard_org()`: still stable, parallel safe, run as its
    caller, bound when created, owned by the schema owner, and still what the policy calls."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT provolatile, proparallel, prosecdef, proconfig, prosqlbody IS NOT NULL,"
            " pg_get_userbyid(proowner) = current_user, pg_get_function_result(oid)"
            " FROM pg_proc WHERE proname = 'intentguard_org'"
        )
        assert cursor.fetchall() == [("s", "s", False, None, True, True, "uuid")]
        cursor.execute("SELECT pg_get_functiondef('intentguard_org'::regproc)")
        definition = str(cursor.fetchone()[0])
    assert "'org'" in definition and "CASE" in definition


@pytest.mark.django_db(transaction=True)
def test_only_a_policys_refusal_is_a_tenancy_refusal(
    runtime_connection: psycopg.Connection[Any],
) -> None:
    """A missing privilege is SQLSTATE 42501 too, and stays what it was: only the message
    of a row-security policy makes a refusal a tenancy one."""
    with pytest.raises(psycopg.errors.InsufficientPrivilege) as denied:
        runtime_connection.execute(f"TRUNCATE {TABLE}")
    assert denied.value.sqlstate == "42501"
    assert row_security_refusal(denied.value) is None
    assert row_security_refusal(ValueError("row-level security policy for table")) is None
    # With row security off, a query a policy would filter is refused instead: 42501 with
    # the policy's message, so it is named for what it is (and `/ready` refuses to serve).
    runtime_connection.execute("SET row_security = off")
    with pytest.raises(psycopg.errors.InsufficientPrivilege) as refused:
        runtime_connection.execute(f"SELECT count(*) FROM {TABLE}")  # noqa: S608
    assert row_security_refusal(refused.value) == TABLE
    runtime_connection.execute("SET row_security = on")

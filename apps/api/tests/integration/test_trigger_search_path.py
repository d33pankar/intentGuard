"""The trigger functions that read a table name it with its schema and take a fixed
`search_path` (ADR-0038, "Left for 5.1a"; `reviews/0004`, `catalog/0015`,
`modelregistry/0010`).

Five functions read another table by bare name, so the caller's `search_path` chose the
table, and a temporary table of that name stood in for it. Each is created again, by its
own app's migration, with `SET search_path = pg_catalog, public, pg_temp` and `public.`
before every table it reads, and nothing else changes: here each function's body is held,
byte for byte, to the one it had, and the reverse is shown to put that one back. A function
added later without a fixed `search_path` fails here until it is listed as reading no
table."""

from __future__ import annotations

import importlib
import uuid
from typing import Any

import pytest
from django.db import IntegrityError, connection, transaction

from intentguard.core.db import violated_constraint
from intentguard.modelregistry.models import Calibration, ModelVersion
from intentguard.modelregistry.services import sync_registry
from intentguard.orgs.models import Organization

pytestmark = pytest.mark.django_db

MIGRATIONS: list[Any] = [
    importlib.import_module(f"intentguard.{app}.migrations.{name}_trigger_search_path")
    for app, name in (("reviews", "0004"), ("catalog", "0015"), ("modelregistry", "0010"))
]
SEARCH_PATH = "pg_catalog, public, pg_temp"
FIXED = [f"search_path={SEARCH_PATH}"]
# Each function with the statement that creates it now and the one that puts it back.
FUNCTIONS: dict[str, tuple[str, str]] = {
    name: statements for module in MIGRATIONS for name, statements in module.FUNCTIONS.items()
}
# The functions of ours that read no table, so no `search_path` can change what they read:
# the append-only refusal, the three pins, and the two the policies call (`core/0001`).
READ_NO_TABLE = {
    "intentguard_forbid_change",
    "intentguard_campaign_window_policy_fixed",
    "intentguard_modelversion_pinned",
    "intentguard_providercredential_pinned",
    "intentguard_org",
    "intentguard_scope",
}
TABLES = (
    "audit_auditevent",
    "reviews_review",
    "catalog_policy",
    "catalog_campaign",
    "modelregistry_modelversion",
    "modelregistry_modelpromotion",
)


def _functions() -> dict[str, tuple[str, list[str] | None, bool, str]]:
    """Every function of `public` that is ours: its body, settings, SECURITY DEFINER flag
    and owner."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT p.proname, p.prosrc, p.proconfig, p.prosecdef, pg_get_userbyid(p.proowner)"
            "  FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
            " WHERE n.nspname = 'public' AND p.proname LIKE 'intentguard%%'"
        )
        return {
            name: (body, config, definer, owner) for name, body, config, definer, owner in cursor
        }


def _body(statement: str) -> str:
    """The text between the dollar quotes of a `CREATE FUNCTION` statement."""
    return statement.split("$$")[1]


def test_the_five_functions_have_the_fixed_search_path_and_run_as_their_caller() -> None:
    functions = _functions()
    assert len(FUNCTIONS) == 5 and set(FUNCTIONS) <= set(functions)
    for name in FUNCTIONS:
        _, config, definer, _ = functions[name]
        assert config == FIXED, name
        assert definer is False, name  # as their caller: under the session's tenancy scope


def test_each_body_is_the_one_it_had_with_its_tables_named_in_public() -> None:
    functions = _functions()
    for name, (after, before) in FUNCTIONS.items():
        body = functions[name][0]
        assert body == _body(after), name
        assert body != _body(before) and body.replace("public.", "") == _body(before), name
        for table in TABLES:
            # Every read names the schema; what is left bare is a string (TG_TABLE_NAME, a
            # message), never a relation.
            assert f"FROM {table}" not in body and f"JOIN {table}" not in body, (name, table)
        assert "public." in body, name


def test_every_function_of_ours_has_a_fixed_search_path_or_reads_no_table() -> None:
    functions = _functions()
    unfixed = {name for name, (_, config, _, _) in functions.items() if config != FIXED}
    assert unfixed == READ_NO_TABLE, sorted(unfixed ^ READ_NO_TABLE)
    assert set(functions) == READ_NO_TABLE | set(FUNCTIONS)
    for name in READ_NO_TABLE:
        body = functions[name][0]
        assert " FROM " not in body.upper().replace("DISTINCT FROM", "") and " JOIN " not in (
            body.upper()
        ), name


def test_the_reverse_puts_back_what_was_there_and_keeps_owner_and_privileges() -> None:
    """Inside the test's transaction: back, then forward again. `CREATE OR REPLACE` keeps a
    function's owner and privileges, so no grant has to follow either way."""
    forward = _functions()
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT proname, proacl::text FROM pg_proc WHERE proname = ANY(%s) ORDER BY 1",
            [list(FUNCTIONS)],
        )
        privileges = cursor.fetchall()
        for _, before in FUNCTIONS.values():
            cursor.execute(before)
    reversed_ = _functions()
    for name, (_, before) in FUNCTIONS.items():
        body, config, definer, owner = reversed_[name]
        assert (body, config, definer) == (_body(before), None, False), name
        assert owner == forward[name][3], name
    with connection.cursor() as cursor:
        for after, _ in FUNCTIONS.values():
            cursor.execute(after)
        cursor.execute(
            "SELECT proname, proacl::text FROM pg_proc WHERE proname = ANY(%s) ORDER BY 1",
            [list(FUNCTIONS)],
        )
        assert cursor.fetchall() == privileges
    assert _functions() == forward


def _calibrate_as(model_id: uuid.UUID, org_id: uuid.UUID, style: str) -> None:
    """A calibration of the model version, written as the organization's."""
    Calibration.objects.create(
        org_id=org_id,
        model_version_id=model_id,
        method="isotonic",
        params={"x": [0.2, 0.8], "y": [0.1, 0.9]},
        run_id="01960000-0000-7000-8000-000000000001",
        prompt_style=style,
    )


def test_a_temporary_table_no_longer_stands_in_for_the_one_a_function_reads(
    org: Organization,
) -> None:
    """`intentguard_calibration_owner` refuses a calibration whose owner is not its model
    version's. A temporary `modelregistry_modelversion` that says the organization owns a
    built-in satisfied the function as it was, read by bare name; with `pg_temp` last in
    its path and the table named `public.`, the function reads the real one and refuses."""
    sync_registry()
    builtin = ModelVersion.objects.owned_by(None).get(name="baseline").pk
    after, before = FUNCTIONS["intentguard_calibration_owner"]
    with connection.cursor() as cursor:
        # From here the bare name is the temporary table, for this session.
        cursor.execute("CREATE TEMPORARY TABLE modelregistry_modelversion (id uuid, org_id uuid)")
        cursor.execute("INSERT INTO modelregistry_modelversion VALUES (%s, %s)", [builtin, org.pk])
        try:
            with pytest.raises(IntegrityError) as refused, transaction.atomic():
                _calibrate_as(builtin, org.pk, "now")
            assert violated_constraint(refused.value) == "calibration_owner"
            # The function as it was is taken in by the same table: the reason for the change.
            cursor.execute(before)
            _calibrate_as(builtin, org.pk, "before")
            cursor.execute(after)
        finally:
            cursor.execute("DROP TABLE pg_temp.modelregistry_modelversion")
    assert Calibration.objects.filter(org=org, prompt_style="before").exists()
    assert not Calibration.objects.filter(prompt_style="now").exists()

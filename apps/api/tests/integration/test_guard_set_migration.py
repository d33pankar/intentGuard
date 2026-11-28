"""`communications/0016_assessment_guard_set` and `0017_communication_guard_set` on a database
that holds communications and assessments, both ways (ADR-0037).

The column lands on two append-only tables by `ADD COLUMN ... DEFAULT 'v1'`, which writes no
row version: every byte of every existing row stays, the trigger never fires, and the rows
read `v1`, the English rules that read them. Back again, the column goes and every row stays;
while a row records another set the reverse is refused. The communication's column is the set
ingest settled, `v1` for every row from before it."""

from __future__ import annotations

from typing import Any

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from intentguard.catalog.models import Product
from intentguard.communications.models import Assessment
from intentguard.communications.services import IngestRequest, ingest
from intentguard.decisions.services import process_communication
from intentguard.orgs.models import Membership

pytestmark = pytest.mark.django_db(transaction=True)

BEFORE, AFTER = "0015_backfill_reservation", "0016_assessment_guard_set"
ROWS = (
    "SELECT id, created_at, updated_at, communication_id, label, score, guard, evidence"
    " FROM communications_assessment ORDER BY id"
)


def _migrate(name: str | None) -> None:
    executor = MigrationExecutor(connection)
    leaves = executor.loader.graph.leaf_nodes()
    others = [node for node in leaves if node[0] != "communications"]
    target = (
        ("communications", name) if name else next(n for n in leaves if n[0] == "communications")
    )
    executor.migrate([*others, target])


def _query(sql: str, *args: str) -> list[tuple[Any, ...]]:
    with connection.cursor() as cursor:
        cursor.execute(sql, args)
        return [tuple(row) for row in cursor.fetchall()]


def _column(table: str) -> list[tuple[Any, ...]]:
    return _query(
        "SELECT column_default, is_nullable FROM information_schema.columns"
        " WHERE table_name = %s AND column_name = 'guard_set'",
        table,
    )


def _scored(owner: Membership, phone: str) -> None:
    call = ingest(
        actor=owner,
        request=IngestRequest(
            text="Customer: Yes, please send me the details today.",
            product_code="gold-card",
            phone=phone,
        ),
    ).communication
    assert process_communication(call.pk).status == "scored"


def test_existing_rows_survive_the_guard_set_migration_both_ways(
    owner: Membership, product: Product
) -> None:
    try:
        _scored(owner, "+91 98765 45001")
        rows = _query(ROWS)
        assert rows and _column("communications_assessment") == [("'v1'::character varying", "NO")]

        _migrate(BEFORE)

        assert _query(ROWS) == rows
        assert _column("communications_assessment") == []
        assert _column("communications_shadowassessment") == []

        _migrate(None)

        assert _query(ROWS) == rows  # the trigger would have refused an UPDATE
        assert _query("SELECT DISTINCT guard_set FROM communications_assessment") == [("v1",)]
        assert _column("communications_shadowassessment") == [("'v1'::character varying", "NO")]
    finally:
        _migrate(None)


def test_the_reverse_is_refused_while_a_row_names_another_set(
    owner: Membership, product: Product
) -> None:
    try:
        _scored(owner, "+91 98765 45002")
        assert Assessment.objects.get().guard_set == "v1"
        # The table is append-only, so a row a v2 worker wrote is made here by switching the
        # trigger off for one UPDATE, as `test_case_items_migration.py` does for its own.
        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE communications_assessment DISABLE TRIGGER USER")
            try:
                cursor.execute("UPDATE communications_assessment SET guard_set = 'v2'")
            finally:
                cursor.execute("ALTER TABLE communications_assessment ENABLE TRIGGER USER")

        with pytest.raises(RuntimeError, match="1 assessment row"):
            _migrate(BEFORE)
        assert _column("communications_assessment") != []
    finally:
        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE communications_assessment DISABLE TRIGGER USER")
            try:
                cursor.execute("UPDATE communications_assessment SET guard_set = 'v1'")
            finally:
                cursor.execute("ALTER TABLE communications_assessment ENABLE TRIGGER USER")
        _migrate(None)


COMMUNICATION_ROWS = (
    "SELECT id, created_at, updated_at, text_sha256, status, requested_model FROM"
    " communications_communication ORDER BY id"
)


def test_the_communications_set_defaults_to_v1_and_its_reverse_is_refused_while_another_is_held(
    owner: Membership, product: Product
) -> None:
    try:
        _scored(owner, "+91 98765 45003")
        rows = _query(COMMUNICATION_ROWS)
        assert rows and _column("communications_communication") == [
            ("'v1'::character varying", "NO")
        ]

        _migrate("0016_assessment_guard_set")

        assert _column("communications_communication") == []
        assert _query(COMMUNICATION_ROWS) == rows
        _migrate(None)
        assert _query("SELECT DISTINCT guard_set FROM communications_communication") == [("v1",)]
        assert _query(COMMUNICATION_ROWS) == rows

        _query_write("UPDATE communications_communication SET guard_set = 'v2'")
        with pytest.raises(RuntimeError, match="1 communication"):
            _migrate("0016_assessment_guard_set")
        assert _column("communications_communication") != []
    finally:
        _query_write("UPDATE communications_communication SET guard_set = 'v1'")
        _migrate(None)


def _query_write(sql: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute(sql)

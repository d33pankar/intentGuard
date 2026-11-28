"""`modelregistry/0007_calibration`, `catalog/0005_policy_score_kind` and
`decisions/0006_decisioninput_score_kind` on a database that holds policy versions,
decisions and their inputs, both ways (ADR-0031).

The two columns land on append-only tables by `ADD COLUMN ... DEFAULT`, which writes no
row version: every byte of every existing row stays, the trigger never fires, and the
rows read `raw`, as they always did. Back again, the columns and the table go and every
row stays; while a policy version reads calibrated scores, an input used one, or a
calibration exists, the reverse is refused.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import add_policy_version
from intentguard.communications.services import IngestRequest, ingest
from intentguard.decisions.services import process_communication
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import sync_registry
from intentguard.orgs.models import Membership
from support.calibration import calibrate

pytestmark = pytest.mark.django_db(transaction=True)

# `dashboard` goes back with `decisions`: its status view reads 4.7's window columns.
SLICE = ("modelregistry", "catalog", "decisions", "dashboard")
BEFORE = (
    "0006_version_pinned",
    "0004_policy_model",
    "0005_decision_provenance",
    "0002_customercampaignstatus",
)
AFTER = (
    "0007_calibration",
    "0005_policy_score_kind",
    "0006_decisioninput_score_kind",
    "0002_customercampaignstatus",
)
POLICY_ROWS = (
    "SELECT id, created_at, updated_at, campaign_id, version, threshold, review_low,"
    " review_high, model_version_id FROM catalog_policy ORDER BY version"
)
INPUT_ROWS = "SELECT id, decision_id, assessment_id, score_used FROM decisions_decisioninput"


def _targets(names: tuple[str, ...] | None) -> list[tuple[str, str]]:
    leaves: list[tuple[str, str]] = MigrationExecutor(connection).loader.graph.leaf_nodes()
    if names is None:
        return leaves
    return [node for node in leaves if node[0] not in SLICE] + list(zip(SLICE, names, strict=True))


def _migrate(names: tuple[str, ...] | None) -> None:
    executor = MigrationExecutor(connection)
    executor.migrate(_targets(names))


def _query(sql: str) -> list[tuple[Any, ...]]:
    with connection.cursor() as cursor:
        cursor.execute(sql)
        return [tuple(row) for row in cursor.fetchall()]


def _column(table: str, column: str) -> int:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM information_schema.columns"
            " WHERE table_name = %s AND column_name = %s",
            [table, column],
        )
        [(count,)] = cursor.fetchall()
    return int(count)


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


def _baseline() -> ModelVersion:
    sync_registry()
    return ModelVersion.objects.owned_by(None).get(name="baseline")


def test_existing_rows_survive_the_calibration_migrations_both_ways(
    owner: Membership, product: Product
) -> None:
    try:
        _scored(owner, "+91 98765 44001")
        policies, inputs = _query(POLICY_ROWS), _query(INPUT_ROWS)

        _migrate(BEFORE)

        assert _query(POLICY_ROWS) == policies and _query(INPUT_ROWS) == inputs
        assert _column("catalog_policy", "score_kind") == 0
        assert _column("decisions_decisioninput", "score_kind") == 0
        assert _column("decisions_decisioninput", "review_reason") == 0
        assert _query(
            "SELECT count(*) FROM information_schema.tables"
            " WHERE table_name = 'modelregistry_calibration'"
        ) == [(0,)]

        _migrate(None)

        assert _query(POLICY_ROWS) == policies  # the trigger would have refused an UPDATE
        assert _query(INPUT_ROWS) == inputs
        assert _query("SELECT DISTINCT score_kind FROM catalog_policy") == [("raw",)]
        assert _query("SELECT DISTINCT score_kind FROM decisions_decisioninput") == [("raw",)]
        assert _query("SELECT DISTINCT review_reason FROM decisions_decisioninput") == [("",)]
        triggers = {name for (name,) in _query("SELECT tgname FROM pg_trigger")}
        assert {"trg_calibration_append_only", "trg_calibration_owner"} <= triggers
    finally:
        _migrate(None)


def test_the_reverse_is_refused_while_anything_reads_or_holds_a_calibration(
    owner: Membership, product: Product
) -> None:
    try:
        baseline = _baseline()
        calibrate(baseline)
        campaign = Campaign.objects.get(product=product, is_default=True)
        add_policy_version(
            campaign=campaign,
            created_by=owner.user,
            score_kind="calibrated",
            model_version_id=baseline.pk,
        )
        _scored(owner, "+91 98765 44002")
        assert _query("SELECT score_kind FROM decisions_decisioninput") == [("calibrated",)]

        with pytest.raises(RuntimeError, match="1 decision input"):
            _migrate((AFTER[0], AFTER[1], BEFORE[2], BEFORE[3]))
        with pytest.raises(RuntimeError, match="read calibrated scores"):
            _migrate((AFTER[0], BEFORE[1], AFTER[2], AFTER[3]))
        assert _column("catalog_policy", "score_kind") == 1
        assert _column("decisions_decisioninput", "score_kind") == 1
    finally:
        _migrate(None)


def test_the_calibration_tables_reverse_is_refused_while_a_calibration_exists(
    owner: Membership, product: Product
) -> None:
    try:
        calibrate(_baseline())

        with pytest.raises(RuntimeError, match="modelregistry_calibration holds 1 row"):
            _migrate(BEFORE)
        assert _query("SELECT count(*) FROM modelregistry_calibration") == [(1,)]
    finally:
        _migrate(None)

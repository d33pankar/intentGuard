"""`catalog/0006_shadow_rules` and `communications/0009_shadow` on a database that holds
campaigns, policy versions, scored calls, their assessments and decisions, both ways
(ADR-0032).

Both add a table and change no existing row: back and forth, every existing row stays
byte for byte, and the append-only trigger comes back with the table. While a rule or a
shadow assessment exists, the reverse is refused, and nothing is dropped."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from intentguard.catalog.models import Campaign, Product
from intentguard.communications.services import IngestRequest, ingest
from intentguard.decisions.services import process_communication
from intentguard.modelregistry.services import sync_registry
from intentguard.orgs.models import Membership
from support.db import db_fingerprint
from support.shadow import model_cache, run_shadow_jobs, shadowed_candidate

pytestmark = pytest.mark.django_db(transaction=True)

SLICE = ("catalog", "communications")
BEFORE = ("0005_policy_score_kind", "0008_requested_model_version")
SLICE_LATEST = ("0006_shadow_rules", "0009_shadow")
EXISTING = (
    "catalog_campaign",
    "catalog_policy",
    "communications_communication",
    "communications_assessment",
    "decisions_decision",
    "decisions_decisioninput",
)


def _migrate(names: tuple[str, str] | None) -> None:
    executor = MigrationExecutor(connection)
    leaves: list[tuple[str, str]] = executor.loader.graph.leaf_nodes()
    if names is not None:
        leaves = [node for node in leaves if node[0] not in SLICE] + list(
            zip(SLICE, names, strict=True)
        )
    executor.migrate(leaves)


def _query(sql: str) -> list[tuple[Any, ...]]:
    with connection.cursor() as cursor:
        cursor.execute(sql)
        return [tuple(row) for row in cursor.fetchall()]


def _tables() -> set[str]:
    return {
        name
        for (name,) in _query(
            "SELECT table_name FROM information_schema.tables"
            " WHERE table_name IN ('catalog_shadowrule', 'communications_shadowassessment')"
        )
    }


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


def test_existing_rows_survive_the_shadow_migrations_both_ways(
    owner: Membership, product: Product
) -> None:
    try:
        sync_registry()
        _scored(owner, "+91 98765 52001")
        _scored(owner, "+91 98765 52002")
        before = db_fingerprint(*EXISTING)
        # The rows as these migrations left them: later migrations of the two apps (such
        # as `catalog/0007_policy_costs`) are reversed first, so they drop their columns.
        _migrate(SLICE_LATEST)
        at_shadow = db_fingerprint(*EXISTING)

        _migrate(BEFORE)

        assert _tables() == set()
        assert db_fingerprint(*EXISTING) == at_shadow

        _migrate(SLICE_LATEST)

        assert db_fingerprint(*EXISTING) == at_shadow
        _migrate(None)

        assert _tables() == {"catalog_shadowrule", "communications_shadowassessment"}
        assert db_fingerprint(*EXISTING) == before
        triggers = {name for (name,) in _query("SELECT tgname FROM pg_trigger")}
        assert "trg_shadowassessment_append_only" in triggers
    finally:
        _migrate(None)


@pytest.mark.usefixtures("clean_queue")
def test_the_reverse_is_refused_while_a_rule_or_a_shadow_assessment_exists(
    owner: Membership, product: Product, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    try:
        model_cache(monkeypatch, tmp_path)
        shadowed_candidate(owner, Campaign.objects.get(product=product, is_default=True), tmp_path)
        _scored(owner, "+91 98765 52003")
        assert run_shadow_jobs() == ["scored"]

        with pytest.raises(RuntimeError, match="communications_shadowassessment holds 1 row"):
            _migrate((SLICE_LATEST[0], BEFORE[1]))
        with pytest.raises(RuntimeError, match="catalog_shadowrule holds 1 rule"):
            _migrate((BEFORE[0], SLICE_LATEST[1]))
        assert _tables() == {"catalog_shadowrule", "communications_shadowassessment"}
        assert _query("SELECT count(*) FROM communications_shadowassessment") == [(1,)]
    finally:
        _migrate(None)

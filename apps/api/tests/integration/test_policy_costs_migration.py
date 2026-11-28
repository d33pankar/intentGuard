"""`catalog/0007_policy_costs` on a database that holds policy versions, both ways, and
`catalog/0008_policy_finite_costs`'s checks (ADR-0033).

`cost_review` and `source_run_id` are added by `ADD COLUMN ... DEFAULT`: no row version
is written, so every existing version keeps its bytes, reads a review cost of 0 and no
run, and the append-only trigger never fires. While a version names a run or a review
cost, the reverse is refused, and nothing is dropped."""

from __future__ import annotations

from typing import Any

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from intentguard.catalog.models import Campaign, Policy, Product
from intentguard.catalog.services import add_policy_version, create_campaign
from intentguard.core.db import violated_constraint
from intentguard.orgs.models import Membership

pytestmark = pytest.mark.django_db(transaction=True)

BEFORE = "0006_shadow_rules"  # before 0007 (and 0008, which follows it)
# The columns a version had before the migration, as they are stored.
COLUMNS = (
    "SELECT id, created_at, updated_at, version, threshold, review_low, review_high,"
    " cost_false_stop, cost_false_continue, fusion, config, note, campaign_id,"
    " created_by_id, org_id, model_version_id, score_kind FROM catalog_policy"
    " ORDER BY campaign_id, version"
)


def _migrate(catalog: str | None) -> None:
    executor = MigrationExecutor(connection)
    leaves: list[tuple[str, str]] = executor.loader.graph.leaf_nodes()
    if catalog is not None:
        leaves = [node for node in leaves if node[0] != "catalog"] + [("catalog", catalog)]
    executor.migrate(leaves)


def _query(sql: str) -> list[tuple[Any, ...]]:
    with connection.cursor() as cursor:
        cursor.execute(sql)
        return [tuple(row) for row in cursor.fetchall()]


def _columns() -> set[str]:
    return {
        name
        for (name,) in _query(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'catalog_policy'"
            " AND column_name IN ('cost_review', 'source_run_id')"
        )
    }


def test_existing_versions_survive_the_migration_both_ways(
    owner: Membership, product: Product
) -> None:
    try:
        campaign = create_campaign(actor=owner, product=product, name="Winback")
        add_policy_version(campaign=campaign, created_by=owner.user, threshold=0.55, note="v2")
        before = _query(COLUMNS)
        assert len(before) == 3

        _migrate(BEFORE)

        assert _columns() == set()
        assert _query(COLUMNS) == before

        _migrate(None)

        assert _columns() == {"cost_review", "source_run_id"}
        assert _query(COLUMNS) == before
        assert _query("SELECT DISTINCT cost_review, source_run_id FROM catalog_policy") == [
            (0.0, None)
        ]
        # The database holds the default itself, as `ADD COLUMN ... DEFAULT` set it.
        assert _query(
            "SELECT column_default, is_nullable FROM information_schema.columns"
            " WHERE table_name = 'catalog_policy' AND column_name = 'cost_review'"
        ) == [("0.0", "NO")]
    finally:
        _migrate(None)


def test_the_reverse_is_refused_while_a_version_names_a_review_cost(
    owner: Membership, product: Product
) -> None:
    campaign = Campaign.objects.get(product=product, is_default=True)
    try:
        add_policy_version(campaign=campaign, created_by=owner.user, cost_review=0.2)

        with pytest.raises(RuntimeError, match="name a run or a review cost"):
            _migrate(BEFORE)

        assert _columns() == {"cost_review", "source_run_id"}
        assert sorted(cost for (cost,) in _query("SELECT cost_review FROM catalog_policy")) == [
            0.0,
            0.2,
        ]
    finally:
        _migrate(None)


@pytest.mark.parametrize(
    ("column", "value", "constraint"),
    [
        ("cost_review", float("nan"), "ck_policy_cost_review_finite"),
        ("cost_review", float("inf"), "ck_policy_cost_review_finite"),
        ("cost_false_stop", float("nan"), "ck_policy_cost_false_stop"),
        ("cost_false_stop", float("inf"), "ck_policy_cost_false_stop"),
        ("cost_false_stop", float("-inf"), "ck_policy_cost_false_stop"),
        ("cost_false_continue", float("nan"), "ck_policy_cost_false_continue"),
        ("cost_false_continue", -1.0, "ck_policy_cost_false_continue"),
    ],
)
def test_a_cost_that_is_not_a_finite_number_of_0_or_more_is_refused_by_the_database(
    product: Product, column: str, value: float, constraint: str
) -> None:
    """`catalog/0008`: PostgreSQL's `>= 0` lets NaN and Infinity through (NaN sorts above
    every number); `< 'Infinity'` refuses both, whoever writes the row."""
    campaign = Campaign.objects.get(product=product, is_default=True)
    with pytest.raises(IntegrityError) as refused, transaction.atomic():
        Policy.objects.create(org=campaign.org, campaign=campaign, version=99, **{column: value})
    assert violated_constraint(refused.value) == constraint

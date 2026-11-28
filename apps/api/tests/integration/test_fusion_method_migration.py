"""`decisions/0012_fusion_method_learned` and `catalog/0013_policy_learned_shape` (slice
4.9, ADR-0035): the decision's `fusion_method` check widened to `learned`, its reverse
refused while a version says `learned` and clean once none does; and the policy's
learned block held to an object of schema 1 by the database too, a version from before
4.9 with `learned` and no block still stored."""

from __future__ import annotations

import importlib

import pytest
from django.apps import apps
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from intentguard.catalog.models import Campaign, Policy, Product
from intentguard.orgs.models import Membership
from support.windows import day, decide, script_scores, ticking_clock, versions, windowed_campaign

pytestmark = pytest.mark.django_db(transaction=True)
DECISIONS_0012 = importlib.import_module(
    "intentguard.decisions.migrations.0012_fusion_method_learned"
)
LEARNED = {
    "schema": 1,
    "channels": ["call", "email", "form"],
    "intercept": -4.3,
    "score": {"call": 1.0, "email": 6.0, "form": 0.5},
    "presence": {"call": 0.5, "email": 0.0, "form": 0.0},
    "fitted_by": "",
}


def _migrate_decisions(name: str | None) -> None:
    executor = MigrationExecutor(connection)
    leaves = executor.loader.graph.leaf_nodes()
    if name is not None:
        leaves = [node for node in leaves if node[0] != "decisions"] + [("decisions", name)]
    executor.migrate(leaves)


def _definition(name: str) -> str:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = %s", [name]
        )
        (found,) = cursor.fetchone()
    return str(found)


def test_the_check_says_learned_and_its_reverse_waits_for_none(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    script_scores(monkeypatch)
    ticking_clock(monkeypatch)
    try:
        campaign = windowed_campaign(owner, product, fusion="learned", config={"learned": LEARNED})
        decide(owner, campaign, score=0.55, at=day(11, 5))
        (version,) = versions(campaign)
        assert version.fusion_method == "learned"
        assert "learned" in _definition("ck_decision_fusion_method")

        with pytest.raises(RuntimeError, match="say learned"):
            DECISIONS_0012.refuse_while_used(apps, None)
        with pytest.raises(RuntimeError, match="say learned"):
            _migrate_decisions("0011_decision_review_reason")
        assert "learned" in _definition("ck_decision_fusion_method")
    finally:
        _migrate_decisions(None)


def test_the_reverse_is_clean_when_no_version_says_learned() -> None:
    try:
        _migrate_decisions("0011_decision_review_reason")
        assert "learned" not in _definition("ck_decision_fusion_method")
    finally:
        _migrate_decisions(None)
    assert "learned" in _definition("ck_decision_fusion_method")


def _policy(campaign: Campaign, **fields: object) -> None:
    current = Policy.objects.filter(campaign=campaign).latest("version")
    kept = {
        f.name: getattr(current, f.name)
        for f in Policy._meta.concrete_fields
        if f.name not in ("id", "created_at", "updated_at", "version", *fields)
    }
    Policy.objects.create(**kept, **fields, version=current.version + 1)


def test_the_database_holds_the_learned_blocks_shape(product: Product) -> None:
    campaign = Campaign.objects.get(product=product, is_default=True)
    _policy(campaign, fusion="learned", config={"note": "a version from before 4.9"})
    _policy(campaign, fusion="learned", config={"learned": LEARNED})
    for bad in (
        5,
        [LEARNED],
        {**LEARNED, "schema": 2},
        {**LEARNED, "schema": 1.0},
        {**LEARNED, "schema": "1"},  # `catalog/0014`: a number, never the string
        {},
    ):
        with pytest.raises(IntegrityError, match="ck_policy_learned_shape"), transaction.atomic():
            _policy(campaign, fusion="learned", config={"learned": bad})
    assert Policy.objects.filter(campaign=campaign).count() == 3

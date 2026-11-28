"""`decisions/0005_decision_provenance` on a populated database, both ways.

The test database is built fresh, so the suite never otherwise runs the migration
over existing rows, nor its reverse. This test migrates back to the state before
the slice, writes decisions through the historic models, migrates forward (the
rows keep their timestamps, read `engine`, and the view shows them) and back (v1
returns with its 14 columns and the same rows), and shows that the reverse refuses
to drop the provenance of a human version.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.state import StateApps

from intentguard.decisions.models import CurrentDecision

pytestmark = pytest.mark.django_db(transaction=True)

# Only decisions and customers go back; every other app stays at its head (the
# organization table has slice 2.3's review settings, which the historic model must know).
BEFORE = [
    ("decisions", "0004_currentdecision_view_model"),
    ("customers", "0002_phone_identifiers_e164"),
    ("orgs", "0006_review_settings"),
]
AFTER = [("decisions", "0005_decision_provenance")]
V1_COLUMNS = [
    "id",
    "created_at",
    "updated_at",
    "window_id",
    "version",
    "status",
    "engine_resolution",
    "to_stop",
    "aggregate_score",
    "reason",
    "campaign_id",
    "customer_id",
    "org_id",
    "policy_id",
]


def _migrate(targets: list[tuple[str, str]]) -> StateApps:
    executor = MigrationExecutor(connection)
    executor.migrate(targets)
    executor.loader.build_graph()
    return executor.loader.project_state(targets).apps


def _migrate_to_head() -> None:
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def _query(sql: str) -> list[tuple[Any, ...]]:
    with connection.cursor() as cursor:
        cursor.execute(sql)
        return [tuple(row) for row in cursor.fetchall()]


def _view_columns() -> list[str]:
    return [
        name
        for (name,) in _query(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_schema = current_schema() AND table_name = 'decisions_current'"
            " ORDER BY ordinal_position"
        )
    ]


def _decision_rows() -> list[tuple[Any, ...]]:
    return _query(
        "SELECT id, created_at, updated_at, version, status, engine_resolution"
        " FROM decisions_decision ORDER BY version"
    )


def _seed(apps: StateApps) -> tuple[Any, Any, Any]:
    """An organization with one customer and two engine versions, written as the code
    before the slice wrote them (no provenance columns)."""
    org = apps.get_model("orgs", "Organization").objects.create(slug="mig", name="Mig")
    product = apps.get_model("catalog", "Product").objects.create(org=org, code="mig", name="Mig")
    campaign = apps.get_model("catalog", "Campaign").objects.create(
        org=org, product=product, name="Default", is_default=True
    )
    policy = apps.get_model("catalog", "Policy").objects.create(
        org=org, campaign=campaign, version=1
    )
    customer = apps.get_model("customers", "Customer").objects.create(org=org, mid="MID-000001")
    Decision = apps.get_model("decisions", "Decision")
    common = {"org": org, "customer": customer, "campaign": campaign, "policy": policy}
    Decision.objects.create(
        version=1,
        status="DECIDED",
        engine_resolution="Interested",
        to_stop=False,
        aggregate_score=0.8,
        reason="v1",
        **common,
    )
    newest = Decision.objects.create(
        version=2,
        status="REQUIRES_REVIEW",
        engine_resolution=None,
        to_stop=None,
        aggregate_score=0.5,
        reason="v2",
        **common,
    )
    return org, customer, newest


def test_existing_decisions_survive_the_provenance_migration_both_ways() -> None:
    try:
        apps = _migrate(BEFORE)
        assert _view_columns() == V1_COLUMNS
        org, customer, newest = _seed(apps)
        before = _decision_rows()
        assert len(before) == 2 and _query("SELECT id FROM decisions_current") == [(newest.pk,)]

        apps = _migrate(AFTER)

        # Forward: no row changed (the append-only trigger would have refused an UPDATE),
        # every row reads as an engine version, and v2 shows the pair under its customer.
        assert _decision_rows() == before
        assert _query(
            "SELECT DISTINCT source, created_by_id, supersedes_id FROM decisions_decision"
        ) == [("engine", None, None)]
        assert len(_view_columns()) == 18
        assert _query(
            "SELECT id, customer_id, decided_customer_id, source FROM decisions_current"
        ) == [(newest.pk, customer.pk, customer.pk, "engine")]
        Decision = apps.get_model("decisions", "Decision")
        assert Decision.objects.get(pk=newest.pk).source == "engine"

        apps = _migrate(BEFORE)

        # Back: v1 again, over the same rows.
        assert _view_columns() == V1_COLUMNS
        assert _decision_rows() == before
        assert _query("SELECT id FROM decisions_current") == [(newest.pk,)]

        # A human version (slice 2.3) has provenance that reversing would drop: refused.
        # At head the database requires its review and the review's audit event too.
        _migrate_to_head()
        _override_at_head(org, customer, newest.pk)
        with pytest.raises(RuntimeError, match="review"):
            _migrate(BEFORE)
        # The refusal came first, before anything was dropped: the review, the invariant
        # triggers and the view are all still there.
        assert _query("SELECT count(*) FROM reviews_review") == [(1,)]
        assert _query("SELECT tgname FROM pg_trigger WHERE tgname = 'ctrg_review_audit_event'") == [
            ("ctrg_review_audit_event",)
        ]
        # The head's view, whatever later slices add to it (4.7's v3 and v4 did).
        assert set(_view_columns()) == {f.column for f in CurrentDecision._meta.concrete_fields}
    finally:
        _migrate_to_head()


def _override_at_head(org: Any, customer: Any, engine_id: Any) -> None:
    """An override version with the review and the audit event the constraint triggers
    require, written through the head state's historic models in one transaction."""
    executor = MigrationExecutor(connection)
    apps = executor.loader.project_state(executor.loader.graph.leaf_nodes()).apps
    Decision = apps.get_model("decisions", "Decision")
    engine = Decision.objects.get(pk=engine_id)
    user = apps.get_model("accounts", "User").objects.create(
        email="reviewer@example.com", password="!", is_active=True
    )
    with transaction.atomic():
        override = Decision.objects.create(
            org_id=org.pk,
            customer_id=customer.pk,
            campaign_id=engine.campaign_id,
            policy_id=engine.policy_id,
            version=engine.version + 1,
            status="DECIDED",
            engine_resolution="Not interested",
            to_stop=True,
            aggregate_score=0.5,
            reason="override",
            source="override",
            created_by=user,
            supersedes=engine,
        )
        review = apps.get_model("reviews", "Review").objects.create(
            org_id=org.pk,
            kind="override",
            decision=engine,
            resulting_decision=override,
            reviewer=user,
            reviewer_role="owner",
            verdict="not_interested",
            note="the customer called back and asked us to stop",
        )
        apps.get_model("audit", "AuditEvent").objects.create(
            org_id=org.pk,
            action="decision.overridden",
            subject_type="review",
            subject_id=review.pk,
            actor_kind="member",
            actor_user_id=user.pk,
            actor_display=user.email,
            actor_role="owner",
        )

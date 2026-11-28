"""`datasets/0004_annotation` and `0005_annotation_append_only` on a database holding
labelled examples, both ways.

The test database is built fresh, so the suite never otherwise runs the migration over
existing rows. Labelled examples are append-only: their trigger refuses UPDATE. The new
columns are added with `ADD COLUMN ... DEFAULT`, which writes no row version in
Postgres, so the migration applies, and the existing row reads `communication` with
blank annotation columns, byte for byte otherwise unchanged. Back again, the columns
go and the row stays; with an annotation recorded, the reverse is refused.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.state import StateApps

pytestmark = pytest.mark.django_db(transaction=True)

# The communications app stays at its head (its rows have the origin stamp).
STAMPED = ("communications", "0007_communication_origin")
BEFORE = [("datasets", "0003_registry"), STAMPED]
AFTER = [("datasets", "0005_annotation_append_only"), STAMPED]
ORIGINAL_ROWS = (
    "SELECT id, created_at, updated_at, label, source, annotator_role, origin, consent,"
    " text_sha256, model_label, model_score, annotator_id, communication_id, org_id"
    " FROM datasets_labeledexample"
)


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


def _communication(apps: StateApps, slug: str, *, data_origin: str = "real") -> Any:
    """A communication of a new organization, written through the historic models."""
    org = apps.get_model("orgs", "Organization").objects.create(
        slug=slug, name=slug, data_origin=data_origin
    )
    product = apps.get_model("catalog", "Product").objects.create(org=org, code="mig", name="Mig")
    campaign = apps.get_model("catalog", "Campaign").objects.create(
        org=org, product=product, name="Default", is_default=True
    )
    customer = apps.get_model("customers", "Customer").objects.create(org=org, mid="MID-000001")
    return apps.get_model("communications", "Communication").objects.create(
        org=org,
        customer=customer,
        campaign=campaign,
        idempotency_key=f"{slug}-1",
        event_time=datetime(2026, 10, 1, tzinfo=UTC),
        text="Customer: Yes, send it.",
        text_sha256="0" * 64,
    )


def _seed(apps: StateApps) -> Any:
    """A review's labelled example, written through the models before the slice."""
    communication = _communication(apps, "mig")
    org = communication.org
    user = apps.get_model("accounts", "User").objects.create(
        email="mig@example.com", password="!", is_active=True
    )
    return apps.get_model("datasets", "LabeledExample").objects.create(
        org=org,
        communication=communication,
        label="INTERESTED",
        source="review",
        annotator=user,
        annotator_role="owner",
        origin="real",
        consent="not_granted",
        text_sha256="0" * 64,
    )


def test_existing_examples_survive_the_annotation_migration_both_ways() -> None:
    try:
        apps = _migrate(BEFORE)
        example = _seed(apps)
        before = _query(ORIGINAL_ROWS)

        apps = _migrate(AFTER)

        # Forward: the row is untouched (the trigger would have refused an UPDATE) and
        # reads as a communication-scoped example with blank annotation columns.
        assert _query(ORIGINAL_ROWS) == before
        assert _query(
            "SELECT scope, scenario, style, agreement, case_key, annotation_item_id"
            " FROM datasets_labeledexample"
        ) == [("communication", "", "", "", "", None)]
        LabeledExample = apps.get_model("datasets", "LabeledExample")
        assert LabeledExample.objects.get(pk=example.pk).scope == "communication"
        assert {
            name
            for (name,) in _query(
                "SELECT tgname FROM pg_trigger WHERE tgname IN"
                " ('trg_annotation_append_only', 'trg_adjudication_append_only')"
            )
        } == {"trg_annotation_append_only", "trg_adjudication_append_only"}

        apps = _migrate(BEFORE)

        # Back: the columns and tables go, the row stays.
        assert _query(ORIGINAL_ROWS) == before
        assert _query(
            "SELECT count(*) FROM information_schema.tables"
            " WHERE table_name IN ('datasets_annotation', 'datasets_annotationtask')"
        ) == [(0,)]
    finally:
        _migrate_to_head()


def test_the_reverse_is_refused_while_an_annotation_exists() -> None:
    try:
        apps = _migrate(AFTER)
        example = _seed_annotation(apps)

        with pytest.raises(RuntimeError, match="datasets_annotation holds 1 row"):
            _migrate(BEFORE)

        assert _query("SELECT count(*) FROM datasets_annotation") == [(1,)]
        assert example is not None
    finally:
        _migrate_to_head()


def _seed_annotation(apps: StateApps) -> Any:
    example = _seed(apps)
    task = apps.get_model("datasets", "AnnotationTask").objects.create(
        org=example.org, name="mig", created_by=example.annotator
    )
    item = apps.get_model("datasets", "AnnotationItem").objects.create(
        org=example.org, task=task, communication=example.communication, position=1
    )
    return apps.get_model("datasets", "Annotation").objects.create(
        org=example.org,
        item=item,
        annotator=example.annotator,
        annotator_role="owner",
        label="INTERESTED",
    )


ORIGIN_BEFORE = [("communications", "0006_inbox_manifest")]
ORIGIN_AFTER = [("communications", "0007_communication_origin")]


def test_existing_communications_take_their_organizations_origin() -> None:
    """`communications/0007` stamps the rows already stored with their organization's
    flag as it is then; new rows are stamped by ingest."""
    try:
        apps = _migrate(ORIGIN_BEFORE)
        real = _communication(apps, "real")
        invented = _communication(apps, "invented", data_origin="synthetic")

        _migrate(ORIGIN_AFTER)

        assert dict(_query("SELECT id, origin FROM communications_communication")) == {
            invented.pk: "synthetic",
            real.pk: "real",
        }
    finally:
        _migrate_to_head()

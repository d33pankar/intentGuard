"""`datasets/0007_case_items` (slice 4.9) on a database holding annotation items and
dataset items, both ways.

The test database is built fresh, so the suite never otherwise runs the migration over
existing rows. Dataset items are append-only: their trigger refuses UPDATE. The new
columns are added with `ADD COLUMN ... DEFAULT`, which writes no row version, so the
migration applies, and the existing rows read as communications' (kind
`communication`, no case, no case label, order 0). Back again, the columns go and the
rows stay; with a case item recorded, the reverse is refused before anything is undone.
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
HEADS = [("communications", "0011_unguarded_recent")]
BEFORE = [("datasets", "0006_labeledexample_case_key"), *HEADS]
AFTER = [("datasets", "0007_case_items"), *HEADS]


def _migrate(targets: list[tuple[str, str]]) -> StateApps:
    executor = MigrationExecutor(connection)
    executor.migrate(targets)
    executor.loader.build_graph()
    return executor.loader.project_state(targets).apps


def _migrate_to_head() -> None:
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def _seed(apps: StateApps) -> dict[str, Any]:
    """A task with one communication's item, and a version with one item, written
    through the models before the slice."""
    org = apps.get_model("orgs", "Organization").objects.create(slug="mig", name="mig")
    product = apps.get_model("catalog", "Product").objects.create(org=org, code="mig", name="Mig")
    campaign = apps.get_model("catalog", "Campaign").objects.create(
        org=org, product=product, name="Default", is_default=True
    )
    customer = apps.get_model("customers", "Customer").objects.create(org=org, mid="MID-000001")
    communication = apps.get_model("communications", "Communication").objects.create(
        org=org,
        customer=customer,
        campaign=campaign,
        idempotency_key="mig-1",
        event_time=datetime(2026, 10, 1, tzinfo=UTC),
        text="Customer: Yes, send it.",
        text_sha256="0" * 64,
        origin="real",
    )
    user = apps.get_model("accounts", "User").objects.create(
        email="mig@example.com", password="!", is_active=True
    )
    task = apps.get_model("datasets", "AnnotationTask").objects.create(
        org=org, name="Calls", created_by=user
    )
    item = apps.get_model("datasets", "AnnotationItem").objects.create(
        org=org, task=task, communication=communication, position=1
    )
    dataset = apps.get_model("datasets", "Dataset").objects.create(
        org=org, name="calls", task="intent", label_rule="wts-label-rule-1"
    )
    version = apps.get_model("datasets", "DatasetVersion").objects.create(
        dataset=dataset,
        version=1,
        source="annotation",
        manifest={},
        manifest_sha256="1" * 64,
        content_sha256="2" * 64,
        item_count=1,
    )
    row = apps.get_model("datasets", "DatasetItem").objects.create(
        version=version,
        key=str(communication.pk),
        split="test",
        label="INTERESTED",
        text_sha256="0" * 64,
    )
    return {
        "org": org,
        "customer": customer,
        "campaign": campaign,
        "task": task,
        "item": item,
        "row": row,
        "user": user,
    }


def test_the_migration_reads_existing_rows_as_communications_both_ways() -> None:
    try:
        seeded = _seed(_migrate(BEFORE))

        apps = _migrate(AFTER)

        item = apps.get_model("datasets", "AnnotationItem").objects.get(pk=seeded["item"].pk)
        assert (item.kind, item.customer_id, item.campaign_id, item.window_id) == (
            "communication",
            None,
            None,
            "",
        )
        task = apps.get_model("datasets", "AnnotationTask").objects.get(pk=seeded["task"].pk)
        assert task.kind == "communication"
        row = apps.get_model("datasets", "DatasetItem").objects.get(pk=seeded["row"].pk)
        assert (row.case_label, row.order, row.label) == ("", 0, "INTERESTED")

        back = _migrate(BEFORE)

        assert (
            back.get_model("datasets", "AnnotationItem")
            .objects.filter(pk=seeded["item"].pk)
            .exists()
        )
        assert (
            back.get_model("datasets", "DatasetItem").objects.filter(pk=seeded["row"].pk).exists()
        )
    finally:
        _migrate_to_head()


def test_the_reverse_is_refused_while_a_case_item_exists() -> None:
    try:
        seeded = _seed(_migrate(BEFORE))
        apps = _migrate(AFTER)
        task = apps.get_model("datasets", "AnnotationTask").objects.create(
            org_id=seeded["org"].pk, name="Cases", kind="case", created_by_id=seeded["user"].pk
        )
        apps.get_model("datasets", "AnnotationItem").objects.create(
            org_id=seeded["org"].pk,
            task=task,
            kind="case",
            customer_id=seeded["customer"].pk,
            campaign_id=seeded["campaign"].pk,
            window_id="2026-10",
            window_start=datetime(2026, 10, 1, tzinfo=UTC),
            window_end=datetime(2026, 11, 1, tzinfo=UTC),
            position=1,
        )

        with pytest.raises(RuntimeError, match="datasets_annotationitem \\(case\\) 1"):
            _migrate(BEFORE)

        with connection.cursor() as cursor:  # nothing was undone
            cursor.execute("SELECT count(*) FROM datasets_annotationitem WHERE kind = 'case'")
            assert cursor.fetchone() == (1,)
    finally:
        _migrate_to_head()


DIGESTS = [("datasets", "0008_case_digests"), *HEADS]


def test_0008_reads_existing_readings_blank_and_its_reverse_keeps_digests() -> None:
    """`datasets/0008_case_digests` over an annotation written before it: the reading
    reads a blank digest. With a digest recorded, its reverse is refused."""
    try:
        seeded = _seed(_migrate(BEFORE))
        apps = _migrate(AFTER)
        annotation = apps.get_model("datasets", "Annotation").objects.create(
            org_id=seeded["org"].pk,
            item_id=seeded["item"].pk,
            annotator_id=seeded["user"].pk,
            annotator_role="owner",
            label="INTERESTED",
        )

        apps = _migrate(DIGESTS)

        assert (
            apps.get_model("datasets", "Annotation").objects.get(pk=annotation.pk).texts_digest
            == ""
        )
        with connection.cursor() as cursor:  # a digest, as a case's reading records one
            cursor.execute("ALTER TABLE datasets_annotation DISABLE TRIGGER USER")
            cursor.execute("UPDATE datasets_annotation SET texts_digest = %s", ["a" * 64])
            cursor.execute("ALTER TABLE datasets_annotation ENABLE TRIGGER USER")
        with pytest.raises(RuntimeError, match="datasets_annotation digest"):
            _migrate(AFTER)
    finally:
        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE datasets_annotation DISABLE TRIGGER USER")
            cursor.execute("DELETE FROM datasets_annotation")
            cursor.execute("ALTER TABLE datasets_annotation ENABLE TRIGGER USER")
        _migrate_to_head()


BLIND = [("datasets", "0009_case_blindness"), *HEADS]


def test_0009_gives_existing_cases_their_adder_and_secret_order() -> None:
    """A case item written by a stack that applied 0007 and 0008: 0009 takes the task's
    creator as its adder and computes its order key as `services.cases` does; with a
    case item recorded, its reverse is refused."""
    from intentguard.datasets.services.cases import case_of, order_key
    from intentguard.domain.cases import stored_window

    try:
        seeded = _seed(_migrate(BEFORE))
        apps = _migrate(DIGESTS)
        task = apps.get_model("datasets", "AnnotationTask").objects.create(
            org_id=seeded["org"].pk, name="Cases", kind="case", created_by_id=seeded["user"].pk
        )
        start, end = datetime(2026, 10, 1, tzinfo=UTC), datetime(2026, 11, 1, tzinfo=UTC)
        item = apps.get_model("datasets", "AnnotationItem").objects.create(
            org_id=seeded["org"].pk,
            task=task,
            kind="case",
            customer_id=seeded["customer"].pk,
            campaign_id=seeded["campaign"].pk,
            window_id="2026-10",
            window_start=start,
            window_end=end,
            position=1,
        )

        apps = _migrate(BLIND)

        backfilled = apps.get_model("datasets", "AnnotationItem").objects.get(pk=item.pk)
        case = case_of(
            seeded["customer"].pk, seeded["campaign"].pk, stored_window("2026-10", start, end)
        )
        assert backfilled.added_by_id == seeded["user"].pk
        assert backfilled.order_key == order_key(task.pk, case)
        with pytest.raises(RuntimeError, match="0009 would drop 1 case item adder"):
            _migrate(DIGESTS)
    finally:
        _migrate_to_head()

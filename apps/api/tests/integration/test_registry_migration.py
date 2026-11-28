"""`modelregistry/0004_registry_v2`, `0005_promotions` and `0006_version_pinned`,
`catalog/0004_policy_model` and `communications/0008_requested_model_version` on a
database that holds model versions, policy versions and runs that name model versions,
both ways (ADR-0030).

The test database is built fresh, so the suite never otherwise runs these migrations
over existing rows. The built-ins stay the project's and take their name as their
family; a disabled one gets the promotion row its history needs, so the deferred
checks hold; policy versions, which are append-only, keep every byte and name no
model; runs keep the model version they named. Back again, the columns and the
promotion table go and every row stays; with an organization's model, a promotion of
staff's or a policy that names a model, the reverse is refused.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.state import StateApps

from intentguard.catalog.models import Product
from intentguard.communications.models import Communication
from intentguard.communications.services import IngestRequest, ingest
from intentguard.modelregistry.services import sync_registry
from intentguard.orgs.models import Membership

pytestmark = pytest.mark.django_db(transaction=True)

SLICE = ("modelregistry", "catalog", "communications")


def _targets(modelregistry: str, catalog: str, communications: str) -> list[tuple[str, str]]:
    """The slice's apps at the given migrations and every other app at its head, so the
    historic models know every column the database holds."""
    leaves = MigrationExecutor(connection).loader.graph.leaf_nodes()
    return [node for node in leaves if node[0] not in SLICE] + [
        ("modelregistry", modelregistry),
        ("catalog", catalog),
        ("communications", communications),
    ]


BEFORE = ("0003_seed_zeroshot", "0003_policy_fks_protect", "0007_communication_origin")
AFTER = ("0006_version_pinned", "0004_policy_model", "0008_requested_model_version")
PINNED_COLUMN = (
    "SELECT count(*) FROM information_schema.columns WHERE table_name ="
    " 'communications_communication' AND column_name = 'requested_model_version_id'"
)
POLICY_ROWS = (
    "SELECT id, created_at, updated_at, campaign_id, version, threshold, review_low,"
    " review_high, cost_false_stop, cost_false_continue, fusion, config, note,"
    " created_by_id, org_id FROM catalog_policy ORDER BY version"
)
CALL = "Agent: Calling about the card. Customer: Yes please, send me the details."
RUN_ROWS = (
    "SELECT id, registered_model_id, model_name, model_version FROM experiments_experimentrun"
)


def _migrate(names: tuple[str, str, str]) -> StateApps:
    targets = _targets(*names)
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


def _seed(apps: StateApps) -> dict[str, Any]:
    """Model versions as `sync_models` left them (zeroshot disabled by hand), a campaign
    with two policy versions, and a run that names the baseline, through the models of
    the schema before the slice."""
    ModelVersion = apps.get_model("modelregistry", "ModelVersion")
    # The rows `0002`/`0003` seed (a transactional test's flush drops them).
    baseline, _ = ModelVersion.objects.get_or_create(
        name="baseline",
        version="baseline-tfidf-lr-v1",
        defaults={"kind": "sklearn", "label": "Baseline", "is_default": True},
    )
    ModelVersion.objects.get_or_create(
        name="zeroshot",
        version="zeroshot-deberta-v3-base-mnli-fever-anli-onnx-v1",
        defaults={"kind": "onnx", "label": "Zero-shot", "prompt_styles": ["direct"]},
    )
    ModelVersion.objects.filter(name="zeroshot").update(status="disabled")
    org = apps.get_model("orgs", "Organization").objects.create(slug="mig", name="Mig")
    product = apps.get_model("catalog", "Product").objects.create(org=org, code="mig", name="Mig")
    campaign = apps.get_model("catalog", "Campaign").objects.create(
        org=org, product=product, name="Default", is_default=True
    )
    Policy = apps.get_model("catalog", "Policy")
    for version in (1, 2):
        Policy.objects.create(org=org, campaign=campaign, version=version, threshold=0.5)
    run = apps.get_model("experiments", "ExperimentRun").objects.create(
        name="phase1",
        model_name="baseline",
        model_version=baseline.version,
        dataset_version="1",
        split="val",
        registered_model=baseline,
        created_at=datetime(2026, 10, 30, tzinfo=UTC),
    )
    return {"baseline": baseline.pk, "run": run.pk, "campaign": campaign.pk}


def test_existing_rows_survive_the_registry_migration_both_ways() -> None:
    try:
        apps = _migrate(BEFORE)
        seeded = _seed(apps)
        policies, runs = _query(POLICY_ROWS), _query(RUN_ROWS)

        apps = _migrate(AFTER)

        assert _query(
            "SELECT name, family, org_id, status, is_default, artifact_sha256, artifact_size"
            " FROM modelregistry_modelversion ORDER BY name"
        ) == [
            ("baseline", "baseline", None, "active", True, "", None),
            ("zeroshot", "zeroshot", None, "disabled", False, "", None),
        ]
        assert _query(
            "SELECT m.name, p.action, p.from_status, p.to_status, p.actor_id, p.org_id"
            " FROM modelregistry_modelpromotion p"
            " JOIN modelregistry_modelversion m ON m.id = p.model_version_id"
        ) == [("zeroshot", "disable", "active", "disabled", None, None)]
        assert _query(POLICY_ROWS) == policies  # the trigger would have refused an UPDATE
        assert _query("SELECT DISTINCT model_version_id FROM catalog_policy") == [(None,)]
        assert _query(RUN_ROWS) == runs and runs[0][1] == seeded["baseline"]
        with connection.cursor() as cursor:  # the history the deferred checks walk holds
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        triggers = {name for (name,) in _query("SELECT tgname FROM pg_trigger")}
        assert {
            "ctrg_modelversion_status_promoted",
            "ctrg_modelpromotion_status_promoted",
            "ctrg_policy_model_active",
            "ctrg_modelversion_in_use",
            "trg_modelpromotion_append_only",
            "trg_modelversion_pinned",
        } <= triggers
        assert _query(PINNED_COLUMN) == [(1,)]

        apps = _migrate(BEFORE)

        assert _query(POLICY_ROWS) == policies and _query(RUN_ROWS) == runs
        assert _query(
            "SELECT count(*) FROM information_schema.tables"
            " WHERE table_name = 'modelregistry_modelpromotion'"
        ) == [(0,)]
        assert _query(
            "SELECT count(*) FROM information_schema.columns"
            " WHERE table_name = 'modelregistry_modelversion' AND column_name = 'family'"
        ) == [(0,)]
        assert _query(PINNED_COLUMN) == [(0,)]
        assert "trg_modelversion_pinned" not in {
            name for (name,) in _query("SELECT tgname FROM pg_trigger")
        }
        assert apps.get_model("modelregistry", "ModelVersion").objects.get(
            name="zeroshot"
        ).status == ("disabled")
    finally:
        _migrate_to_head()


def _tenant_model(apps: StateApps) -> Any:
    org = apps.get_model("orgs", "Organization").objects.create(slug="mig2", name="Mig2")
    return apps.get_model("modelregistry", "ModelVersion").objects.create(
        org=org,
        name="mig-tfidf",
        version="v1",
        kind="linear",
        family="tfidf",
        label="Mig",
        status="candidate",
        artifact_uri=f"models/{org.pk}/x/bundle.zip",
        artifact_sha256="a" * 64,
        artifact_size=10,
    )


def test_the_reverse_is_refused_while_an_organization_owns_a_model() -> None:
    try:
        apps = _migrate(AFTER)
        _tenant_model(apps)

        with pytest.raises(RuntimeError, match="1 organization model version"):
            _migrate(BEFORE)

        assert _query(
            "SELECT count(*) FROM modelregistry_modelversion WHERE org_id IS NOT NULL"
        ) == [(1,)]
    finally:
        _migrate_to_head()


def test_the_pins_reverse_is_refused_while_a_call_waits_to_be_scored(
    owner: Membership, product: Product
) -> None:
    """`communications/0008`'s reverse would drop the version a call still to be scored
    was settled on: refused while one holds it, done once it is scored."""
    sync_registry()
    request = IngestRequest(text=CALL, product_code=product.code, phone="9500000001")
    call = ingest(actor=owner, request=request).communication
    assert call.requested_model_version_id is not None
    without_pins = (*AFTER[:2], BEFORE[2])
    try:
        with pytest.raises(RuntimeError, match="1 communication"):
            _migrate(without_pins)
        assert _query(PINNED_COLUMN) == [(1,)]

        Communication.objects.filter(pk=call.pk).update(status="scored")
        _migrate(without_pins)
        assert _query(PINNED_COLUMN) == [(0,)]
    finally:
        _migrate_to_head()

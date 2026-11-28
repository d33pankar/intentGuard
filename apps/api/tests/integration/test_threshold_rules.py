"""Every refusal of the threshold rules (ADR-0033), one case per branch: what a source
must be (`rules.check_source`), what a threshold run's block must hold
(`rules._check_threshold`), what the service refuses before anything is recorded or
when an import is computed again (`services.thresholds`), and a policy version that
names a run with no reader connected."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from django.test import Client

from intentguard.accounts.models import User
from intentguard.catalog import services as catalog_services
from intentguard.catalog.models import Campaign, Policy, Product
from intentguard.core.errors import InvalidInputError
from intentguard.domain.decisions import PolicyParams
from intentguard.experiments.configs import ThresholdSettings
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.services import (
    NewRun,
    RunRefusedError,
    SelectionMissingError,
    SplitGuardError,
    record_run,
)
from intentguard.experiments.services import thresholds as service
from intentguard.experiments.services.rules import check_source
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import sync_registry
from intentguard.orgs.models import Organization
from intentguard.orgs.services import create_organization
from support.research import BASELINE, register_frozen, rows_for, tenant_dataset
from support.thresholds import SETTINGS, entry_of, loaded, selection_new, source_run

pytestmark = pytest.mark.django_db

OTHER = uuid.UUID("01a20000-0000-7000-8000-000000000001")


@pytest.fixture
def baseline() -> ModelVersion:
    sync_registry()
    return ModelVersion.objects.owned_by(None).get(name="baseline")


@pytest.fixture
def source(baseline: ModelVersion) -> ExperimentRun:
    return source_run(baseline)


# ---- check_source: what the val run a selection reads must be ---------------------------


def _changed(run: ExperimentRun, **fields: object) -> ExperimentRun:
    """An unsaved copy of `run` with `fields` changed: the rules read attributes only."""
    copy = ExperimentRun.objects.get(pk=run.pk)
    for name, value in fields.items():
        setattr(copy, name, value)
    return copy


@pytest.mark.parametrize(
    ("fields", "error", "message"),
    [
        ({"split": "test", "purpose": "final"}, SplitGuardError, "never a test run"),
        ({"org_id": OTHER}, RunRefusedError, "the project's runs or its own"),
        ({"kind": "calibrate"}, RunRefusedError, "not an eval run on val"),
        ({"split": "train"}, RunRefusedError, "not an eval run on val"),
        ({"config_sha256": ""}, RunRefusedError, "config file at a clean commit"),
        ({"dirty": True}, RunRefusedError, "config file at a clean commit"),
        ({"data_version_id": OTHER}, RunRefusedError, "another dataset version"),
        ({"model_version": "v0"}, RunRefusedError, "another model or prompt style"),
        ({"prompt_style": "direct"}, RunRefusedError, "another model or prompt style"),
        ({"registered_model_id": OTHER}, RunRefusedError, "another model or prompt style"),
        ({"params": {"threshold": 0.7}}, RunRefusedError, "with another policy"),
        ({"config_key": "0" * 64}, RunRefusedError, "another configuration than this one"),
    ],
    ids=[
        "test-run",
        "other-org",
        "kind",
        "train",
        "no-config",
        "dirty",
        "data",
        "model",
        "style",
        "registered",
        "policy",
        "key",
    ],
)
def test_a_source_that_is_not_a_clean_eval_val_run_of_the_model_is_refused(
    baseline: ModelVersion,
    source: ExperimentRun,
    fields: dict[str, object],
    error: type[Exception],
    message: str,
) -> None:
    data = source.data_version
    assert data is not None
    check_source(
        source,
        label="pick",
        owner=None,
        version=data,
        scorer=BASELINE,
        params=source.params,
        model=baseline,
        config_key=source.config_key,
    )  # the source as recorded is taken
    with pytest.raises(error, match=message):
        check_source(
            _changed(source, **fields),
            label="pick",
            owner=None,
            version=data,
            scorer=BASELINE,
            params=source.params,
            model=baseline,
            config_key=source.config_key,
        )


# ---- the block a threshold run holds -----------------------------------------------------


def _block(new: NewRun, **changes: object) -> NewRun:
    assert new.threshold is not None
    return replace(new, threshold={**new.threshold, **changes})


def _frozen(selection: ExperimentRun, **fields: object) -> NewRun:
    """The final run that follows `selection`, with `fields` changed."""
    data, model = selection.data_version, selection.registered_model
    assert data is not None and model is not None and selection.threshold is not None
    rows = rows_for(data, "test")
    source = ExperimentRun.objects.get(pk=selection.threshold["source_run_id"])
    defaults: dict[str, Any] = {
        "purpose": "final",
        "split": "test",
        "rows": rows,
        "threshold": service.frozen(rows, selection, seed=3),
        "source_run": None,
        "selected_by": selection,
    }
    return replace(selection_new(source, model), **{**defaults, **fields})


def _train_rows(source: ExperimentRun) -> list[Any]:
    assert source.data_version is not None
    return list(rows_for(source.data_version, "train"))


Case = Callable[[ExperimentRun, ModelVersion], NewRun]


def _selection_cases() -> dict[str, tuple[Case, str]]:
    return {
        "settings-invalid": (
            lambda s, m: _block(selection_new(s, m), settings={"cost_ratios": "x"}),
            "settings do not validate",
        ),
        "settings-not-config": (
            lambda s, m: selection_new(
                s, m, config=loaded("threshold", settings=ThresholdSettings())
            ),
            "settings are not its config's",
        ),
        "train": (
            lambda s, m: selection_new(s, m, split="train", rows=_train_rows(s)),
            "a threshold is chosen on val",
        ),
        "stage": (
            lambda s, m: _block(selection_new(s, m), stage="test"),
            "names the val run it reads",
        ),
        "no-source": (
            lambda s, m: selection_new(s, m, source_run=None),
            "names the val run it reads",
        ),
        "other-run": (
            lambda s, m: _block(selection_new(s, m), source_run_id=str(OTHER)),
            "names another run than it read",
        ),
        "no-key": (
            lambda s, m: _block(selection_new(s, m), source_config_key=None),
            "names no source configuration",
        ),
        "score-kind": (
            lambda s, m: _block(selection_new(s, m), score_kind="calibrated"),
            "score kind is not its calibration's",
        ),
    }


@pytest.mark.parametrize("case", list(_selection_cases()))
def test_a_selection_block_that_breaks_a_rule_is_refused(
    baseline: ModelVersion, source: ExperimentRun, case: str
) -> None:
    build, message = _selection_cases()[case]
    with pytest.raises(RunRefusedError, match=message):
        record_run(build(source, baseline))
    assert not ExperimentRun.objects.filter(kind="threshold").exists()


def test_a_test_run_refuses_what_its_selection_did_not_freeze(
    baseline: ModelVersion, source: ExperimentRun
) -> None:
    selection = record_run(selection_new(source, baseline))
    frozen = service.frozen(rows_for(selection.data_version, "test"), selection, seed=3)  # type: ignore[arg-type]
    other = ThresholdSettings(cost_ratios=(2.0,), review_costs=())

    for fields, error, message in (
        ({"source_run": source}, RunRefusedError, "reads no other run's rows"),
        (
            {"threshold": {**frozen, "source_config_key": "0" * 64}},
            RunRefusedError,
            "reads no other run's rows",
        ),
        (
            {
                "config": loaded("threshold", settings=other),
                "threshold": {**frozen, "settings": other.model_dump(mode="json")},
            },
            RunRefusedError,
            "other values than run",
        ),
        ({"threshold": {**frozen, "stage": "selection"}}, RunRefusedError, "other values than run"),
        ({"selected_by": source}, SelectionMissingError, "follows a threshold run"),
    ):
        with pytest.raises(error, match=message):
            record_run(_frozen(selection, **fields))
    assert record_run(_frozen(selection)).selected_by_id == selection.pk


# ---- the service: before anything is recorded, and an import computed again -------------


def test_the_service_refuses_before_anything_is_recorded(
    baseline: ModelVersion, source: ExperimentRun, org: Organization
) -> None:
    data = source.data_version
    assert data is not None
    tenant = tenant_dataset(org)  # its val split holds one UNCERTAIN item and nothing else
    with pytest.raises(InvalidInputError, match="no stop-or-continue item in its val split"):
        service.check_judged(tenant.version, "val", label="pick")
    service.check_judged(data, "val", label="pick")

    other = create_organization(
        name="Beta",
        slug="beta",
        owner=User.objects.create_user(email="b@example.com", password=None),
    )
    theirs = source_run(baseline, owner=other)
    for run_id, owner in ((theirs.pk, None), (theirs.pk, org), (OTHER, None)):
        with pytest.raises(InvalidInputError, match="may read no run"):
            service.source_of(
                run_id,
                label="pick",
                owner=owner,
                version=data,
                entry=entry_of(baseline),
                params=PolicyParams(),
            )
    assert service.calibration_of(None, None) is None


def test_an_import_whose_block_cannot_be_computed_again_is_refused(
    baseline: ModelVersion, source: ExperimentRun
) -> None:
    selection = record_run(selection_new(source, baseline))
    recorded = selection.threshold
    assert recorded is not None
    rows = service.rows_of(selection)

    with pytest.raises(RunRefusedError, match="config's settings do not validate"):
        service.block_again(
            purpose="selection",
            rows=rows,
            recorded=recorded,
            config={"thresholds": {"cost_ratios": [0]}},
            seed=3,
            selected_by=None,
        )
    with pytest.raises(RunRefusedError, match="follows a selection run"):
        service.block_again(
            purpose="final", rows=rows, recorded=recorded, config={}, seed=3, selected_by=None
        )
    assert (
        service.block_again(
            purpose="selection",
            rows=rows,
            recorded=recorded,
            config=selection.config,
            seed=3,
            selected_by=None,
        )
        == recorded
    )
    with pytest.raises(RunRefusedError, match="names no run"):
        service.source_run_id({"source_run_id": "not-a-run"})
    assert service.source_run_id(None) is None and service.source_run_id({}) is None
    assert SETTINGS.cost_ratios == (1.0, 5.0)


def test_with_no_reader_connected_no_version_names_a_run(
    owner_client: Client,
    product: Product,
    baseline: ModelVersion,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from support.thresholds import threshold_run

    run = threshold_run(baseline)
    choice: dict[str, Any] = run.metrics["threshold"]["choices"][0]
    campaign = Campaign.objects.get(product=product, is_default=True)
    body = {
        "threshold": choice["threshold"],
        "review_low": choice["review_low"],
        "review_high": choice["review_high"],
        "cost_false_stop": choice["costs"]["false_stop"],
        "cost_false_continue": choice["costs"]["false_continue"],
        "cost_review": choice["costs"]["review"],
        "model_version_id": str(baseline.pk),
        "source_run_id": str(run.pk),
    }
    monkeypatch.setattr(catalog_services, "_source_reader", [])

    response = owner_client.post(
        f"/api/v1/campaigns/{campaign.pk}/policies", body, content_type="application/json"
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "policy_run_mismatch"
    assert Policy.objects.filter(campaign=campaign).count() == 1
    monkeypatch.undo()
    taken = owner_client.post(
        f"/api/v1/campaigns/{campaign.pk}/policies", body, content_type="application/json"
    )
    assert taken.status_code == 201, taken.content
    assert register_frozen().version == run.data_version

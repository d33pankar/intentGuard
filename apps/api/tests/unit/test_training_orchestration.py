"""`manage.py train`'s orchestration (ADR-0031), with the `tfidf` trainer, which needs no
`train` group: a config becomes a run, a bundle and a candidate; a seed repeats; the
train items a guard decides are left out; the probe can refuse a configuration, and
its run says so. Each test works in a throwaway checkout of the frozen benchmark
(`support.training`), so commits, exports and kept bundles are real."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from dataclasses import asdict
from pathlib import Path

import pytest
from django.test import override_settings

from intentguard.audit.models import AuditEvent
from intentguard.domain.decisions import PolicyParams
from intentguard.experiments.export_format import RunExport, load
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.services import (
    DirtyTreeError,
    NewRun,
    RunRefusedError,
    ScorerIdentity,
    import_run,
    record_run,
)
from intentguard.experiments.services.training import TrainOutcome, train_config
from intentguard.experiments.train_config import load_train_config
from intentguard.modelregistry.models import ModelStatus, ModelVersion
from intentguard.modelregistry.services import ModelVersionTakenError, scorer_for
from intentguard.orgs.models import Organization
from intentguard.scoring import artifacts, registry, tfidf
from intentguard.scoring.benchmark import Record, evaluate
from intentguard.scoring.dataset_files import read_folder
from intentguard.scoring.pipeline import assess, prepare
from intentguard.scoring.training import Probe, TrainingData
from intentguard.scoring.training.tfidf import TfidfTrainer
from support.research import FROZEN, Checkout, register_frozen, rows_for
from support.training import member, roomy_disk, training_checkout, write_config  # noqa: F401 - roomy_disk is a fixture

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("roomy_disk")]


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Checkout]:
    repo = training_checkout(tmp_path)
    monkeypatch.setattr(artifacts, "_cache_dir", tmp_path / "models")
    registry.forget_bundle_scorers()
    with override_settings(REPO_ROOT=repo.root):
        yield repo
    registry.forget_bundle_scorers()


def _train(checkout: Checkout, config: Path, **options: object) -> TrainOutcome:
    loaded = load_train_config(config, repo_root=checkout.root)
    return train_config(loaded, repo_root=checkout.root, **options)  # type: ignore[arg-type]


def _records(split: str) -> list[Record]:
    return read_folder(FROZEN).records(split, purpose="selection")


def _export(path: Path) -> RunExport:
    export = load(path.read_bytes(), source=path.name)
    assert export is not None
    return export


def test_a_config_becomes_a_run_a_bundle_and_a_candidate(
    checkout: Checkout, org: Organization
) -> None:
    config = write_config(checkout)
    head = checkout.commit()

    outcome = _train(checkout, config, register=True, org=org)

    run, model = outcome.run, outcome.model
    assert model is not None and outcome.bundle is not None
    assert (run.kind, run.purpose, run.split, run.org_id) == ("train", "selection", "val", org.pk)
    assert (run.model_name, run.model_version) == ("acme-tfidf", "v1")
    assert (run.commit, run.dirty) == (head, False)
    assert run.config_path == config.relative_to(checkout.root).as_posix()
    assert len(run.rows) == 17 and run.metrics["n"] == 17
    assert (model.org_id, model.status, model.family) == (org.pk, ModelStatus.CANDIDATE, "tfidf")
    assert model.metrics["run_id"] == str(run.pk)
    assert model.metrics["accuracy"] == run.metrics["accuracy"]
    # The run scored these bytes: the bundle as built and verified, kept and registered.
    sha = run.artifacts["bundle_sha256"]
    assert sha == model.artifact_sha256 == hashlib.sha256(outcome.bundle.read_bytes()).hexdigest()
    assert outcome.bundle == checkout.root / "var" / "artifacts" / f"{sha}.zip"
    assert run.artifacts["bundle_file"] == f"var/artifacts/{sha}.zip"
    assert model.config["config_sha256"] == run.config_sha256
    assert model.config["dataset"] == "wts-synthetic" and model.config["split"] == "train"
    event = AuditEvent.objects.get(action="model.registered", subject_id=str(model.pk))
    assert (event.actor_kind, event.actor_display) == ("system", "train")
    # The worker's scorer of the registered version scores val as the run recorded.
    rows = evaluate(_records("val"), scorer_for(model), PolicyParams())
    assert [asdict(row) for row in rows] == run.rows
    # An organization's run stays in its database: no export beside the config.
    assert outcome.export is None
    assert not (config.parent / "results").exists()


def test_a_seed_repeats(checkout: Checkout, org: Organization) -> None:
    first = _train(checkout, write_config(checkout, "one", version="v1"), register=True, org=org)
    second = _train(checkout, write_config(checkout, "two", version="v2"), register=True, org=org)

    assert first.bundle is not None and second.bundle is not None
    assert member(first.bundle, tfidf.MEMBER) == member(second.bundle, tfidf.MEMBER)
    assert first.run.rows == second.run.rows
    # The manifests differ (each names its config), so the bundles are two versions.
    assert first.bundle != second.bundle


def test_the_train_items_a_guard_decides_are_left_out(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[TrainingData] = []
    original = TfidfTrainer.train

    def spy(self: TfidfTrainer, data: TrainingData) -> object:
        seen.append(data)
        return original(self, data)

    monkeypatch.setattr(TfidfTrainer, "train", spy)
    outcome = _train(checkout, write_config(checkout))

    baseline = registry.get_scorer("baseline")
    guarded = {
        record.id
        for record in _records("train")
        if assess(prepare(record.text), baseline, PolicyParams()).guard is not None
    }
    (data,) = seen
    assert guarded, "the frozen train split holds guard items"
    assert set(data.left_out) == guarded
    assert set(outcome.run.artifacts["training"]["left_out"]) == guarded
    assert {example.key for example in data.train} == {r.id for r in _records("train")} - guarded
    assert len(data.val) == 17  # the val split is scored whole, guards first


def test_without_register_the_run_is_the_projects_and_is_exported(checkout: Checkout) -> None:
    outcome = _train(checkout, write_config(checkout), probe=True)

    run = outcome.run
    assert run.org_id is None and outcome.model is None and outcome.export is not None
    assert "bundle_sha256" not in run.artifacts
    assert run.artifacts["probe"]["steps"] == 1  # tfidf: one fit is one step
    assert run.artifacts["training"]["family"] == "tfidf"
    imported = import_run(_export(outcome.export))
    assert imported.run.pk == run.pk and not imported.created


def test_a_probe_over_the_limit_records_a_not_run_run(
    checkout: Checkout, org: Organization, monkeypatch: pytest.MonkeyPatch
) -> None:
    slow = Probe(steps=20, seconds_per_step=90.0, planned_steps=55)
    monkeypatch.setattr(TfidfTrainer, "probe", lambda self, data, steps=20: slow)

    def never(self: TfidfTrainer, data: TrainingData) -> None:
        raise AssertionError("a refused configuration is not trained")

    monkeypatch.setattr(TfidfTrainer, "train", never)
    project = _train(checkout, write_config(checkout, "slow"), probe=True)
    tenant = _train(checkout, write_config(checkout, "slower"), probe=True, register=True, org=org)

    for outcome in (project, tenant):
        assert outcome.not_run
        run = outcome.run
        assert run.rows == [] and run.kind == "train" and run.split == "val"
        assert run.metrics == {"not_run": slow.describe()}
        assert run.metrics["not_run"]["predicted_seconds"] == 4950.0
    assert tenant.run.org_id == org.pk and tenant.model is None
    assert not ModelVersion.objects.filter(org=org).exists()
    export = checkout.root / "experiments" / "training" / "results" / f"{project.run.pk}.json"
    assert json.loads(export.read_text())["run"]["metrics"] == project.run.metrics
    assert not import_run(_export(export)).created


def test_a_taken_name_is_refused_before_anything_trains(
    checkout: Checkout, org: Organization, monkeypatch: pytest.MonkeyPatch
) -> None:
    _train(checkout, write_config(checkout), register=True, org=org)
    runs = ExperimentRun.objects.count()

    def never(self: TfidfTrainer, data: TrainingData) -> None:
        raise AssertionError("a taken name is refused first")

    monkeypatch.setattr(TfidfTrainer, "train", never)
    with pytest.raises(ModelVersionTakenError):
        _train(checkout, write_config(checkout, "again"), register=True, org=org)
    assert ExperimentRun.objects.count() == runs


def test_a_dirty_tree_is_refused_unless_the_run_records_it(checkout: Checkout) -> None:
    config = write_config(checkout, commit=False)
    with pytest.raises(DirtyTreeError):
        _train(checkout, config)

    outcome = _train(checkout, config, allow_dirty=True)
    assert outcome.run.dirty is True


def test_only_a_train_selection_run_without_rows_is_recorded_as_not_run() -> None:
    data = register_frozen()
    probe = Probe(steps=20, seconds_per_step=90.0, planned_steps=55).describe()

    def new(**changes: object) -> NewRun:
        fields: dict[str, object] = {
            "name": "slow",
            "kind": "train",
            "purpose": "selection",
            "split": "val",
            "scorer": ScorerIdentity("acme-setfit", "v1"),
            "params": PolicyParams(),
            "rows": [],
            "data": data,
            "seed": 0,
            "duration_ms": 0,
            "git": None,
            "environment": {},
            "behaviour": {"family": "onnx_classifier"},
            "not_run": probe,
        }
        fields.update(changes)
        return NewRun(**fields)  # type: ignore[arg-type]

    assert record_run(new()).metrics == {"not_run": probe}
    with pytest.raises(RunRefusedError, match="selection run with no rows"):
        record_run(new(rows=rows_for(data.version, "val")))
    with pytest.raises(RunRefusedError):
        record_run(new(purpose="final", split="test"))
    with pytest.raises(RunRefusedError, match="at least one item"):
        record_run(new(kind="eval"))  # only a train run is ever not run

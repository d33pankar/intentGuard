"""A fusion run of a trained model (slice 4.9): it scores through the registry's
verified bundle, records the bundle's checksum on its selection and its final run, and
both re-import unchanged. A text-level config (eval, calibrate, threshold, train) refuses
a multichannel version before anything is registered or scored; only a fusion config
reads one."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from intentguard.datasets.models import DatasetVersion
from intentguard.experiments.export_format import load
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.services import import_run
from intentguard.modelregistry.models import ModelVersion
from intentguard.scoring import artifacts, registry
from support.research import Checkout
from support.training import roomy_disk, training_checkout, write_config  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("roomy_disk")]
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "multichannel" / "v0"
DATASET = """
[dataset]
name = "fixture-multichannel"
version = 0
path = "fixtures/multichannel/v0"
"""
FUSION = (
    'name = "h3-trained"\nkind = "fusion"\nseed = 3\n'
    + DATASET
    + '\n[[runs]]\nmodel = "wts-tfidf"\nversion = "v1"\nsplit = "val"\n'
    + '\n[[runs]]\nmodel = "wts-tfidf"\nversion = "v1"\nsplit = "test"\n'
)


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Checkout]:
    repo = training_checkout(tmp_path)
    shutil.copytree(FIXTURE, repo.root / "fixtures/multichannel/v0")
    repo.commit("the multichannel fixture")
    monkeypatch.setattr(artifacts, "_cache_dir", tmp_path / "models")
    registry.forget_bundle_scorers()
    with override_settings(REPO_ROOT=repo.root):
        yield repo
    registry.forget_bundle_scorers()


def _command(*args: str) -> str:
    out = StringIO()
    call_command(*args, stdout=out)
    return out.getvalue()


def test_a_trained_models_fusion_runs_record_its_bundle(checkout: Checkout) -> None:
    _command("train", str(write_config(checkout, "wts-tfidf", model="wts-tfidf")), "--register")
    model = ModelVersion.objects.get(name="wts-tfidf")
    config = checkout.write("experiments/h3/h3-trained.toml", FUSION)
    checkout.commit("fusion config")

    _command("run_experiment", str(config), "--final")

    runs = list(ExperimentRun.objects.filter(kind="fusion").order_by("created_at", "id"))
    assert [r.purpose for r in runs] == ["selection", "final"]
    for run in runs:
        assert run.registered_model_id == model.pk and run.model_version == "v1"
        assert run.artifacts["bundle_sha256"] == model.artifact_sha256
        assert run.fusion is not None and run.fusion["score_kind"] == "raw"
        export = load((checkout.root / run.artifacts["export"]).read_bytes(), source="t")
        assert export is not None
        imported = import_run(export)
        assert imported.run.pk == run.pk and not imported.created


TEXT_LEVEL = {
    "eval": 'name = "{name}"\n' + DATASET + '\n[[runs]]\nmodel = "baseline"\nsplit = "val"\n',
    "threshold": 'name = "{name}"\nkind = "threshold"\n'
    + DATASET
    + '\n[[runs]]\nmodel = "baseline"\nsplit = "val"\n'
    + 'source_run = "0196a7f0-0000-7000-8000-000000000001"\n',
    "calibrate": 'name = "{name}"\nkind = "calibrate"\n'
    + DATASET
    + '\n[[runs]]\nmodel = "baseline"\nsplit = "train"\nmethod = "platt"\n',
}


@pytest.mark.parametrize("kind", sorted(TEXT_LEVEL))
def test_a_text_level_config_refuses_a_multichannel_version(checkout: Checkout, kind: str) -> None:
    config = checkout.write(f"experiments/h3/{kind}.toml", TEXT_LEVEL[kind].format(name=kind))
    checkout.commit(f"{kind} on cases")

    with pytest.raises(CommandError, match="multichannel dataset version: only a fusion"):
        _command("run_experiment", str(config))

    assert not DatasetVersion.objects.exists() and not ExperimentRun.objects.exists()


def test_a_train_config_refuses_a_multichannel_version(checkout: Checkout) -> None:
    config = write_config(checkout, "cases", model="wts-tfidf", commit=False)
    config.write_text(
        config.read_text()
        .replace('path = "datasets/synthetic"', 'path = "fixtures/multichannel/v0"')
        .replace('name = "wts-synthetic"', 'name = "fixture-multichannel"')
        .replace("version = 1\n", "version = 0\n", 1)
    )
    checkout.commit("train on cases")

    with pytest.raises(CommandError, match="multichannel dataset version: only a fusion"):
        _command("train", str(config))

    assert not ModelVersion.objects.filter(name="wts-tfidf").exists()


def test_the_eval_command_refuses_a_multichannel_version() -> None:
    with (
        override_settings(DATASETS_DIR=str(FIXTURE)),
        pytest.raises(CommandError, match="multichannel dataset version: only a fusion"),
    ):
        _command("eval", "--split", "val", "--models", "baseline")

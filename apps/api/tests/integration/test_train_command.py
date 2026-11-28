"""`manage.py train` (ADR-0031): its options, what it prints and what it refuses. The
orchestration itself is `tests/unit/test_training_orchestration.py`'s; the encoder
rungs train in the opt-in `test_setfit_training.py`. Here they are refused before any
training package is imported: a base model that is not cached, a `finetune` below
200 items, a disk under 5 GiB."""

from __future__ import annotations

import importlib.util
import shutil
from collections.abc import Iterator
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from intentguard.datasets.models import Dataset
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.services import training
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs.models import Organization
from intentguard.scoring import artifacts, registry
from support.research import Checkout
from support.training import roomy_disk, training_checkout, write_config  # noqa: F401 - roomy_disk is a fixture

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("roomy_disk")]


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Checkout]:
    repo = training_checkout(tmp_path)
    monkeypatch.setattr(artifacts, "_cache_dir", tmp_path / "models")  # nothing cached
    registry.forget_bundle_scorers()
    with override_settings(REPO_ROOT=repo.root):
        yield repo
    registry.forget_bundle_scorers()


def _train(*args: str) -> str:
    out = StringIO()
    call_command("train", *args, stdout=out)
    return out.getvalue()


def test_it_trains_a_project_run_and_prints_its_figures(checkout: Checkout) -> None:
    output = _train(str(write_config(checkout)), "--probe")

    run = ExperimentRun.objects.get()
    assert run.kind == "train" and run.org_id is None
    assert f"train run {run.pk}" in output and "probe:" in output and "export" in output
    assert "left out by a guard" in output


def test_register_alone_makes_the_projects_candidate(checkout: Checkout) -> None:
    output = _train(str(write_config(checkout, model="wts-tfidf")), "--register")

    model = ModelVersion.objects.get(name="wts-tfidf")
    assert model.org_id is None and model.status == "candidate"
    assert "registered wts-tfidf v1 for the project as a candidate" in output
    assert "export" in output


def test_register_makes_the_organizations_candidate(checkout: Checkout, org: Organization) -> None:
    output = _train(str(write_config(checkout)), "--register", "--org", org.slug)

    model = ModelVersion.objects.get(org=org)
    assert f"registered acme-tfidf v1 for {org.pk} as a candidate" in output
    assert model.artifact_sha256 in output and "var/artifacts" in output


@pytest.mark.parametrize(
    ("args", "match"),
    [
        (("--org", "acme"), "--org names the organization --register"),
        (("--register", "--org", "nobody"), "No organization with slug 'nobody'"),
    ],
)
def test_the_options_are_checked(
    checkout: Checkout, org: Organization, args: tuple[str, ...], match: str
) -> None:
    with pytest.raises(CommandError, match=match):
        _train(str(write_config(checkout)), *args)
    assert not ExperimentRun.objects.exists()


# The encoder rungs' packages (the `train` group). CI never installs the group, this
# laptop may: each test below says which of them it means to be present.
TRAIN_GROUP = ("torch", "transformers", "onnx")


def _train_group(monkeypatch: pytest.MonkeyPatch, *, missing: tuple[str, ...] = ()) -> None:
    """The group as installed, but for the modules in `missing`, whatever this machine
    has: the refusals under test come before any of its modules is imported."""
    real = importlib.util.find_spec

    def find_spec(name: str, *args: object) -> object:
        if name in missing:
            return None
        if name in TRAIN_GROUP:
            return real("json")  # any spec: present
        return real(name, *args)  # type: ignore[arg-type]

    monkeypatch.setattr(importlib.util, "find_spec", find_spec)


def test_a_config_of_another_kind_is_refused(checkout: Checkout) -> None:
    other = checkout.write("experiments/bench/eval.toml", 'name = "x"\nkind = "eval"\n')
    checkout.commit()
    with pytest.raises(CommandError, match="does not validate as a train config"):
        _train(str(other))


def test_an_encoder_rung_needs_its_base_model_cached_or_download(checkout: Checkout) -> None:
    # Refused before the train group is looked for: CI, which has none, runs it too.
    config = write_config(
        checkout, "setfit", rung="setfit", settings='base_model = "all-minilm-l6-v2"'
    )
    with pytest.raises(CommandError, match="is not in the model cache; run with --download"):
        _train(str(config))
    assert not ExperimentRun.objects.exists()


def test_an_unknown_base_model_is_refused(checkout: Checkout) -> None:
    config = write_config(checkout, "setfit", rung="setfit", settings='base_model = "gpt-9"')
    with pytest.raises(CommandError, match="No pinned base model 'gpt-9'"):
        _train(str(config))


def test_finetune_below_200_items_is_refused_with_a_clear_message(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Refused before anything imports torch: with the train group reported present (CI
    # has none) and `--download` allowed, the size check is the one that refuses, and
    # nothing is downloaded.
    real = importlib.util.find_spec
    group = {"torch", "transformers", "onnx"}
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name, *a: SimpleNamespace(name=name) if name in group else real(name, *a),
    )
    config = write_config(
        checkout, "finetune", rung="finetune", settings='base_model = "all-minilm-l6-v2"'
    )
    with pytest.raises(CommandError, match="needs 200 or more training items; this dataset has"):
        _train(str(config), "--download")
    assert not any(artifacts.cache_dir().glob("models--*"))
    assert not ExperimentRun.objects.exists()


def test_it_stops_below_5_gib_free(checkout: Checkout, monkeypatch: pytest.MonkeyPatch) -> None:
    gib = training.GIB
    monkeypatch.setattr(
        shutil, "disk_usage", lambda _path: SimpleNamespace(total=100 * gib, used=0, free=gib)
    )
    with pytest.raises(CommandError, match=r"1\.0 GiB free on the disk; training stops below 5"):
        _train(str(write_config(checkout)), "--download")


def test_an_encoder_rung_needs_the_train_group_before_the_dataset_is_read(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch
) -> None:
    _train_group(monkeypatch, missing=("torch",))
    config = write_config(
        checkout, "setfit", rung="setfit", settings='base_model = "all-minilm-l6-v2"'
    )
    with pytest.raises(CommandError, match=r"needs the train dependency group \(torch missing\)"):
        _train(str(config), "--download")  # downloads allowed: still nothing is fetched
    assert not Dataset.objects.exists()  # refused before the dataset was registered or read
    assert not any(artifacts.cache_dir().glob("models--*"))


def test_it_measures_the_model_caches_volume_too(
    checkout: Checkout, monkeypatch: pytest.MonkeyPatch
) -> None:
    gib, cache = training.GIB, artifacts.cache_dir()
    monkeypatch.setattr(
        shutil,
        "disk_usage",
        lambda path: SimpleNamespace(
            total=100 * gib, used=0, free=gib if Path(path) == cache else 50 * gib
        ),
    )
    with pytest.raises(CommandError, match=r"1\.0 GiB free on the disk"):
        _train(str(write_config(checkout)), "--download")

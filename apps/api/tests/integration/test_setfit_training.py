"""Training the encoder rungs for real (ADR-0031). Opt-in: `IG_TEST_TRAINING=1`, with
the `train` group installed (`uv run --group train pytest ...`) and the pinned
`all-MiniLM-L6-v2` in the model cache (`manage.py train ... --download` fetches it,
about 90 MB).

SetFit trains on the frozen benchmark's train split in a short configuration, exports
to ONNX with parity (labels equal, probabilities within 1e-4, on train and val),
registers its candidate in a throwaway organization, and the worker's scorer of that
version scores val as the run recorded. A seed repeats. The int8 path and the
`finetune` rung (on 200 items made for the test: no dataset of slice 4.3 has 200) run
through their export checks too.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest
from django.test import override_settings

from intentguard.domain.decisions import PolicyParams
from intentguard.experiments.services.training import TrainOutcome, train_config
from intentguard.experiments.train_config import load_train_config
from intentguard.modelregistry.services import scorer_for
from intentguard.orgs.models import Organization
from intentguard.scoring import artifacts, onnx_classifier, registry
from intentguard.scoring.benchmark import evaluate
from intentguard.scoring.dataset_files import read_folder
from intentguard.scoring.training import FinetuneSettings, SetFitSettings, training_data
from intentguard.scoring.training.data import Example, TrainingData
from intentguard.scoring.training.encoder_model import TrainedEncoder
from intentguard.scoring.training.finetune import MIN_ITEMS, FinetuneTrainer
from intentguard.scoring.training.setfit import SetFitTrainer
from support.research import FROZEN, Checkout
from support.training import roomy_disk, training_checkout, write_config  # noqa: F401 - roomy_disk is a fixture

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.usefixtures("roomy_disk"),
    pytest.mark.skipif(
        not os.environ.get("IG_TEST_TRAINING"),
        reason="opt-in: IG_TEST_TRAINING=1 with the train group and the base model cached",
    ),
]

BASE = "all-minilm-l6-v2"
SHORT = f'base_model = "{BASE}"\nnum_iterations = 2\nseed = 0'
TOLERANCE = 1e-4


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Checkout]:
    """A throwaway checkout, and a model cache of the test's own that links the cached
    base model: the bundles a test registers never reach the developer's cache."""
    repo = training_checkout(tmp_path)
    cache = tmp_path / "models"
    cache.mkdir()
    for entry in artifacts.cache_dir().glob("models--sentence-transformers--*"):
        (cache / entry.name).symlink_to(entry, target_is_directory=True)
    monkeypatch.setattr(artifacts, "_cache_dir", cache)
    registry.forget_bundle_scorers()
    with override_settings(REPO_ROOT=repo.root):
        yield repo
    registry.forget_bundle_scorers()


def _train(checkout: Checkout, config: Path, **options: object) -> TrainOutcome:
    loaded = load_train_config(config, repo_root=checkout.root)
    return train_config(loaded, repo_root=checkout.root, **options)  # type: ignore[arg-type]


def _frozen() -> TrainingData:
    files = read_folder(FROZEN)
    return training_data(
        files.records("train", purpose="selection"), files.records("val", purpose="selection")
    )


def _report(label: str, figures: object) -> None:
    sys.stdout.write(f"\n{label}: {figures}\n")  # seen with `pytest -s`


def _parity_holds(checks: dict[str, object]) -> None:
    parity = checks["parity"]
    assert isinstance(parity, dict) and parity["passed"] is True
    for split in ("train", "val"):
        agreement = parity[split]
        assert agreement["labels_equal"] and agreement["band_labels_equal"]
        assert agreement["max_abs_diff"] <= TOLERANCE


def test_setfit_trains_exports_with_parity_and_registers(
    checkout: Checkout, org: Organization
) -> None:
    outcome = _train(
        checkout,
        write_config(checkout, "setfit", rung="setfit", settings=SHORT),
        register=True,
        org=org,
        probe=True,
    )

    run, model = outcome.run, outcome.model
    assert model is not None and model.family == onnx_classifier.FAMILY
    assert (
        model.base_model
        == "sentence-transformers/all-MiniLM-L6-v2@1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
    )
    checks = run.artifacts["checks"]
    _parity_holds(checks)
    assert checks["onnx"]["precision"] == "fp32" and checks["quantization"] == {"tried": False}
    probe = run.artifacts["probe"]
    assert probe["seconds_per_step"] > 0 and probe["predicted_seconds"] <= 1800
    assert run.artifacts["bundle_sha256"] == model.artifact_sha256
    # The worker's scorer of the registered version, fetched from the store into the
    # cache and loaded again, scores val as the run recorded.
    registry.forget_bundle_scorers()
    rows = evaluate(
        read_folder(FROZEN).records("val", purpose="selection"), scorer_for(model), PolicyParams()
    )
    assert [asdict(row) for row in rows] == run.rows
    _report("setfit", {"probe": probe, "checks": checks, "training": run.artifacts["training"]})
    _report("setfit val", {k: run.metrics[k] for k in ("n", "accuracy", "macro_f1")})


def test_a_setfit_seed_repeats(checkout: Checkout) -> None:
    first = _train(checkout, write_config(checkout, "one", rung="setfit", settings=SHORT))
    second = _train(checkout, write_config(checkout, "two", rung="setfit", settings=SHORT))

    assert first.run.rows == second.run.rows
    # Weight for weight: the head's numbers and the tuned encoder's state.
    details = ("head_sha256", "encoder_sha256", "loss_first", "loss_last", "pairs", "steps")
    one, two = (
        first.run.artifacts["training"]["details"],
        second.run.artifacts["training"]["details"],
    )
    assert {k: one[k] for k in details} == {k: two[k] for k in details}
    assert len(one["encoder_sha256"]) == 64


def test_a_probed_configuration_trains_as_an_unprobed_one() -> None:
    data = _frozen()
    settings = SetFitSettings(rung="setfit", base_model=BASE, num_iterations=2, seed=5)
    probed = SetFitTrainer(settings)
    probe = probed.probe(data, steps=3)
    after_probe = probed.train(data)
    unprobed = SetFitTrainer(settings).train(data)

    assert probe.steps == 3
    assert after_probe.head == unprobed.head
    digests = ("head_sha256", "encoder_sha256")
    assert {k: after_probe.details()[k] for k in digests} == {
        k: unprobed.details()[k] for k in digests
    }


def test_int8_is_kept_only_when_the_val_labels_hold(tmp_path: Path) -> None:
    data = _frozen()
    trained = SetFitTrainer(SetFitSettings(rung="setfit", base_model=BASE, num_iterations=2)).train(
        data
    )
    assert isinstance(trained, TrainedEncoder)
    trained.quantize = True
    exported = trained.export(tmp_path, data, PolicyParams())

    checks: dict[str, Any] = dict(exported.checks)
    quantization, onnx = checks["quantization"], checks["onnx"]
    agreement = quantization["val"]
    assert quantization["tried"] is True
    assert quantization["kept"] == (agreement["labels_equal"] and agreement["band_labels_equal"])
    assert onnx["precision"] == ("int8" if quantization["kept"] else "fp32")
    if quantization["kept"]:
        assert len(exported.members[onnx_classifier.MODEL]) < onnx["fp32_bytes"] / 3
    _report("int8", quantization)


def test_finetune_trains_end_to_end_on_200_items(tmp_path: Path) -> None:
    frozen = _frozen()
    examples = tuple(
        Example(f"{example.key}-{copy}", example.label, f"{example.text} ({copy})")
        for copy in range(-(-MIN_ITEMS // len(frozen.train)))
        for example in frozen.train
    )
    data = TrainingData(train=examples, val=frozen.val, left_out=())
    trainer = FinetuneTrainer(
        FinetuneSettings(rung="finetune", base_model=BASE, epochs=1, batch_size=32)
    )

    probe = trainer.probe(data, steps=2)
    trained = trainer.train(data)
    exported = trained.export(tmp_path, data, PolicyParams())

    assert probe.steps == 2 and probe.planned_steps == -(-len(examples) // 32)
    _parity_holds(dict(exported.checks))
    head = onnx_classifier.parse_head(exported.members[onnx_classifier.HEAD])
    assert head.labels == ("DISENGAGED", "INTERESTED", "UNCERTAIN") and head.dim == 384
    _report("finetune", {"probe": probe.describe(), "details": dict(trained.details())})

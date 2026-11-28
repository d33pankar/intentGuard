"""The demo's candidate model and its val run (ADR-0030), as the package ships them
(`intentguard/cli/demo/tfidf-candidate`), checked against the frozen benchmark.

A run export is only as trustworthy as its review: invented rows that agree with their
own figures cannot be told apart without scoring again. So this scores the val split
again with the shipped bundle, through the worker's pipeline, and compares every row,
figure, hash and key. Training again with the script reproduces the model's numbers."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import re
from dataclasses import asdict
from pathlib import Path
from types import ModuleType

import pytest

from intentguard.cli.demo import candidate
from intentguard.domain.decisions import PolicyParams
from intentguard.scoring import bundles, keys, registry, tfidf
from intentguard.scoring.benchmark import evaluate, metrics
from intentguard.scoring.dataset_files import read_folder

REPO = Path(__file__).resolve().parents[4]
FROZEN = REPO / "datasets" / "synthetic"
SCRIPT = REPO / "experiments" / "demo-candidate" / "train.py"


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("demo_candidate_train", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_shipped_bundle_is_a_tfidf_bundle_of_a_few_kilobytes() -> None:
    data = candidate.bundle_bytes()
    bundle = bundles.open_bundle(io.BytesIO(data))
    assert bundle.manifest.family == "tfidf"
    assert bundle.manifest.config["split"] == "train" and bundle.manifest.config["items"] == 22
    assert len(candidate.members()["tfidf.json"]) < 16 * 1024
    tfidf.parse(bundle.read("tfidf.json"))
    assert candidate.bundle_bytes() == data  # byte for byte the same each time


def test_the_val_run_scores_again_to_its_rows_figures_and_keys() -> None:
    export = candidate.val_run()
    run = export.run
    files = read_folder(FROZEN)
    data = candidate.bundle_bytes()
    sha = hashlib.sha256(data).hexdigest()
    checked = bundles.open_bundle(io.BytesIO(data))
    scorer = tfidf.TfidfScorer(
        name=candidate.NAME, version=candidate.VERSION, read=lambda: checked.read(tfidf.MEMBER)
    )

    rows = evaluate(files.records("val", purpose="selection"), scorer, PolicyParams())

    assert [row.model_dump() for row in run.rows] == [asdict(row) for row in rows]
    figures = metrics(rows, seed=run.seed or 0)
    figures.pop("rows")
    assert run.metrics == figures
    assert (run.registered_model.name, run.registered_model.version) == (  # type: ignore[union-attr]
        candidate.NAME,
        candidate.VERSION,
    )
    assert (run.kind, run.purpose, run.split, run.model_name) == (
        "eval",
        "selection",
        "val",
        candidate.NAME,
    )
    assert run.data_sha256 == files.content_sha256 == export.data_version.content_sha256  # type: ignore[union-attr]
    assert run.split_sha256 == files.split_sha256("val")
    assert run.artifacts == {"bundle_sha256": sha}
    method = keys.method_identity(
        kind="eval",
        name=candidate.NAME,
        version=candidate.VERSION,
        prompt_style=None,
        behaviour=registry.bundle_behaviour("tfidf", sha),
        params=PolicyParams(),
    )
    assert (run.config_key, run.method_key) == keys.keys_of(
        method, dataset="wts-synthetic", version=1, content_sha256=files.content_sha256
    )


def test_the_script_names_the_candidate_the_package_ships() -> None:
    script = _script()
    assert (script.NAME, script.VERSION) == (candidate.NAME, candidate.VERSION)


def test_training_again_reproduces_the_shipped_model() -> None:
    """scikit-learn trains here, as the script does, and the model is the shipped one on
    any machine: the same vocabulary and labels; the numbers, which the script rounds to
    six digits, within 1e-5 (macOS arm64 and Linux aarch64 trainings differ by under
    1e-6, a rounding boundary); and, whatever the last digits, the same label for every
    val call as the shipped run's. The manifest is the script's, but for the version of
    scikit-learn it names, which is whichever trained it."""
    script = _script()
    files = read_folder(FROZEN)
    trained = script.train(files)
    shipped = json.loads(candidate.members()["tfidf.json"])

    assert trained["terms"] == shipped["terms"] and trained["labels"] == shipped["labels"]
    for field in ("idf", "intercept"):
        assert trained[field] == pytest.approx(shipped[field], abs=1e-5), field
    for got, want in zip(trained["coef"], shipped["coef"], strict=True):
        assert got == pytest.approx(want, abs=1e-5)
    retrained = tfidf.TfidfScorer(
        name=candidate.NAME, version=candidate.VERSION, read=lambda: json.dumps(trained).encode()
    )
    rows = evaluate(files.records("val", purpose="selection"), retrained, PolicyParams())
    assert [row.predicted for row in rows] == [
        row.predicted for row in candidate.val_run().run.rows
    ]

    def without_version(manifest: bundles.Manifest) -> dict[str, object]:
        config = dict(manifest.config)
        version = config.pop("scikit_learn")
        assert isinstance(version, str) and re.fullmatch(r"\d+\.\d+(\.\d+)?", version)
        return {**asdict(manifest), "config": config}

    shipped_manifest = bundles.parse_manifest(candidate.members()["manifest.json"])
    assert without_version(shipped_manifest) == without_version(script.manifest(files))


def test_the_candidates_metrics_carry_its_run() -> None:
    export = candidate.val_run()
    found = candidate.metrics_of(export)
    assert found["run_id"] == str(export.run.id) and found["split"] == "val"
    assert found["accuracy"] == export.run.metrics["accuracy"]
    assert "rows" not in found and "errors" not in found

"""Train the demo's candidate model and score it on val (ADR-0030).

    uv run --project apps/api python experiments/demo-candidate/train.py

Writes into `apps/api/src/intentguard/cli/demo/tfidf-candidate/`:

- `manifest.json` and `tfidf.json`, the members of a `tfidf` bundle: TF-IDF features and
  a logistic regression over the three labels, fitted with scikit-learn on the 22 train
  calls of the frozen benchmark (`datasets/synthetic`) and stored as numbers;
- `val-run.json`, the export of the run that evaluated it: the 17 val calls scored
  through the worker's pipeline (guards first, then the model, then the default
  policy band) with the plain-Python scorer the worker uses, its rows, figures and
  keys, and the benchmark's registry record from a committed benchmark export.

Texts come through `FileDataset.records` only, train and val, never the test split.
scikit-learn trains here and nowhere else: the worker scores the JSON in plain Python
and never imports it. Like every script here, this one imports `intentguard.domain`
and `intentguard.scoring` only, and runs without Django or a database. Running it again
keeps the run's id and time, so an unchanged model writes the same files.
`tests/unit/test_demo_candidate.py` scores the shipped files again and checks them.
"""

from __future__ import annotations

import io
import json
import platform
import sys
import uuid
from dataclasses import asdict
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression

from intentguard.domain.decisions import PolicyParams
from intentguard.scoring import bundles, keys, pipeline, registry, tfidf
from intentguard.scoring.benchmark import evaluate, metrics
from intentguard.scoring.dataset_files import FileDataset, read_folder

REPO = Path(__file__).resolve().parents[2]
FROZEN = REPO / "datasets" / "synthetic"
BENCHMARK_EXPORTS = REPO / "experiments" / "benchmark" / "results"
OUT = REPO / "apps" / "api" / "src" / "intentguard" / "cli" / "demo" / "tfidf-candidate"
SCRIPT = "experiments/demo-candidate/train.py"
# The candidate's name and version; `intentguard.cli.demo.candidate` holds the same.
NAME = "demo-tfidf"
VERSION = "wts-train-1"
DATASET = "wts-synthetic"
RUN_NAME = "demo-candidate"
EXPORT_FORMAT = "intentguard.experiment-run/1"
SEED = 0
DIGITS = 6  # numbers rounded so that another machine's last bits write the same file
VECTORIZER: dict[str, object] = {
    "lowercase": True,
    "ngram_range": (1, 1),
    "sublinear_tf": True,
    "norm": "l2",
    "min_df": 1,
}
CLASSIFIER: dict[str, object] = {"C": 4.0, "max_iter": 1000, "random_state": 42}


def _scoped(files: FileDataset, split: str) -> tuple[list[str], list[str]]:
    """What the model reads of each call of `split` (the customer's turns, as the
    pipeline scopes them), and the call's label."""
    records = files.records(split, purpose="selection")
    texts = [tfidf.prepare(pipeline.prepare(record.text).scoped) for record in records]
    return texts, [record.expected for record in records]


def train(files: FileDataset) -> dict[str, object]:
    """`tfidf.json`'s content, fitted on the train split."""
    texts, labels = _scoped(files, "train")
    vectorizer = TfidfVectorizer(token_pattern=tfidf.WORD_PATTERN, **VECTORIZER)  # type: ignore[arg-type]
    matrix = vectorizer.fit_transform(texts)
    classifier = LogisticRegression(**CLASSIFIER).fit(matrix, labels)  # type: ignore[arg-type]
    return tfidf.document_of(
        labels=[str(label) for label in classifier.classes_],
        terms=[str(term) for term in vectorizer.get_feature_names_out()],
        idf=[round(float(v), DIGITS) for v in vectorizer.idf_],
        coef=[[round(float(v), DIGITS) for v in row] for row in classifier.coef_],
        intercept=[round(float(v), DIGITS) for v in classifier.intercept_],
        lowercase=True,
        ngram_range=(1, 1),
        sublinear_tf=True,
        norm="l2",
    )


def manifest(files: FileDataset) -> bundles.Manifest:
    return bundles.Manifest(
        family=tfidf.FAMILY,
        config={
            "trainer": SCRIPT,
            "dataset": DATASET,
            "dataset_version": files.version,
            "content_sha256": files.content_sha256,
            "split": "train",
            "items": files.split_size("train"),
            "vectorizer": {**VECTORIZER, "ngram_range": [1, 1]},
            "classifier": {**CLASSIFIER, "kind": "LogisticRegression (multinomial)"},
            "scikit_learn": metadata.version("scikit-learn"),
        },
    )


def _benchmark_record() -> dict[str, object]:
    """The frozen benchmark's registry record, as the committed benchmark exports carry
    it: the version a project database holds, by id or by name and number."""
    for path in sorted(BENCHMARK_EXPORTS.glob("*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        record = document.get("data_version") or {}
        if record.get("dataset", {}).get("name") == DATASET and record.get("version") == 1:
            return dict(record)
    msg = f"no committed export under {BENCHMARK_EXPORTS} carries {DATASET} version 1"
    raise SystemExit(msg)


def _identity() -> tuple[str, str]:
    """The run's id and time: the shipped run's when there is one, so that training
    again writes the same files."""
    path = OUT / "val-run.json"
    if path.exists():
        run = json.loads(path.read_text(encoding="utf-8"))["run"]
        return run["id"], run["created_at"]
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    return str(uuid.uuid7()), now


def val_run(files: FileDataset, bundle: bytes) -> dict[str, object]:
    """The export of the val run that evaluated the candidate, scored as the worker
    scores: through the pipeline, with the scorer built from the bundle's bytes."""
    checked = bundles.open_bundle(io.BytesIO(bundle))
    scorer = tfidf.TfidfScorer(name=NAME, version=VERSION, read=lambda: checked.read(tfidf.MEMBER))
    params = PolicyParams()
    rows = evaluate(files.records("val", purpose="selection"), scorer, params)
    figures = metrics(rows, seed=SEED)
    figures.pop("rows")
    method = keys.method_identity(
        kind="eval",
        name=NAME,
        version=VERSION,
        prompt_style=None,
        behaviour=registry.bundle_behaviour(tfidf.FAMILY, checked.sha256),
        params=params,
    )
    config_key, method_key = keys.keys_of(
        method, dataset=DATASET, version=files.version, content_sha256=files.content_sha256
    )
    run_id, created_at = _identity()
    run = {
        "id": run_id,
        "created_at": created_at,
        "name": RUN_NAME,
        "kind": "eval",
        "purpose": "selection",
        "split": "val",
        "model_name": NAME,
        "model_version": VERSION,
        "prompt_style": "",
        "registered_model": {"name": NAME, "version": VERSION},
        "dataset": DATASET,
        "dataset_version": str(files.version),
        "data_sha256": files.content_sha256,
        "params": asdict(params),
        "metrics": figures,
        "rows": [asdict(row) for row in rows],
        "config_path": "",
        "config_sha256": "",
        "config": {},
        "config_key": config_key,
        "method_key": method_key,
        "split_sha256": files.split_sha256("val"),
        "commit": "",
        "dirty": None,
        "selected_by_id": None,
        "seed": SEED,
        "environment": {
            "script": SCRIPT,
            "python": platform.python_version(),
            "packages": {"scikit-learn": metadata.version("scikit-learn")},
        },
        "duration_ms": None,
        "artifacts": {"bundle_sha256": checked.sha256},
        "reproduced": None,
    }
    return {"format": EXPORT_FORMAT, "run": run, "data_version": _benchmark_record()}


def _json(document: object) -> bytes:
    """As run exports are written: sorted keys, two-space indents (`export_format.dump`)."""
    return (json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode()


def _compact(document: object) -> bytes:
    """A model's numbers, one line: a few kilobytes."""
    return (json.dumps(document, sort_keys=True, separators=(",", ":")) + "\n").encode()


def main() -> int:
    files = read_folder(FROZEN)
    members = {
        bundles.MANIFEST: bundles.manifest_bytes(manifest(files)),
        tfidf.MEMBER: _compact(train(files)),
    }
    bundle = bundles.bundle_bytes(members)
    export = val_run(files, bundle)
    OUT.mkdir(parents=True, exist_ok=True)
    for name, data in members.items():
        (OUT / name).write_bytes(data)
    (OUT / "val-run.json").write_bytes(_json(export))
    run = export["run"]
    assert isinstance(run, dict)  # noqa: S101 - built above
    figures = run["metrics"]
    sys.stdout.write(
        f"{NAME} {VERSION}: bundle {bundles.digest(io.BytesIO(bundle))[0][:12]}, "
        f"val accuracy {figures['accuracy']} macro F1 {figures['macro_f1']} "
        f"(n={figures['n']}); wrote {OUT.relative_to(REPO)}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

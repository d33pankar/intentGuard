"""The demo's candidate model (ADR-0030): a small `tfidf` model version trained on the
frozen benchmark's train split, and the val run that evaluated it.

`experiments/demo-candidate/train.py` wrote both into `tfidf-candidate/` beside this
module: the bundle's two members (`manifest.json`, `tfidf.json`, a few kilobytes of
numbers and words) and the run's export (`val-run.json`). `seed_demo --candidate`
builds the bundle from the members, byte for byte the same wherever it runs
(`scoring.bundles.write_bundle`), registers it as the organization's candidate, and
imports the run as the organization's, so the journeys can promote the candidate with
its evidence. Like the demo calls, it is for the demo: never presented as a model to
rely on.
"""

from __future__ import annotations

from pathlib import Path

from intentguard.domain.research import headline_metrics
from intentguard.experiments.export_format import RunExport, load
from intentguard.scoring import bundles

FOLDER = Path(__file__).with_name("tfidf-candidate")
NAME = "demo-tfidf"
VERSION = "wts-train-1"
LABEL = "Demo TF-IDF (benchmark train split)"
DESCRIPTION = (
    "TF-IDF + logistic regression over the three labels, trained on the 22 train calls "
    "of the frozen synthetic benchmark (experiments/demo-candidate/train.py). A demo "
    "candidate: small, and never presented as production-grade."
)
MEMBERS = (bundles.MANIFEST, "tfidf.json")
RUN_FILE = "val-run.json"


def members() -> dict[str, bytes]:
    return {name: (FOLDER / name).read_bytes() for name in MEMBERS}


def bundle_bytes() -> bytes:
    return bundles.bundle_bytes(members())


def val_run() -> RunExport:
    export = load((FOLDER / RUN_FILE).read_bytes(), source=RUN_FILE)
    if export is None:  # pragma: no cover - the shipped file is a run export (a unit test)
        msg = f"{RUN_FILE} is not a run export"
        raise ValueError(msg)
    return export


def metrics_of(export: RunExport) -> dict[str, object]:
    """The candidate's headline val metrics, with the run they come from."""
    run = export.run
    return {
        "run_id": str(run.id),
        "dataset": run.dataset,
        "dataset_version": run.dataset_version,
        "split": run.split,
        **headline_metrics(run.metrics),
    }

"""Helpers for the research tests (ADR-0028).

`make_checkout` builds a throwaway git repository holding a copy of the frozen
benchmark, which the commands read as the repository root, so a run's commit and
dirty flag are real and its exports land in the temporary folder. The other
helpers register the benchmark and record a small run through the services.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from django.db import connection

from intentguard.datasets import selectors as dataset_selectors
from intentguard.datasets.models import Dataset, DatasetItem, DatasetVersion
from intentguard.datasets.services import register_files
from intentguard.domain.decisions import PolicyParams
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.services import DataUsed, NewRun, ScorerIdentity, record_run
from intentguard.orgs.models import Organization
from intentguard.scoring.benchmark import Row
from intentguard.scoring.dataset_files import (
    FROZEN_NAME,
    FileItem,
    canonical_manifest,
    content_sha256,
    manifest_sha256,
    read_folder,
)

REPO = Path(__file__).resolve().parents[4]
FROZEN = REPO / "datasets" / "synthetic"
FROZEN_SOURCE = "datasets/synthetic"
BASELINE = ScorerIdentity("baseline", "baseline-tfidf-lr-v1")
GIT_OPTIONS = (
    "-c",
    "user.name=IntentGuard tests",
    "-c",
    "user.email=tests@example.invalid",
    "-c",
    "commit.gpgsign=false",
    "-c",
    "core.hooksPath=/dev/null",
)
HEADER = """\
name = "{name}"
seed = 3

[dataset]
name = "wts-synthetic"
version = 1
path = "datasets/synthetic"
"""


def git(root: Path, *args: str) -> str:
    executable = shutil.which("git")
    assert executable is not None, "the research tests need git"
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    done = subprocess.run(  # noqa: S603 - git with fixed arguments, in a temporary folder
        [executable, *GIT_OPTIONS, *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
        env=environment,
    )
    return done.stdout


@dataclass(frozen=True, slots=True)
class Checkout:
    root: Path

    def write(self, relative: str, text: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def config(self, name: str, *entries: str, folder: str = "bench") -> Path:
        return self.write(
            f"experiments/{folder}/{name}.toml", HEADER.format(name=name) + "".join(entries)
        )

    def commit(self, message: str = "change") -> str:
        git(self.root, "add", "--all")
        git(self.root, "commit", "--quiet", "--allow-empty", "--message", message)
        return git(self.root, "rev-parse", "HEAD").strip()


def make_checkout(tmp_path: Path) -> Checkout:
    """A committed git repository holding a copy of the frozen benchmark."""
    checkout = Checkout(tmp_path / "repo")
    shutil.copytree(FROZEN, checkout.root / FROZEN_SOURCE)
    git(checkout.root, "init", "--quiet")
    checkout.commit("the frozen benchmark")
    return checkout


def entry(
    model: str = "baseline",
    split: str = "val",
    *,
    style: str | None = None,
    expect: dict[str, float | int] | None = None,
) -> str:
    """One `[[runs]]` entry of a config."""
    lines = ["", "[[runs]]", f'model = "{model}"', f'split = "{split}"']
    if style:
        lines.append(f'prompt_style = "{style}"')
    if expect:
        lines.append("expect = { " + ", ".join(f"{k} = {v}" for k, v in expect.items()) + " }")
    return "\n".join(lines) + "\n"


def register_frozen() -> DataUsed:
    """The frozen benchmark registered as the project's `wts-synthetic` version 1."""
    files = read_folder(FROZEN)
    version = register_files(files=files, name=FROZEN_NAME, source_path=FROZEN_SOURCE).version
    return DataUsed(version, files.content_sha256)


def rows_for(version: DatasetVersion, split: str) -> list[Row]:
    """A row for every item of `split`, each predicted right: rows the registry accepts
    for that split of `version`."""
    return [
        Row(item.key, item.scenario, item.label, item.label, 0.5, None, item.style)
        for item in dataset_selectors.split_items(version, split)
    ]


def tenant_dataset(org: Organization, *, name: str = "acme-calls") -> DataUsed:
    """A dataset of `org`'s own, with one val item and one test item, as the annotation
    of slice 4.1 will cut them."""
    dataset = Dataset.objects.create(org=org, name=name, task="intent")
    items = [
        FileItem(key="acme-1", split="val", label="UNCERTAIN", text_sha256="1" * 64),
        FileItem(key="acme-2", split="test", label="INTERESTED", text_sha256="2" * 64),
    ]
    manifest = canonical_manifest(rule="", seed=None, items=items)
    content = content_sha256((i.key, i.text_sha256, i.label, i.split) for i in items)
    version = DatasetVersion.objects.create(
        dataset=dataset,
        version=0,
        source="annotation",
        manifest=manifest,
        manifest_sha256=manifest_sha256(manifest),
        content_sha256=content,
        item_count=len(items),
    )
    for item in items:
        DatasetItem.objects.create(
            version=version,
            key=item.key,
            split=item.split,
            label=item.label,
            text_sha256=item.text_sha256,
        )
    return DataUsed(version, content)


def small_run(
    data: DataUsed,
    *,
    owner: Organization | None = None,
    name: str = "small",
    split: str = "val",
) -> ExperimentRun:
    """A selection run over every item of a split of `data`, through the service."""
    rows = rows_for(data.version, split)
    return record_run(
        NewRun(
            name=name,
            purpose="selection",
            split=split,
            scorer=BASELINE,
            params=PolicyParams(),
            rows=rows,
            data=data,
            seed=0,
            duration_ms=5,
            git=None,
            environment={"python": "3.14"},
        ),
        owner=owner,
    )


def forget_research_rows() -> None:
    """What a fresh database holds of the research tables: nothing. Row triggers do not
    fire on TRUNCATE, as the test runner's own flush relies on; the deferred foreign-key
    checks of the test's transaction run first, since TRUNCATE refuses pending ones."""
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cursor.execute(
            "TRUNCATE experiments_experimentrun, datasets_datasetitem, "
            "datasets_datasetversion, datasets_dataset"
        )
        cursor.execute("SET CONSTRAINTS ALL DEFERRED")

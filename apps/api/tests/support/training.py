"""Helpers for the training tests (ADR-0031): a throwaway checkout holding the frozen
benchmark, whose `var/` git ignores as the repository's does, and train configs
written into it."""

from __future__ import annotations

import io
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from intentguard.scoring import bundles
from support.research import Checkout, make_checkout

CONFIG = """\
name = "{name}"
kind = "train"
seed = 3

[dataset]
name = "wts-synthetic"
version = 1
path = "datasets/synthetic"

[model]
name = "{model}"
version = "{version}"

[train]
rung = "{rung}"
{settings}
"""


def training_checkout(tmp_path: Path) -> Checkout:
    """`make_checkout`, with `var/` (where kept bundles go) ignored, as in the repository."""
    checkout = make_checkout(tmp_path)
    checkout.write(".gitignore", "var/\n")
    checkout.commit("ignore var/")
    return checkout


def write_config(
    checkout: Checkout,
    name: str = "tfidf",
    *,
    model: str = "acme-tfidf",
    version: str = "v1",
    rung: str = "tfidf",
    settings: str = "",
    commit: bool = True,
) -> Path:
    path = checkout.write(
        f"experiments/training/{name}.toml",
        CONFIG.format(name=name, model=model, version=version, rung=rung, settings=settings),
    )
    if commit:
        checkout.commit(f"config {name}")
    return path


def member(path: Path, name: str) -> bytes:
    """One member of the bundle at `path`, read after every rule."""
    data = path.read_bytes()
    return bundles.open_bundle(io.BytesIO(data)).read(name)


GIB = 1024**3


@pytest.fixture
def roomy_disk(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every volume reports 100 GiB free, so the training tests never depend on this
    machine's disk: the guard's own tests fake a small one over it."""
    monkeypatch.setattr(
        shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=200 * GIB, used=100 * GIB, free=100 * GIB),
    )

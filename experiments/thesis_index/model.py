"""What every module of the index shares: the exports, a row and where a figure comes from."""

from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

REPO = Path(__file__).resolve().parents[2]
EXPERIMENTS = REPO / "experiments"
EXPORT_FORMAT = "intentguard.experiment-run/1"

PROVISIONAL = "(provisional)"
MODELS = ("baseline", "zeroshot/direct", "tfidf", "setfit")

Export = Mapping[str, Any]
Where = tuple[str, str, bool]  # the dataset, its version and whether it is provisional


class IndexingError(RuntimeError):
    """The exports do not hold what a row needs."""


@dataclass(frozen=True, slots=True)
class Ref:
    """One run a number comes from, and the part it plays (`final`, `reproduction`,
    `selection`)."""

    run: str
    purpose: str


@dataclass(frozen=True, slots=True)
class Row:
    """One number: its value, interval and n, and where it comes from."""

    key: str
    number: str
    value: float
    low: float | None
    high: float | None
    n: int
    k: int | None
    verdict: str
    refs: tuple[Ref, ...]
    dataset: str
    version: str
    provisional: bool  # the dataset version is
    trained_on: str  # a provisional dataset the model trained on, when that is why
    digits: int


def fixed(value: float, digits: int) -> str:
    """A figure at the precision its report prints."""
    return f"{value:.{digits}f}"


def load_module(path: str, name: str) -> ModuleType:
    """A script of `experiments/` (H1's `compare.py`) loaded by its path."""
    spec = importlib.util.spec_from_file_location(name, EXPERIMENTS / path)
    if spec is None or spec.loader is None:
        raise IndexingError(f"{path} cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def load_exports() -> dict[str, dict[str, Any]]:
    """Every run export under `experiments/*/results/`, by run id, with the dataset
    version's `provisional` flag; other JSON files are left alone."""
    runs: dict[str, dict[str, Any]] = {}
    for path in sorted(EXPERIMENTS.glob("*/results/*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(document, dict) or document.get("format") != EXPORT_FORMAT:
            continue
        data = document["data_version"]
        run = document["run"]
        runs[run["id"]] = {
            **run,
            "provisional": bool(data and data["provisional"]),
            "dataset_items": data["item_count"] if data else 0,
        }
    return runs


def figure_row(  # noqa: PLR0917 - one number: its key, label, figure, n, runs and dataset
    key: str,
    number: str,
    figure: Mapping[str, Any],
    n: int,
    refs: Sequence[Ref],
    where: Where,
    *,
    verdict: str = "",
    trained_on: str = "",
    digits: int,
    k: int | None = None,
    interval: bool = True,
) -> Row:
    """A row for a figure shaped `{estimate, low, high}` (and `k` for a proportion)."""
    dataset, version, provisional = where
    return Row(
        key=key,
        number=number,
        value=figure["estimate"],
        low=figure["low"] if interval else None,
        high=figure["high"] if interval else None,
        n=n,
        k=k if k is not None else figure.get("k"),
        verdict=verdict,
        refs=tuple(refs),
        dataset=dataset,
        version=version,
        provisional=provisional,
        trained_on=trained_on,
        digits=digits,
    )

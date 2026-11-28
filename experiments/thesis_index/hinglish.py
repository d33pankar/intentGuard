"""The Hinglish track's rows (slice 4.12): exploratory, no hypothesis of the thesis rests on it.

The track's final runs score `wts-hinglish` v0's test split (32 items), and each row is one cell
of its figures: accuracy or macro F1, overall or in a style (`hinglish_roman`,
`hinglish_devanagari`), with `n` and a 95% percentile-bootstrap interval, through the track's own
`compare.build` over the exports (`experiments/hinglish/compare.py`; protocol in its README).
Every row is marked provisional (the data is model-written and model-labelled), and a model
trained on `wts-calls-hinglish` says so. A cell under 10 items is printed in the track's report as
"too few to compare" and is not indexed: a thesis cannot cite it, and a row of it would fail
`tests/unit/test_thesis_numbers_index.py`. Keys are
`hinglish.<dataset>.<model>.<cell>.<figure>`, read by `_hinglish` there.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .model import Export, Ref, Row, figure_row, load_module

TRACK = "experiments/hinglish/"
TRAINED_ON = "wts-calls-hinglish"
FIGURES = (("accuracy", "accuracy"), ("macro_f1", "macro F1"))
CELL_TEXT = {
    "all": "all test items",
    "hinglish_roman": "the `hinglish_roman` test items",
    "hinglish_devanagari": "the `hinglish_devanagari` test items",
}


def _named(model: Mapping[str, Any]) -> str:
    """The model as a row names it: a trained one with its registered name and version."""
    tag = model["tag"]
    if tag.startswith("setfit"):
        return f"{tag} ({model['model']} {model['version']})"
    return f"{tag} (guards {model['guards']})" if tag.startswith("baseline") else tag


def _model_rows(model: Mapping[str, Any]) -> list[Row]:
    where = ("wts-hinglish", str(model["dataset_version"]), bool(model["provisional"]))
    trained = TRAINED_ON if model["tag"].startswith("setfit") else ""
    refs = [Ref(model["run"], "final")]
    rows = []
    for cell, figures in model["cells"].items():
        if figures["too_few"]:
            continue
        for name, text in FIGURES:
            rows.append(
                figure_row(
                    f"hinglish.wts-hinglish.{model['tag']}.{cell}.{name}",
                    f"{_named(model)}: {text} on {CELL_TEXT[cell]} (exploratory)",
                    figures[name],
                    figures["n"],
                    refs,
                    where,
                    trained_on=trained,
                    digits=3,
                    k=figures["k"] if name == "accuracy" else None,
                )
            )
    return rows


def hinglish_rows(runs: Mapping[str, Export]) -> list[Row]:
    if not any(run["config_path"].startswith(TRACK) for run in runs.values()):
        return []
    compare = load_module("hinglish/compare.py", "thesis_hinglish_compare")
    document = compare.build(runs)
    rows: list[Row] = []
    for tag in compare.MODELS:
        rows += _model_rows(document["models"][tag])
    return rows

"""H3's rows: each method's test loss, action accuracy and UNCERTAIN rows forced over every
pattern, and the two paired differences to `average`, read from the final run's fusion block."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .model import Export, Ref, Row, Where, figure_row

METHODS = ("average", "weighted", "learned")
DIGITS = 4


def _method_rows(
    method: str, figures: Mapping[str, Any], refs: list[Ref], where: Where
) -> list[Row]:
    prefix = f"h3.{method}"
    forced = figures["uncertain"]
    return [
        figure_row(
            f"{prefix}.loss",
            f"{method}: normalized test loss over every pattern (secondary)",
            {"estimate": figures["loss"]},
            figures["stop_or_continue"],
            refs,
            where,
            digits=DIGITS,
            interval=False,
        ),
        figure_row(
            f"{prefix}.action_accuracy",
            f"{method}: action accuracy over every pattern and case, UNCERTAIN included "
            "(secondary; interval: bootstrap over cases)",
            figures["accuracy"],
            figures["n"],
            refs,
            where,
            digits=DIGITS,
        ),
        figure_row(
            f"{prefix}.uncertain_forced",
            f"{method}: UNCERTAIN rows forced to a decision (secondary)",
            {"estimate": forced["forced"] / forced["n"]},
            forced["n"],
            refs,
            where,
            digits=DIGITS,
            k=forced["forced"],
            interval=False,
        ),
    ]


def _difference_rows(block: Mapping[str, Any], refs: list[Ref], where: Where) -> list[Row]:
    return [
        figure_row(
            f"h3.{comparison['method']}.loss_difference",
            f"{comparison['method']}: test loss minus average's, paired over the "
            "stop-or-continue cases (primary)",
            comparison["difference"],
            comparison["cases"],
            refs,
            where,
            verdict=comparison["verdict"],
            digits=DIGITS,
        )
        for comparison in block["comparisons"]
    ]


def _run_rows(run: Export) -> list[Row]:
    block = run["metrics"]["fusion"]
    where = (run["dataset"], run["dataset_version"], run["provisional"])
    refs = [Ref(run["id"], "final")]
    everything = {item["method"]: item for item in block["figures"] if item["pattern"] == "all"}
    rows: list[Row] = []
    for method in METHODS:
        if method in everything:
            rows += _method_rows(method, everything[method], refs, where)
    return rows + _difference_rows(block, refs, where)


def h3_rows(runs: Mapping[str, Export]) -> list[Row]:
    finals = [
        run
        for run in runs.values()
        if run["kind"] == "fusion" and run["purpose"] == "final" and run["split"] == "test"
    ]
    rows: list[Row] = []
    for run in sorted(finals, key=lambda item: item["created_at"]):
        rows += _run_rows(run)
    return rows

"""H2's rows: the primary analysis at each cost ratio, read from the final runs' threshold
blocks: the paired loss difference and each policy's test loss."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .model import MODELS, Export, IndexingError, Ref, Row, Where, figure_row

H2_RATIOS = (1.0, 2.0, 5.0, 10.0)
POLICIES = (
    ("expected_loss", "loss_of_cost_choice", "cost-chosen threshold"),
    ("accuracy", "loss_of_accuracy_choice", "accuracy-chosen threshold"),
)


def _model(run: Export) -> str:
    name, style = run["model_name"], run["prompt_style"]
    if name == "baseline":
        return "baseline"
    if name == "zeroshot" and style == "direct":
        return "zeroshot/direct"
    for tail in ("tfidf", "setfit"):
        if name.endswith(f"-{tail}"):
            return tail
    raise IndexingError(f"run {run['id']}: no H2 model is named {name} {style}")


def _finals(runs: Mapping[str, Export]) -> list[Export]:
    found = [
        run
        for run in runs.values()
        if run["config_path"].startswith("experiments/h2/")
        and run["kind"] == "threshold"
        and run["purpose"] == "final"
    ]
    order = {name: place for place, name in enumerate(MODELS)}
    return sorted(found, key=lambda run: (run["dataset"] != "wts-synthetic", order[_model(run)]))


def _ratio(value: float) -> str:
    return f"{value:g}"


def _difference_of(block: Mapping[str, Any], ratio: float) -> Mapping[str, Any]:
    """The comparison of the cost-chosen threshold with the accuracy-chosen one at `ratio`."""
    (comparison,) = (
        item
        for item in block["comparisons"]
        if item["policy"] == "two_way"
        and item["cost_ratio"] == ratio
        and item["chosen_by"] == "expected_loss"
        and item["against"] == "accuracy"
    )
    return comparison  # type: ignore[no-any-return]


def _ratio_rows(prefix: str, model: str, ratio: float, run: Export, where: Where) -> list[Row]:
    block = run["metrics"]["threshold"]
    refs = [Ref(run["id"], "final")]
    tag, at = f"{_ratio(ratio)}to1", f"at {_ratio(ratio)}:1"
    choices = {
        choice["objective"]: choice
        for choice in block["choices"]
        if choice["policy"] == "two_way" and choice["cost_ratio"] == ratio
    }
    comparison = _difference_of(block, ratio)
    difference = comparison["difference"]
    evidence = "(a check of the rules, not evidence)" if ratio == 1.0 else "(primary)"
    rows = [
        figure_row(
            f"{prefix}.{tag}.loss_difference",
            f"{model} {at}: test loss, cost-chosen minus accuracy-chosen threshold {evidence}",
            difference,
            difference["n"],
            refs,
            where,
            verdict=comparison["verdict"],
            digits=3,
        )
    ]
    for objective, tail, text in POLICIES:
        figures = choices[objective]["figures"]
        number = f"{model} {at}: test loss of the {text} (secondary)"
        rows.append(
            figure_row(
                f"{prefix}.{tag}.{tail}",
                number,
                figures["loss"],
                figures["n"],
                refs,
                where,
                digits=3,
            )
        )
    return rows


def h2_rows(runs: Mapping[str, Export]) -> list[Row]:
    rows: list[Row] = []
    for run in _finals(runs):
        model = _model(run)
        where = (run["dataset"], run["dataset_version"], run["provisional"])
        prefix = f"h2.{run['dataset']}.{model}"
        for ratio in H2_RATIOS:
            rows += _ratio_rows(prefix, model, ratio, run, where)
    return rows

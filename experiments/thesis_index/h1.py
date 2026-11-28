"""H1's rows: a test figure per dataset and model, the comparisons, the transfer check and
the calibrations, through H1's own `compare.build` over the exports (it derives the figures a
run does not record and the paired bootstraps)."""

from __future__ import annotations

from collections.abc import Mapping
from types import ModuleType
from typing import Any

from .model import MODELS, Export, Ref, Row, Where, figure_row

H1_FIGURES = (
    ("macro_f1", "macro F1", "primary"),
    ("polite_deflection", "polite-deflection accuracy", "primary"),
    ("accuracy", "accuracy", "secondary"),
    ("unguarded", "accuracy on items no guard decides", "secondary"),
    ("false_stop", "false-stop rate (gold INTERESTED)", "secondary"),
    ("review", "review rate", "secondary"),
)
H1_CALIBRATION = (
    ("brier", "before", "Brier score before calibration"),
    ("brier", "after", "Brier score after calibration (out of fold)"),
    ("ece", "before", "expected calibration error before calibration"),
    ("ece", "after", "expected calibration error after calibration (out of fold)"),
)
BUILT_INS = ("baseline", "zeroshot/direct")


def refs_of(figures: Mapping[str, Any]) -> list[Ref]:
    """A test run's refs: its final run first, then the reproduction that read the same
    figures (the frozen benchmark's built-ins have both)."""
    if figures["purpose"] == "reproduction":
        return [Ref(figures["final_run"], "final"), Ref(figures["run"], "reproduction")]
    return [Ref(figures["run"], figures["purpose"])]


def _model_rows(
    prefix: str, label: str, figures: Mapping[str, Any], where: Where, *, trained_on: str = ""
) -> list[Row]:
    refs = refs_of(figures)
    rows = []
    for name, text, level in H1_FIGURES:
        figure = figures[name]
        n = figure["n"] if "k" in figure else figures["n"]
        number = f"{label}: {text} on test ({level})"
        rows.append(
            figure_row(
                f"{prefix}.{name}", number, figure, n, refs, where, trained_on=trained_on, digits=3
            )
        )
    return rows


def _named(model: str, figures: Mapping[str, Any]) -> str:
    """The model as a row names it: a trained one with its registered name and version."""
    if model in BUILT_INS:
        return model
    return f"{model} ({figures['model']} {figures['version']})"


def _comparison_rows(analysis: Mapping[str, Any], where: Where) -> list[Row]:
    dataset = where[0]
    models = analysis["models"]
    setfit = models["setfit"]
    rows = []
    for other in BUILT_INS:
        result = analysis["comparisons"][other]
        refs = [Ref(result["setfit_run"], setfit["purpose"]), *refs_of(models[other])]
        rows.append(
            figure_row(
                f"h1.{dataset}.setfit_vs_{other}.macro_f1_difference",
                f"macro F1, SetFit minus {other} (paired bootstrap; primary)",
                result["macro_f1_difference"],
                result["n"],
                refs,
                where,
                verdict=result["verdict"],
                digits=3,
            )
        )
    versus = analysis["exploratory"]["setfit_vs_tfidf"]
    refs = [Ref(versus["setfit_run"], setfit["purpose"]), *refs_of(models["tfidf"])]
    rows.append(
        figure_row(
            f"h1.{dataset}.setfit_vs_tfidf.macro_f1_difference",
            "macro F1, SetFit minus tfidf (paired bootstrap; exploratory, no verdict)",
            versus["macro_f1_difference"],
            versus["n"],
            refs,
            where,
            digits=3,
        )
    )
    return rows


def _analysis_rows(analysis: Mapping[str, Any]) -> list[Row]:
    where = (analysis["dataset"], str(analysis["version"]), bool(analysis["provisional"]))
    rows: list[Row] = []
    for model in MODELS:
        figures = analysis["models"][model]
        prefix = f"h1.{where[0]}.{model}"
        rows += _model_rows(prefix, _named(model, figures), figures, where)
    return rows + _comparison_rows(analysis, where)


def _transfer_rows(transfer: Mapping[str, Any], runs: Mapping[str, Export]) -> list[Row]:
    scored = runs[transfer["run"]]
    where = (transfer["dataset"], scored["dataset_version"], scored["provisional"])
    trained = transfer["trained_on"] if transfer["trained_on_provisional"] else ""
    label = (
        f"{transfer['model']} {transfer['version']}, trained on {transfer['trained_on']} "
        "(transfer check, no verdict)"
    )
    return _model_rows("h1.transfer.h1-calls-setfit", label, transfer, where, trained_on=trained)


def _calibration_rows(item: Mapping[str, Any]) -> list[Row]:
    model = item["model"] + (f"/{item['prompt_style']}" if item["prompt_style"] else "")
    where = (item["dataset"], str(item["dataset_version"]), bool(item["provisional"]))
    return [
        figure_row(
            f"h1.calibration.{model}.{name}_{when}",
            f"{model}: {text}, fitted on the {item['split']} split",
            item[name][when],
            item["scored"],
            [Ref(item["run"], "selection")],
            where,
            digits=3,
        )
        for name, when, text in H1_CALIBRATION
    ]


def h1_rows(runs: Mapping[str, Export], compare: ModuleType) -> list[Row]:
    document = compare.build(runs)
    rows: list[Row] = []
    for analysis in document["analyses"]:
        rows += _analysis_rows(analysis)
    rows += _transfer_rows(document["transfer"], runs)
    for item in document["calibrations"]:
        rows += _calibration_rows(item)
    return rows

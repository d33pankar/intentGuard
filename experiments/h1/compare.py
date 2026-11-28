"""H1's selection, figures and comparisons, from the committed run exports alone
(protocol: `experiments/h1/README.md`).

    uv run --project apps/api python experiments/h1/compare.py            # writes the file
    uv run --project apps/api python experiments/h1/compare.py --check    # fails on a difference
    uv run --project apps/api python experiments/h1/compare.py --markdown # the report's tables

It reads every run export under `experiments/h1/results/`, and those of the other
experiments (`experiments/*/results/`: the final runs the frozen benchmark's
reproductions repeat, and every look at a test split, which it counts), and writes
`experiments/h1/results/comparisons.json`:

- `selection`: per dataset, the SetFit grid's val figures as the unregistered train runs
  recorded them, and the configuration the protocol's rule selects (the highest val
  macro F1, then the higher val accuracy, the smaller base model, fewer pairs, the
  lower seed; a point the probe refused is listed, never selected), checked against
  the version registered;
- `models`: per dataset, each model's test run (a reproduction names the final run it
  repeats, whose rows it equals) and its figures: macro F1 with the interval the run
  records, accuracy, the false-stop and review rates (Wilson, checked against the
  run's), the confusion matrix, and the two figures a run does not record: accuracy on
  the `polite_deflection` items and on the items no guard decides (Wilson);
- `comparisons`: per dataset, the selected SetFit model against `baseline` and against
  `zeroshot` `direct` on the same test items: the difference in macro F1 with a paired
  percentile bootstrap (10,000 resamples of the items, seed 0, `scoring.stats`) and an
  exact McNemar test, and the verdict by the protocol's rule;
- `transfer`: the model selected on `wts-calls` on the frozen benchmark's test split
  (figures only: a check, not an analysis);
- `calibrations`: each `calibrate` run's Brier score and expected calibration error,
  before and after (out of fold), with the intervals it records.

The same exports give the same bytes (`tests/unit/test_thesis_numbers.py` holds the
file and the report's tables to them). Like every script here it imports
`intentguard.scoring` only, runs without Django or a database, and reads no text: the
exports hold ids, labels and scores.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from intentguard.scoring.benchmark import Row, macro_f1
from intentguard.scoring.stats import bootstrap_interval, mcnemar_from_pairs, wilson_interval

REPO = Path(__file__).resolve().parents[2]
H1 = "experiments/h1"
RESULTS = REPO / H1 / "results"
# Every other experiment's exports: the final runs the frozen benchmark's reproductions
# repeat (`benchmark/`), and every look at a test split, which the report counts.
ELSEWHERE = tuple(
    folder for folder in sorted((REPO / "experiments").glob("*/results")) if folder != RESULTS
)
OUT = RESULTS / "comparisons.json"
EXPORT_FORMAT = "intentguard.experiment-run/1"
FORMAT = "intentguard.h1-comparisons/1"
SEED = 0
RESAMPLES = 10_000
GRID_POINTS = 12
DIGITS = 3
P_FIGURES = 3  # a p-value's significant figures
P_SHOWN = 1e-3  # below it the report says `p < 0.001`
POLITE = "polite_deflection"
INTERESTED, UNCERTAIN, DISENGAGED = "INTERESTED", "UNCERTAIN", "DISENGAGED"

# The two analyses, in the report's order: the dataset, its tag in config and model
# names, and its version as an export records it.
DATASETS = (("wts-synthetic", "synthetic", "1"), ("wts-calls", "calls", "0"))
TRANSFER_CONFIG = f"{H1}/transfer-calls-on-synthetic.toml"
TRANSFER_FROM = "wts-calls"  # the dataset the transfer check's model trained on
CALIBRATE_CONFIGS = tuple(
    f"{H1}/calibrate-{name}.toml" for name in ("builtins", "synthetic", "calls")
)
# Base models from the smaller to the larger: the selection's third tie-break.
BASE_ORDER = ("all-minilm-l6-v2", "paraphrase-multilingual-minilm-l12-v2")
MODELS = ("baseline", "zeroshot/direct", "tfidf", "setfit")
OPPONENTS = ("baseline", "zeroshot/direct")

Export = Mapping[str, Any]


class ComparisonError(RuntimeError):
    """The exports do not add up to what the protocol needs."""


def load_exports(folders: Iterable[Path]) -> dict[str, Export]:
    """Every run export in `folders`, by run id; other JSON files are left alone."""
    runs: dict[str, Export] = {}
    for folder in folders:
        for path in sorted(folder.glob("*.json")):
            document = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(document, dict) or document.get("format") != EXPORT_FORMAT:
                continue
            run = document["run"]
            data = document["data_version"]
            runs[run["id"]] = {
                **run,
                "provisional": data["provisional"],
                "dataset_items": data["item_count"],
            }
    return runs


def _rows(run: Export) -> list[Row]:
    return sorted((Row(**row) for row in run["rows"]), key=lambda row: row.id)


def _round(value: float, digits: int = DIGITS) -> float:
    return round(float(value), digits)


def _interval(recorded: Mapping[str, Any]) -> dict[str, float]:
    return {key: _round(recorded[key]) for key in ("estimate", "low", "high")}


def _proportion(successes: int, n: int) -> dict[str, object]:
    if n == 0:
        return {"k": 0, "n": 0, "estimate": None, "low": None, "high": None}
    interval = wilson_interval(successes, n)
    return {
        "k": successes,
        "n": n,
        "estimate": _round(interval.estimate),
        "low": _round(interval.low),
        "high": _round(interval.high),
    }


def _correct(row: Row) -> bool:
    return row.expected == row.predicted


def _one(runs: Sequence[Export], what: str) -> Export:
    if len(runs) != 1:
        msg = f"{what}: {len(runs)} run(s) found, one expected"
        raise ComparisonError(msg)
    return runs[0]


def _model_key(run: Export, tag: str) -> str | None:
    name, style = run["model_name"], run["prompt_style"]
    keys = {
        ("baseline", ""): "baseline",
        ("zeroshot", "direct"): "zeroshot/direct",
        (f"h1-{tag}-tfidf", ""): "tfidf",
        (f"h1-{tag}-setfit", ""): "setfit",
    }
    return keys.get((name, style))


def _final_of(run: Export, runs: Mapping[str, Export]) -> Export | None:
    """The final run a reproduction repeats: the same configuration on the same version,
    whose rows it must equal."""
    if run["purpose"] != "reproduction":
        return None
    finals = [
        other
        for other in runs.values()
        if other["purpose"] == "final"
        and other["config_key"] == run["config_key"]
        and other["dataset"] == run["dataset"]
        and other["dataset_version"] == run["dataset_version"]
    ]
    final = _one(finals, f"the final run that run {run['id']} repeats")
    if not run["reproduced"] or final["rows"] != run["rows"]:
        msg = f"run {run['id']} does not reproduce its final run {final['id']}"
        raise ComparisonError(msg)
    return final


def figures(run: Export, runs: Mapping[str, Export]) -> dict[str, object]:
    """A test run's figures: those it records, checked against its rows, and the two it
    does not record."""
    rows = _rows(run)
    recorded = run["metrics"]
    if _round(macro_f1(rows)) != recorded["macro_f1"]:
        msg = f"run {run['id']}: its macro F1 does not follow from its rows"
        raise ComparisonError(msg)
    interested = [row for row in rows if row.expected == INTERESTED]
    polite = [row for row in rows if row.scenario == POLITE]
    unguarded = [row for row in rows if row.guard is None]
    final = _final_of(run, runs)
    result: dict[str, object] = {
        "run": run["id"],
        "purpose": run["purpose"],
        "final_run": None if final is None else final["id"],
        "final_config": None if final is None else final["config_path"],
        "config": run["config_path"],
        "model": run["model_name"],
        "version": run["model_version"],
        "prompt_style": run["prompt_style"],
        "n": len(rows),
        "macro_f1": _interval(recorded["intervals"]["macro_f1"]),
        "accuracy": _proportion(sum(map(_correct, rows)), len(rows)),
        "polite_deflection": _proportion(sum(map(_correct, polite)), len(polite)),
        "unguarded": _proportion(sum(map(_correct, unguarded)), len(unguarded)),
        "false_stop": _proportion(
            sum(1 for row in interested if row.predicted == DISENGAGED), len(interested)
        ),
        "review": _proportion(sum(1 for row in rows if row.predicted == UNCERTAIN), len(rows)),
        "confusion": recorded["confusion_matrix"]["rows_true_cols_pred"],
    }
    _check_recorded(result, run)
    return result


def _check_recorded(result: Mapping[str, Any], run: Export) -> None:
    """The Wilson figures computed here are the ones the run records."""
    intervals = run["metrics"]["intervals"]
    for mine, theirs in (
        ("accuracy", "accuracy"),
        ("false_stop", "false_stop_rate"),
        ("review", "review_rate"),
    ):
        recorded = intervals.get(theirs)
        if recorded is None:
            continue
        if {key: result[mine][key] for key in ("estimate", "low", "high")} != _interval(recorded):
            msg = f"run {run['id']}: its {theirs} interval differs from its rows'"
            raise ComparisonError(msg)


def runs_on_test(runs: Mapping[str, Export], dataset: str, tag: str) -> dict[str, Export]:
    """Each model's test run of H1 on `dataset`, by the report's model key."""
    configs = {f"{H1}/builtins-{tag}.toml", f"{H1}/trained-{tag}.toml"}
    found: dict[str, list[Export]] = {}
    for run in runs.values():
        if run["dataset"] != dataset or run["split"] != "test" or run["config_path"] not in configs:
            continue
        key = _model_key(run, tag)
        if key is not None:
            found.setdefault(key, []).append(run)
    return {key: _one(found.get(key, []), f"{dataset} test, {key}") for key in MODELS}


def _point(run: Export) -> dict[str, object]:
    train = run["config"]["train"]
    metrics = run["metrics"]
    not_run = set(metrics) == {"not_run"}
    return {
        "version": run["model_version"],
        "run": run["id"],
        "config": run["config_path"],
        "base_model": train["base_model"],
        "num_iterations": train["num_iterations"],
        "seed": train["seed"],
        "not_run": not_run,
        "macro_f1": None if not_run else metrics["macro_f1"],
        "accuracy": None if not_run else metrics["accuracy"],
        "seconds": None if not_run else run["artifacts"]["training"]["details"]["seconds"],
    }


def _rank(point: Mapping[str, Any]) -> tuple[float, float, int, int, int]:
    """The protocol's order: the best point first."""
    return (
        -point["macro_f1"],
        -point["accuracy"],
        BASE_ORDER.index(point["base_model"]),
        point["num_iterations"],
        point["seed"],
    )


def _grid_order(point: Mapping[str, Any]) -> tuple[int, int, int]:
    return (BASE_ORDER.index(point["base_model"]), point["num_iterations"], point["seed"])


def selection(runs: Mapping[str, Export], dataset: str, tag: str) -> dict[str, object]:
    """The grid's val figures and the configuration the protocol's rule selects."""
    name = f"h1-{tag}-setfit"
    trains = [
        run
        for run in runs.values()
        if run["kind"] == "train" and run["dataset"] == dataset and run["model_name"] == name
    ]
    points = [_point(run) for run in trains if "bundle_sha256" not in run["artifacts"]]
    if len({point["version"] for point in points}) != len(points) or len(points) != GRID_POINTS:
        msg = f"{dataset}: {len(points)} unregistered grid run(s), {GRID_POINTS} distinct expected"
        raise ComparisonError(msg)
    ran = sorted((point for point in points if not point["not_run"]), key=_rank)
    if not ran:
        msg = f"{dataset}: no configuration of the grid ran"
        raise ComparisonError(msg)
    chosen = ran[0]
    registered = [run for run in trains if "bundle_sha256" in run["artifacts"]]
    register_run = _one(registered, f"{dataset}: the registered SetFit train run")
    if register_run["model_version"] != chosen["version"]:
        msg = f"{dataset}: {register_run['model_version']} is registered, not {chosen['version']}"
        raise ComparisonError(msg)
    return {
        "selected": chosen["version"],
        "registered_run": register_run["id"],
        # The training split as the trainer read it: its items less those a guard decides.
        "train_items": register_run["artifacts"]["training"]["items"],
        "train_left_out": len(register_run["artifacts"]["training"]["left_out"]),
        "registered_val": {
            "macro_f1": register_run["metrics"]["macro_f1"],
            "accuracy": register_run["metrics"]["accuracy"],
        },
        "points": sorted(points, key=_grid_order),
    }


def verdict(low: float, high: float) -> str:
    """The protocol's rule on the interval of SetFit's macro F1 minus the other model's."""
    if low > 0:
        return "supported"
    if high < 0:
        return "not supported"
    return "inconclusive"


def compare(first: Export, second: Export) -> dict[str, object]:
    """`first` (SetFit) against `second` on the same test items."""
    a, b = _rows(first), _rows(second)
    if [row.id for row in a] != [row.id for row in b]:
        msg = f"runs {first['id']} and {second['id']} did not score the same items"
        raise ComparisonError(msg)
    pairs = list(zip(a, b, strict=True))

    def difference(sample: Sequence[tuple[Row, Row]]) -> float:
        return macro_f1([one for one, _ in sample]) - macro_f1([two for _, two in sample])

    interval = bootstrap_interval(pairs, difference, seed=SEED, resamples=RESAMPLES)
    test = mcnemar_from_pairs([_correct(row) for row in a], [_correct(row) for row in b])
    return {
        "setfit_run": first["id"],
        "other_run": second["id"],
        "n": len(pairs),
        "macro_f1_difference": {
            "estimate": _round(interval.estimate),
            "low": _round(interval.low),
            "high": _round(interval.high),
            "method": interval.method,
            "resamples": RESAMPLES,
            "seed": SEED,
        },
        "mcnemar": {
            "setfit_only": test.b,
            "other_only": test.c,
            "p_value": float(f"{test.p_value:.{P_FIGURES}g}"),
        },
        # The rule reads the interval as computed, before rounding.
        "verdict": verdict(interval.low, interval.high),
    }


def calibrations(runs: Mapping[str, Export]) -> list[dict[str, object]]:
    """Each H1 calibrate run's figures, before and after, as it records them."""
    found = []
    for run in runs.values():
        if run["kind"] != "calibrate" or not run["config_path"].startswith(f"{H1}/"):
            continue
        block = run["metrics"]["calibration"]
        metrics = block["metrics"]
        found.append(
            {
                "run": run["id"],
                "config": run["config_path"],
                "model": run["model_name"],
                "version": run["model_version"],
                "prompt_style": run["prompt_style"],
                "dataset": run["dataset"],
                "dataset_version": run["dataset_version"],
                "provisional": run["provisional"],
                "split": run["split"],
                "method": block["method"],
                "settings": block["settings"],
                "fitted": block["n"],
                "scored": metrics["n"],
                "brier": {when: _interval(metrics["brier"][when]) for when in ("before", "after")},
                "ece": {when: _interval(metrics["ece"][when]) for when in ("before", "after")},
            }
        )
    return sorted(found, key=_calibration_order)


def _calibration_order(item: Mapping[str, Any]) -> tuple[int, int]:
    """The built-ins first, then each dataset's models, in the report's model order."""
    model = str(item["model"])
    kind = next(
        index
        for index, key in enumerate(("baseline", "zeroshot", "-tfidf", "-setfit"))
        if model == key or model.endswith(key)
    )
    return CALIBRATE_CONFIGS.index(item["config"]), kind


def _test_looks(runs: Mapping[str, Export], dataset: str, version: str) -> int:
    """How many committed runs read this version's test split: every final run and every
    reproduction, of any experiment."""
    return sum(
        1
        for run in runs.values()
        if run["dataset"] == dataset
        and run["dataset_version"] == version
        and run["split"] == "test"
    )


def analysis(runs: Mapping[str, Export], dataset: str, tag: str, version: str) -> dict[str, Any]:
    tests = runs_on_test(runs, dataset, tag)
    return {
        "dataset": dataset,
        "version": version,
        "provisional": tests["setfit"]["provisional"],
        "items": tests["setfit"]["dataset_items"],
        "test_looks": _test_looks(runs, dataset, version),
        "polite_deflection_gold": _gold_of(tests["setfit"], POLITE),
        "selection": selection(runs, dataset, tag),
        "models": {key: figures(run, runs) for key, run in tests.items()},
        "comparisons": {other: compare(tests["setfit"], tests[other]) for other in OPPONENTS},
        # Outside the protocol, which compares SetFit with the built-ins only: no verdict.
        "exploratory": {
            "setfit_vs_tfidf": _without_verdict(compare(tests["setfit"], tests["tfidf"]))
        },
    }


def _gold_of(run: Export, scenario: str) -> dict[str, int]:
    """The gold labels of a scenario's items in a run, counted."""
    counts: dict[str, int] = {}
    for row in _rows(run):
        if row.scenario == scenario:
            counts[row.expected] = counts.get(row.expected, 0) + 1
    return dict(sorted(counts.items()))


def _without_verdict(result: Mapping[str, object]) -> dict[str, object]:
    return {key: value for key, value in result.items() if key != "verdict"}


def build(runs: Mapping[str, Export]) -> dict[str, object]:
    transfer = _one(
        [
            run
            for run in runs.values()
            if run["config_path"] == TRANSFER_CONFIG and run["split"] == "test"
        ],
        "the transfer check's test run",
    )
    analyses = [analysis(runs, *dataset) for dataset in DATASETS]
    trained_on = next(item for item in analyses if item["dataset"] == TRANSFER_FROM)
    return {
        "format": FORMAT,
        "protocol": f"{H1}/README.md",
        "analyses": analyses,
        "transfer": {
            "dataset": transfer["dataset"],
            "trained_on": TRANSFER_FROM,
            "trained_on_provisional": trained_on["provisional"],
            **figures(transfer, runs),
        },
        "calibrations": calibrations(runs),
    }


def dumps(document: Mapping[str, object]) -> str:
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


# The report's tables (docs/benchmark-results.md, H1), rendered from the document alone.

FIGURE_HEAD = (
    "Model",
    "Macro F1 [95%]",
    "Polite deflection",
    "Accuracy",
    "No guard",
    "False stops",
    "Review rate",
    "Run",
)


def _f(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.3f}"


def _ci(figure: Mapping[str, Any]) -> str:
    return f"{_f(figure['estimate'])} [{_f(figure['low'])}, {_f(figure['high'])}]"


def _p(value: float) -> str:
    return "p < 0.001" if value < P_SHOWN else f"p = {value:.3f}"


def _share(figure: Mapping[str, Any]) -> str:
    return f"{figure['k']}/{figure['n']}: {_ci(figure)}" if figure["n"] else "n/a"


def _table(head: Sequence[str], rows: Iterable[Sequence[str]]) -> list[str]:
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    return lines


def _mark(item: Mapping[str, Any]) -> str:
    return " (provisional)" if item["provisional"] else ""


def _gold(counts: Mapping[str, int]) -> str:
    if len(counts) == 1:
        return f"all gold {next(iter(counts))}"
    return ", ".join(f"{count} gold {label}" for label, count in counts.items())


def _title(item: Mapping[str, Any]) -> str:
    mark = ", **provisional**" if item["provisional"] else ""
    return f"`{item['dataset']}` v{item['version']}{mark}"


def _model_label(key: str, result: Mapping[str, Any], item: Mapping[str, Any]) -> str:
    provisional = item["provisional"]
    if key in ("tfidf", "setfit"):
        mark = ", provisional" if provisional else ""
        return f"{key} (`{result['model']}` {result['version']}{mark})"
    return f"{key}{_mark(item)}"


def _run_cell(result: Mapping[str, Any]) -> str:
    if result["final_run"]:
        return f"`{result['final_run']}` (final), `{result['run']}` (reproduction)"
    return f"`{result['run']}`"


def _figure_row(label: str, result: Mapping[str, Any]) -> list[str]:
    return [
        label,
        _ci(result["macro_f1"]),
        _share(result["polite_deflection"]),
        _share(result["accuracy"]),
        _share(result["unguarded"]),
        _share(result["false_stop"]),
        _share(result["review"]),
        _run_cell(result),
    ]


def _selection_md(analyses: Sequence[Mapping[str, Any]]) -> list[str]:
    lines = ["### Selection on val (the SetFit grid)", ""]
    for item in analyses:
        chosen = item["selection"]

        def name(point: Mapping[str, Any], selected: str = chosen["selected"]) -> str:
            version = str(point["version"])
            return f"**{version}**" if version == selected else version

        lines += [f"{_title(item)}: selected **{chosen['selected']}**.", ""]
        lines += _table(
            ("Point", "Val macro F1", "Val accuracy", "Train seconds", "Run"),
            (
                [
                    name(point),
                    "not run" if point["not_run"] else _f(point["macro_f1"]),
                    "not run" if point["not_run"] else _f(point["accuracy"]),
                    "" if point["seconds"] is None else f"{point['seconds']:.1f}",
                    f"`{point['run']}`",
                ]
                for point in chosen["points"]
            ),
        )
        val = chosen["registered_val"]
        lines += [
            "",
            f"Trained again with `--register` (run `{chosen['registered_run']}`), its bundle "
            f"scored val at macro F1 {_f(val['macro_f1'])}, accuracy {_f(val['accuracy'])}.",
            "",
        ]
    return lines


def _figures_md(analyses: Sequence[Mapping[str, Any]]) -> list[str]:
    lines = ["### Test figures", ""]
    for item in analyses:
        models = item["models"]
        polite = models["setfit"]["polite_deflection"]["n"]
        lines += [
            f"{_title(item)}, {models['setfit']['n']} test items of {item['items']}. The committed "
            f"runs read its test split {item['test_looks']} times, each a method's first look or a "
            "reproduction of one (a floor: a read with no committed export, such as a Phase 1 "
            f"`eval --save` row, is not counted). Its {polite} `polite_deflection` items are "
            f"{_gold(item['polite_deflection_gold'])}.",
            "",
        ]
        rows = [
            _figure_row(_model_label(key, result, item), result) for key, result in models.items()
        ]
        lines += [*_table(FIGURE_HEAD, rows), ""]
    lines += [
        "Confusion matrices (rows: gold INTERESTED, UNCERTAIN, DISENGAGED; each row's "
        "counts decided INTERESTED, UNCERTAIN, DISENGAGED):",
        "",
    ]
    lines += _table(
        ("Dataset", "Model", "INTERESTED", "UNCERTAIN", "DISENGAGED"),
        (
            [
                f"`{item['dataset']}`{_mark(item)}",
                key,
                *(" ".join(map(str, row)) for row in result["confusion"]),
            ]
            for item in analyses
            for key, result in item["models"].items()
        ),
    )
    return [*lines, ""]


def _comparison_row(item: Mapping[str, Any], other: str, result: Mapping[str, Any]) -> list[str]:
    test = result["mcnemar"]
    provisional = " (provisional)" if item["provisional"] else ""
    return [
        _title(item),
        other,
        _ci(result["macro_f1_difference"]),
        f"{test['setfit_only']} / {test['other_only']}, {_p(test['p_value'])}",
        f"**{result['verdict']}**{provisional}",
    ]


def _comparisons_md(analyses: Sequence[Mapping[str, Any]]) -> list[str]:
    head = (
        "Dataset",
        "SetFit against",
        "Macro F1 difference [95% paired bootstrap]",
        "McNemar: SetFit only / other only, exact p",
        "Verdict",
    )
    rows = [
        _comparison_row(item, other, result)
        for item in analyses
        for other, result in item["comparisons"].items()
    ]
    return ["### Comparisons and verdicts", "", *_table(head, rows), ""]


def _transfer_md(transfer: Mapping[str, Any]) -> list[str]:
    label = f"`{transfer['model']}` {transfer['version']}"
    source = f"`{transfer['trained_on']}`"
    provisional = transfer["trained_on_provisional"]
    trained = f" (trained on provisional {source})" if provisional else ""
    return [
        "### Transfer check",
        "",
        f"The SetFit model selected on {source}{', **provisional**' if provisional else ''} "
        f"({label}), on the frozen benchmark's {transfer['n']} gold-labelled test items "
        "(figures only, no verdict):",
        "",
        *_table(FIGURE_HEAD, [_figure_row(label + trained, transfer)]),
        "",
    ]


def _exploratory_md(analyses: Sequence[Mapping[str, Any]]) -> list[str]:
    head = (
        "Dataset",
        "SetFit against tfidf: macro F1 difference [95% paired bootstrap]",
        "McNemar: SetFit only / tfidf only, exact p",
    )
    rows = []
    for item in analyses:
        result = item["exploratory"]["setfit_vs_tfidf"]
        test = result["mcnemar"]
        rows.append(
            [
                _title(item),
                _ci(result["macro_f1_difference"]),
                f"{test['setfit_only']} / {test['other_only']}, {_p(test['p_value'])}",
            ]
        )
    return [
        "### Exploratory: SetFit against tfidf (outside the protocol, no verdict)",
        "",
        *_table(head, rows),
        "",
    ]


def _calibrated_model(item: Mapping[str, Any]) -> str:
    if item["prompt_style"]:
        return f"`{item['model']}` {item['prompt_style']}"
    if str(item["model"]).startswith("h1-"):
        return f"`{item['model']}` {item['version']}"
    return f"`{item['model']}`"


def _calibration_md(items: Sequence[Mapping[str, Any]]) -> list[str]:
    head = (
        "Model",
        "Fitted on",
        "Fitted / scored",
        "Brier before",
        "Brier after",
        "ECE before",
        "ECE after",
        "Run",
    )
    rows = [
        [
            _calibrated_model(item),
            f"`{item['dataset']}` v{item['dataset_version']} {item['split']}"
            + (" (provisional)" if item["provisional"] else ""),
            f"{item['fitted']} / {item['scored']}",
            _ci(item["brier"]["before"]),
            _ci(item["brier"]["after"]),
            _ci(item["ece"]["before"]),
            _ci(item["ece"]["after"]),
            f"`{item['run']}`",
        ]
        for item in items
    ]
    return ["### Calibration (isotonic; after is out of fold)", "", *_table(head, rows)]


def markdown(document: Mapping[str, Any]) -> str:
    analyses = document["analyses"]
    sections: list[Callable[[], list[str]]] = [
        lambda: _selection_md(analyses),
        lambda: _figures_md(analyses),
        lambda: _comparisons_md(analyses),
        lambda: _exploratory_md(analyses),
        lambda: _transfer_md(document["transfer"]),
        lambda: _calibration_md(document["calibrations"]),
    ]
    return "\n".join(line for section in sections for line in section()) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="H1's comparisons, from the run exports")
    parser.add_argument("--check", action="store_true", help="fail when the file differs")
    parser.add_argument("--markdown", action="store_true", help="print the report's tables")
    options = parser.parse_args(argv)
    document = build(load_exports((RESULTS, *ELSEWHERE)))
    if options.markdown:
        sys.stdout.write(markdown(document))
        return 0
    text = dumps(document)
    if options.check:
        if not OUT.exists() or OUT.read_text(encoding="utf-8") != text:
            sys.stderr.write(f"{OUT.relative_to(REPO)} is not what the exports give\n")
            return 1
        return 0
    OUT.write_text(text, encoding="utf-8")
    sys.stdout.write(f"wrote {OUT.relative_to(REPO)}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

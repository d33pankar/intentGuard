"""The Hinglish track's selection, figures and guard comparison, from the committed run
exports alone (protocol: `experiments/hinglish/README.md`). Exploratory: no verdict.

    uv run --project apps/api python experiments/hinglish/compare.py            # writes the file
    uv run --project apps/api python experiments/hinglish/compare.py --check    # fails on a diff
    uv run --project apps/api python experiments/hinglish/compare.py --markdown # the report tables
    uv run --project apps/api python experiments/hinglish/compare.py --selection # the winners

It reads every run export under `experiments/hinglish/results/` (and, to count the looks at
the test split, those of every other experiment) and writes
`experiments/hinglish/results/comparisons.json`:

- `selection`: per base model, the grid's twelve unregistered train runs with their val figures
  on the Hinglish val items (the 16 with a `hinglish_*` style: macro F1 and accuracy) and on the
  combined val split (64 items), as computed from the runs' rows, and the point the protocol's
  rule selects (the highest Hinglish val macro F1, then the higher combined val macro F1, then
  the higher Hinglish val accuracy, then fewer pairs, then the lower seed; figures at three
  decimals; a point the probe refused is listed, never selected), checked against the version
  registered;
- `models`: per model, its final run on the `wts-hinglish` test split and its figures overall
  and per style (`hinglish_roman`, `hinglish_devanagari`): `n`, accuracy and macro F1 each with
  a 95% percentile-bootstrap interval (2,000 resamples of the cell's items, seed 0,
  `scoring.stats`), accuracy per style checked against the run's recorded `by_style`; a cell
  under 10 items is `too_few`, never compared;
- `guards`: the baseline under the v1 and under the v2 guards on the same items: how many each
  guard set decided, the items whose decision differs, and every guard decision that is not the
  gold label (a stop on an item not gold DISENGAGED is a false stop), by key;
- `looks`: every run that read the test split of `wts-hinglish`, and a check that no run read
  the test split of `wts-calls-hinglish`.

The same exports give the same bytes. Like every script here it imports `intentguard.scoring`
only, runs without Django or a database, and reads no text: the exports hold ids, labels and
scores.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from intentguard.scoring.benchmark import Row, macro_f1
from intentguard.scoring.stats import bootstrap_interval

REPO = Path(__file__).resolve().parents[2]
TRACK = "experiments/hinglish"
RESULTS = REPO / TRACK / "results"
OUT = RESULTS / "comparisons.json"
EXPORT_FORMAT = "intentguard.experiment-run/1"
FORMAT = "intentguard.hinglish-comparisons/1"
SEED = 0
DIGITS = 3
MIN_CELL = 10  # a cell under this many items is printed as too few to compare
TRAIN_DATASET = "wts-calls-hinglish"
TEST_DATASET = "wts-hinglish"
STYLES = ("hinglish_roman", "hinglish_devanagari")
CELLS = ("all", *STYLES)
GUARD_OPT_OUT, GUARD_BARE_REPLY = "opt_out", "bare_reply"
INTERESTED, UNCERTAIN, DISENGAGED = "INTERESTED", "UNCERTAIN", "DISENGAGED"
# The two base models, from the smaller to the larger (the selection's last tie-breaks are by
# pairs and seed, so the order is only the report's), by the tag a point's name carries.
BASES = {"minilm": "all-minilm-l6-v2", "multilingual": "paraphrase-multilingual-minilm-l12-v2"}
POINTS_PER_BASE = 6  # num_iterations 5 and 20, seeds 0, 1 and 2: twelve points in all
TRAINED_CONFIG = f"{TRACK}/trained.toml"
# The models of the report, in its order: a tag, the config that scored it and how to find it.
BUILTINS_V2 = f"{TRACK}/builtins-v2.toml"
BASELINE_V1 = f"{TRACK}/baseline-v1.toml"
MODELS = ("setfit-minilm", "setfit-multilingual", "zeroshot-direct", "baseline-v2", "baseline-v1")
TRAINED_MODEL = "hinglish-setfit"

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
            runs[run["id"]] = {**run, "provisional": bool(data and data["provisional"])}
    return runs


def _rows(run: Export) -> list[Row]:
    return sorted((Row(**row) for row in run["rows"]), key=lambda row: row.id)


def _in_cell(rows: Sequence[Row], cell: str) -> list[Row]:
    return list(rows) if cell == "all" else [row for row in rows if row.style == cell]


def _hinglish(rows: Sequence[Row]) -> list[Row]:
    return [row for row in rows if row.style in STYLES]


def _accuracy(rows: Sequence[Row]) -> float:
    return sum(1 for row in rows if row.expected == row.predicted) / len(rows)


def _round(value: float) -> float:
    return round(float(value), DIGITS)


def _one(runs: Sequence[Export], what: str) -> Export:
    if len(runs) != 1:
        msg = f"{what}: {len(runs)} run(s) found, one expected"
        raise ComparisonError(msg)
    return runs[0]


# ---- one cell: n, accuracy and macro F1 with their intervals ------------------------------


def _figure(rows: Sequence[Row], statistic: Callable[[Sequence[Row]], float]) -> dict[str, float]:
    interval = bootstrap_interval(rows, statistic, seed=SEED)
    return {
        "estimate": _round(interval.estimate),
        "low": _round(interval.low),
        "high": _round(interval.high),
    }


def cell(rows: Sequence[Row]) -> dict[str, Any]:
    """A cell's figures: `n`, and accuracy and macro F1 with 95% percentile-bootstrap
    intervals; `too_few` (and no figure) under `MIN_CELL` items."""
    n = len(rows)
    if n == 0:
        return {"n": 0, "too_few": True}
    if n < MIN_CELL:
        return {"n": n, "too_few": True}
    correct = sum(1 for row in rows if row.expected == row.predicted)
    return {
        "n": n,
        "too_few": False,
        "k": correct,
        "accuracy": _figure(rows, _accuracy),
        "macro_f1": _figure(rows, macro_f1),
    }


# ---- selection ---------------------------------------------------------------------------


def _point(run: Export) -> tuple[str, int, int]:
    """A grid run's base tag, pairs and seed, from the config it recorded."""
    train = run["config"]["train"]
    tag = next((tag for tag, key in BASES.items() if key == train["base_model"]), None)
    if tag is None:
        msg = f"run {run['id']}: base model {train['base_model']} is not in the grid"
        raise ComparisonError(msg)
    return tag, int(train["num_iterations"]), int(train["seed"])


def _name(tag: str, pairs: int, seed: int) -> str:
    return f"{tag}-i{pairs}-s{seed}"


def grid_runs(runs: Mapping[str, Export]) -> list[Export]:
    """The grid's selection runs: a train run of this track's configs that registered no model."""
    return [
        run
        for run in runs.values()
        if run["kind"] == "train"
        and run["config_path"].startswith(f"{TRACK}/train-")
        and run["dataset"] == TRAIN_DATASET
        and not run["artifacts"].get("bundle_sha256")
    ]


def _selection_row(run: Export) -> dict[str, Any]:
    tag, pairs, seed = _point(run)
    point: dict[str, Any] = {
        "point": _name(tag, pairs, seed),
        "base": tag,
        "num_iterations": pairs,
        "seed": seed,
        "run": run["id"],
        "version": run["model_version"],
    }
    if not run["rows"]:
        return {**point, "not_run": run["artifacts"].get("probe")}
    rows = _rows(run)
    hinglish = _hinglish(rows)
    recorded = run["metrics"]
    combined = {
        "n": len(rows),
        "macro_f1": _round(macro_f1(rows)),
        "accuracy": _round(_accuracy(rows)),
    }
    if (combined["macro_f1"], combined["accuracy"]) != (recorded["macro_f1"], recorded["accuracy"]):
        msg = f"run {run['id']}: its rows do not give the figures it recorded"
        raise ComparisonError(msg)
    return {
        **point,
        "not_run": None,
        "hinglish_val": {
            "n": len(hinglish),
            "macro_f1": _round(macro_f1(hinglish)),
            "accuracy": _round(_accuracy(hinglish)),
        },
        "combined_val": combined,
        "left_out_of_training": len(run["artifacts"]["training"]["left_out"]),
        "training_items": run["artifacts"]["training"]["items"],
    }


def _order(point: Mapping[str, Any]) -> tuple[float, float, float, int, int]:
    """Higher is better in the first three; fewer pairs and a lower seed break ties."""
    return (
        point["hinglish_val"]["macro_f1"],
        point["combined_val"]["macro_f1"],
        point["hinglish_val"]["accuracy"],
        -point["num_iterations"],
        -point["seed"],
    )


def _registered(runs: Mapping[str, Export], tag: str) -> list[Export]:
    """The train runs of this track that registered a model of base `tag`."""
    return [
        run
        for run in runs.values()
        if run["kind"] == "train"
        and run["config_path"].startswith(f"{TRACK}/train-")
        and run["artifacts"].get("bundle_sha256")
        and _point(run)[0] == tag
    ]


def selection(runs: Mapping[str, Export]) -> dict[str, Any]:
    """The grid per base model and the point the rule selects, checked against what is
    registered."""
    points = sorted(
        (_selection_row(run) for run in grid_runs(runs)),
        key=lambda p: (list(BASES).index(p["base"]), p["num_iterations"], p["seed"]),
    )
    chosen: dict[str, Any] = {}
    for tag in BASES:
        mine = [p for p in points if p["base"] == tag]
        if len(mine) != POINTS_PER_BASE:
            msg = f"{tag}: {len(mine)} grid run(s) found, {POINTS_PER_BASE} expected"
            raise ComparisonError(msg)
        eligible = [p for p in mine if not p["not_run"]]
        if not eligible:
            msg = f"{tag}: no grid point ran"
            raise ComparisonError(msg)
        best = max(eligible, key=_order)
        registered = _registered(runs, tag)
        entry: dict[str, Any] = {"point": best["point"], "run": best["run"], "registered": None}
        if registered:
            run = _one(registered, f"{tag}: the registered train run")
            if run["model_version"] != best["version"]:
                msg = (
                    f"{tag}: registered {run['model_version']}, the rule selects {best['version']}"
                )
                raise ComparisonError(msg)
            rows = _rows(run)
            same = [(r.id, r.predicted) for r in rows] == [
                (r.id, r.predicted) for r in _rows(runs[best["run"]])
            ]
            entry["registered"] = {
                "run": run["id"],
                "version": run["model_version"],
                "bundle_sha256": run["artifacts"]["bundle_sha256"],
                "hinglish_val": {
                    "n": len(_hinglish(rows)),
                    "macro_f1": _round(macro_f1(_hinglish(rows))),
                    "accuracy": _round(_accuracy(_hinglish(rows))),
                },
                "combined_val": {
                    "n": len(rows),
                    "macro_f1": run["metrics"]["macro_f1"],
                    "accuracy": run["metrics"]["accuracy"],
                },
                "same_labels_as_the_grid_run": same,
                "checks": run["artifacts"].get("checks", {}),
            }
        chosen[tag] = entry
    return {"points": points, "selected": chosen}


# ---- the final runs ------------------------------------------------------------------------


def _finals(runs: Mapping[str, Export]) -> list[Export]:
    return [
        run
        for run in runs.values()
        if run["kind"] == "eval"
        and run["dataset"] == TEST_DATASET
        and run["split"] == "test"
        and run["purpose"] == "final"
        and run["config_path"].startswith(f"{TRACK}/")
    ]


def _tag_of(run: Export) -> str:
    path, name = run["config_path"], run["model_name"]
    if path == BASELINE_V1 and name == "baseline":
        return "baseline-v1"
    if path == BUILTINS_V2 and name == "baseline":
        return "baseline-v2"
    if path == BUILTINS_V2 and name == "zeroshot" and run["prompt_style"] == "direct":
        return "zeroshot-direct"
    if path == TRAINED_CONFIG and name == TRAINED_MODEL:
        for tag in BASES:
            if run["model_version"].startswith(f"{tag}-"):
                return f"setfit-{tag}"
    msg = f"run {run['id']}: no model of the report is {name} {run['model_version']} in {path}"
    raise ComparisonError(msg)


def _val_run(runs: Mapping[str, Export], final: Export) -> Export | None:
    """The val run a final run follows, when its export is there."""
    return runs.get(final.get("selected_by_id") or "")


def _model(runs: Mapping[str, Export], tag: str, final: Export) -> dict[str, Any]:
    rows = _rows(final)
    cells = {name: cell(_in_cell(rows, name)) for name in CELLS}
    recorded = final["metrics"].get("by_style", {})
    for style in STYLES:
        items = _in_cell(rows, style)
        if items and recorded.get(style) != _round(_accuracy(items)):
            msg = f"run {final['id']}: by_style {style} is not what its rows give"
            raise ComparisonError(msg)
    if final["metrics"]["accuracy"] != _round(_accuracy(rows)):
        msg = f"run {final['id']}: its accuracy is not what its rows give"
        raise ComparisonError(msg)
    val = _val_run(runs, final)
    return {
        "tag": tag,
        "run": final["id"],
        "model": final["model_name"],
        "version": final["model_version"],
        "prompt_style": final["prompt_style"] or None,
        "config": final["config_path"],
        "guards": final["config"].get("guards", "v1"),
        "dataset_version": final["dataset_version"],
        "provisional": final["provisional"],
        "commit": final["commit"],
        "cells": cells,
        "val_run": val["id"] if val else None,
        "val": cell(_rows(val)) if val else None,
    }


def models(runs: Mapping[str, Export]) -> dict[str, Any]:
    by_tag: dict[str, Export] = {}
    for run in _finals(runs):
        tag = _tag_of(run)
        if tag in by_tag:
            msg = f"two final runs for {tag}"
            raise ComparisonError(msg)
        by_tag[tag] = run
    missing = [tag for tag in MODELS if tag not in by_tag]
    if missing:
        msg = f"no final run for {', '.join(missing)}"
        raise ComparisonError(msg)
    return {tag: _model(runs, tag, by_tag[tag]) for tag in MODELS}


# ---- the guards ------------------------------------------------------------------------------


def _decision(row: Row | None) -> dict[str, Any] | None:
    return None if row is None else {"guard": row.guard, "predicted": row.predicted}


def _guard_split(first: Export, second: Export) -> dict[str, Any]:
    """The baseline under v1 (`first`) and v2 (`second`) on the same items."""
    one = {row.id: row for row in _rows(first)}
    two = {row.id: row for row in _rows(second)}
    if one.keys() != two.keys():
        msg = "the two baseline runs did not read the same items"
        raise ComparisonError(msg)

    def decided(rows: Mapping[str, Row]) -> dict[str, int]:
        found = Counter(row.guard for row in rows.values() if row.guard)
        return {GUARD_OPT_OUT: found[GUARD_OPT_OUT], GUARD_BARE_REPLY: found[GUARD_BARE_REPLY]}

    def named(row: Row) -> dict[str, Any]:
        return {
            "key": row.id,
            "scenario": row.scenario,
            "style": row.style,
            "expected": row.expected,
        }

    changed = [
        {**named(two[key]), "v1": _decision(one[key]), "v2": _decision(two[key])}
        for key in sorted(two)
        if one[key].guard != two[key].guard
    ]

    def wrong(rows: Mapping[str, Row]) -> list[dict[str, Any]]:
        return [
            {
                **named(row),
                "guard": row.guard,
                "predicted": row.predicted,
                "false_stop": row.guard == GUARD_OPT_OUT and row.expected != DISENGAGED,
            }
            for row in sorted(rows.values(), key=lambda r: r.id)
            if row.guard and row.predicted != row.expected
        ]

    def recall(rows: Mapping[str, Row], scenario: str, guard: str) -> dict[str, int]:
        mine = [row for row in rows.values() if row.scenario == scenario]
        return {"n": len(mine), "decided": sum(1 for row in mine if row.guard == guard)}

    return {
        "n": len(two),
        "v1_run": first["id"],
        "v2_run": second["id"],
        "v1": {"decided": decided(one), "wrong": wrong(one)},
        "v2": {"decided": decided(two), "wrong": wrong(two)},
        "changed": changed,
        "opt_out_scenario": {
            "v1": recall(one, "opt_out", GUARD_OPT_OUT),
            "v2": recall(two, "opt_out", GUARD_OPT_OUT),
        },
        "thin_reply_scenario": {
            "v1": recall(one, "thin_reply", GUARD_BARE_REPLY),
            "v2": recall(two, "thin_reply", GUARD_BARE_REPLY),
        },
    }


def guards(runs: Mapping[str, Export]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for split in ("test", "val"):
        found = [
            run
            for run in runs.values()
            if run["kind"] == "eval"
            and run["dataset"] == TEST_DATASET
            and run["split"] == split
            and run["model_name"] == "baseline"
            and run["config_path"] in (BASELINE_V1, BUILTINS_V2)
            and (run["purpose"] == "final" if split == "test" else run["purpose"] == "selection")
        ]
        v1 = _one([r for r in found if r["config_path"] == BASELINE_V1], f"baseline v1 {split}")
        v2 = _one([r for r in found if r["config_path"] == BUILTINS_V2], f"baseline v2 {split}")
        out[split] = _guard_split(v1, v2)
    return out


# ---- the looks at the test split --------------------------------------------------------------


def looks(runs: Mapping[str, Export]) -> dict[str, Any]:
    """Every run that read the test split of `wts-hinglish`, and the test split of
    `wts-calls-hinglish` never read."""
    read = sorted(
        (
            {
                "run": run["id"],
                "purpose": run["purpose"],
                "config": run["config_path"],
                "model": run["model_name"],
                "version": run["model_version"],
                "guards": run["config"].get("guards", "v1") if run["config"] else "v1",
            }
            for run in runs.values()
            if run["dataset"] == TEST_DATASET and run["split"] == "test"
        ),
        key=lambda look: (look["config"], look["model"], look["version"], look["purpose"]),
    )
    composite = [
        run["id"]
        for run in runs.values()
        if run["dataset"] == TRAIN_DATASET and run["split"] == "test"
    ]
    if composite:
        msg = f"{TRAIN_DATASET}'s test split was read by {composite}"
        raise ComparisonError(msg)
    return {
        "reads": read,
        "by_purpose": dict(sorted(Counter(look["purpose"] for look in read).items())),
        "composite_test_reads": 0,
    }


# ---- the document and the report's tables -------------------------------------------------------


def build(runs: Mapping[str, Export]) -> dict[str, Any]:
    return {
        "format": FORMAT,
        "min_cell": MIN_CELL,
        "bootstrap": {"seed": SEED, "resamples": 2000, "confidence": 0.95},
        "selection": selection(runs),
        "models": models(runs),
        "guards": guards(runs),
        "looks": looks(runs),
    }


def _figure_text(figure: Mapping[str, float]) -> str:
    return (
        f"{figure['estimate']:.{DIGITS}f} [{figure['low']:.{DIGITS}f}, {figure['high']:.{DIGITS}f}]"
    )


def _selection_table(document: Mapping[str, Any]) -> list[str]:
    lines = [
        "| Point | Hinglish val macro F1 | Hinglish val accuracy | Combined val macro F1 "
        "| Combined val accuracy | Left out of training | Train run |",
        "|---|---|---|---|---|---|---|",
    ]
    chosen = {entry["point"] for entry in document["selection"]["selected"].values()}
    for point in document["selection"]["points"]:
        name = f"**{point['point']}**" if point["point"] in chosen else point["point"]
        if point["not_run"]:
            text = "not run (the probe predicted over its limit)"
            lines.append(f"| {name} | {text} | | | | | `{point['run']}` |")
            continue
        hv, cv = point["hinglish_val"], point["combined_val"]
        lines.append(
            f"| {name} | {hv['macro_f1']:.{DIGITS}f} | {hv['accuracy']:.{DIGITS}f} "
            f"| {cv['macro_f1']:.{DIGITS}f} | {cv['accuracy']:.{DIGITS}f} "
            f"| {point['left_out_of_training']} | `{point['run']}` |"
        )
    return lines


def _cell_line(model: Mapping[str, Any], name: str) -> str:
    figures = model["cells"][name]
    label = {"all": "all", **{style: style for style in STYLES}}[name]
    if figures["too_few"]:
        few = "too few to compare"
        return f"| {model['tag']} | {label} | {figures['n']} | {few} | | {few} | |"
    acc, f1 = figures["accuracy"], figures["macro_f1"]
    return (
        f"| {model['tag']} | {label} | {figures['n']} "
        f"| {acc['estimate']:.{DIGITS}f} ({figures['k']}/{figures['n']}) "
        f"| [{acc['low']:.{DIGITS}f}, {acc['high']:.{DIGITS}f}] "
        f"| {f1['estimate']:.{DIGITS}f} | [{f1['low']:.{DIGITS}f}, {f1['high']:.{DIGITS}f}] |"
    )


def _models_table(document: Mapping[str, Any]) -> list[str]:
    lines = [
        "| Model | Cell | n | Accuracy | 95% interval | Macro F1 | 95% interval |",
        "|---|---|---|---|---|---|---|",
    ]
    for tag in MODELS:
        model = document["models"][tag]
        lines += [_cell_line(model, name) for name in CELLS]
    return lines


def _guard_tables(document: Mapping[str, Any]) -> list[str]:
    lines = [
        "| Split | Items | v1 decided (opt-out, bare reply) | v2 decided (opt-out, bare reply) "
        "| `opt_out` calls stopped, v1 / v2 | `thin_reply` calls a bare reply, v1 / v2 |",
        "|---|---|---|---|---|---|",
    ]
    for split in ("test", "val"):
        g = document["guards"][split]
        v1, v2 = g["v1"]["decided"], g["v2"]["decided"]
        oo, tr = g["opt_out_scenario"], g["thin_reply_scenario"]
        lines.append(
            f"| {split} | {g['n']} | {v1[GUARD_OPT_OUT]}, {v1[GUARD_BARE_REPLY]} "
            f"| {v2[GUARD_OPT_OUT]}, {v2[GUARD_BARE_REPLY]} "
            f"| {oo['v1']['decided']} / {oo['v2']['decided']} of {oo['v2']['n']} "
            f"| {tr['v1']['decided']} / {tr['v2']['decided']} of {tr['v2']['n']} |"
        )
    return lines


def markdown(document: Mapping[str, Any]) -> str:
    lines = ["#### Selection on the Hinglish val items (the grid)", ""]
    lines += [*_selection_table(document), ""]
    lines += ["#### Test figures, overall and per style (`wts-hinglish` v0 test)", ""]
    lines += [*_models_table(document), ""]
    lines += ["#### What the v2 guards decide, against v1 (the baseline on the same items)", ""]
    lines += [*_guard_tables(document), ""]
    return "\n".join(lines)


def dumps(document: Mapping[str, Any]) -> str:
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _experiments_results() -> list[Path]:
    return [RESULTS, *(f for f in sorted((REPO / "experiments").glob("*/results")) if f != RESULTS)]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The Hinglish track's selection and figures")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="fail when the file differs")
    action.add_argument("--markdown", action="store_true", help="print the report's tables")
    action.add_argument("--selection", action="store_true", help="print the grid's selection only")
    args = parser.parse_args(argv)
    runs = load_exports(_experiments_results())
    if args.selection:
        sys.stdout.write(dumps(selection(runs)))
        return 0
    document = build(runs)
    if args.markdown:
        sys.stdout.write(markdown(document))
        return 0
    text = dumps(document)
    if args.check:
        if not OUT.is_file() or OUT.read_text(encoding="utf-8") != text:
            sys.stderr.write(f"{OUT.relative_to(REPO)} differs from the exports\n")
            return 1
        return 0
    OUT.write_text(text, encoding="utf-8")
    sys.stdout.write(f"wrote {OUT.relative_to(REPO)}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

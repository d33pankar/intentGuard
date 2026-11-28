"""H3's figures, comparisons and verdicts, from the committed run exports alone
(protocol: `experiments/h3/README.md`).

    uv run --project apps/api python experiments/h3/compare.py            # writes the file
    uv run --project apps/api python experiments/h3/compare.py --check    # fails on a difference
    uv run --project apps/api python experiments/h3/compare.py --markdown # the report's tables

It reads every run export under `experiments/h3/results/`, and those of the other
experiments (`experiments/*/results/`: H1's calibrate run, whose calibration the scores
pass through, and every look at the multichannel test split, which it counts), and writes
`experiments/h3/results/comparisons.json`:

- the selection run and the final run of the config, checked: both clean, the final run
  following the selection (`selected_by`), the protocol's model, dataset version, seed,
  band, costs, weight grid and values of C, and calibrated scores through H1's calibration
  of the model; both blocks computed again from the exported texts with
  `scoring.fusion_runs` (the selection's from its settings and calibration, its learned
  numbers its own once a refit agrees with them within the import tolerance; the test
  run's from its selection's block), as an import computes them, and equal to what the
  runs recorded; and every figure and comparison tallied again from the block's rows;
- `selection`: what val chose: `weighted`'s weights (their val loss and the grid points
  tied with them), `learned`'s fit (the train rows it fitted on by label, each C's val
  loss or refusal, the C kept and its seven numbers, or `not run` and why), and each
  method's val figures;
- `test`: per pattern (and over every pattern, `all`) and method: the rows, the cases, the
  normalized loss, the action accuracy with its interval (Wilson per pattern; over `all` a
  percentile bootstrap over cases), the false stops and false continues, the reviews and
  the UNCERTAIN cases forced to a decision;
- `comparisons`: per method other than `average`, the paired difference in loss to
  `average` with its case bootstrap interval and the verdict, read from the stored
  rounding by the protocol's rule and equal to the run's own, beside the method's action
  accuracy and UNCERTAIN cases forced. A `learned` rung that was not run has no
  comparison: its verdict is `not run`.

The same exports give the same bytes. Like every script here it imports
`intentguard.domain` and `intentguard.scoring` only (scikit-learn, lazily, for the learned
refit), runs without Django or a database, and reads no text: the exports hold keys,
labels, scores and outcomes.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from intentguard.domain.costs import RIGHT, Costs, Outcome, cost_of, is_stop_or_continue
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.labels import Label
from intentguard.scoring.fusion_cases import DIGITS
from intentguard.scoring.fusion_runs import (
    ALL,
    CASE_BOOTSTRAP,
    METHODS,
    PATTERNS,
    RESAMPLES,
    WILSON,
    Settings,
    frozen_block,
    pattern_name,
    selection_block,
    text_of,
)
from intentguard.scoring.stats import wilson_interval
from intentguard.scoring.thresholds import FALSE_CONTINUE_COST

REPO = Path(__file__).resolve().parents[2]
H3 = "experiments/h3"
RESULTS = REPO / H3 / "results"
ELSEWHERE = tuple(
    folder for folder in sorted((REPO / "experiments").glob("*/results")) if folder != RESULTS
)
OUT = RESULTS / "comparisons.json"
EXPORT_FORMAT = "intentguard.experiment-run/1"
FORMAT = "intentguard.h3-comparisons/1"
AVERAGE, WEIGHTED, LEARNED = METHODS
PATTERN_NAMES = (ALL, *(pattern_name(pattern) for pattern in PATTERNS))
FITTED = "fitted"
NOT_RUN = "not run"
VERDICT_WORDS = {
    "supported": "supported",
    "not_supported": "not supported",
    "inconclusive": "inconclusive",
}
CHANNEL_ORDER = ("call", "email", "form")

Export = Mapping[str, Any]


class ComparisonError(RuntimeError):
    """The exports do not add up to what the protocol needs."""


@dataclass(frozen=True, slots=True)
class Protocol:
    """What H3's runs must be: the config they record, its dataset version, the model and
    its scores, the seed, the band and the costs, whether the config states its `[fusion]`
    settings, and the calibrate run whose calibration the scores pass through."""

    config: str
    dataset: str
    version: str
    model: str
    model_version: str  # as a run records it
    entry_version: str | None  # as the config's entries name it (none for a built-in)
    calibrated: bool
    seed: int
    cost_ratio: float = 5.0
    review_cost: float = 0.2
    threshold: float = 0.5
    review_low: float = 0.4
    review_high: float = 0.6
    states_settings: bool = True
    calibration_run: str | None = None

    @property
    def params(self) -> PolicyParams:
        return PolicyParams(
            threshold=self.threshold, review_low=self.review_low, review_high=self.review_high
        )

    @property
    def settings(self) -> Settings:
        return Settings(
            cost_ratio=self.cost_ratio, review_cost=self.review_cost, params=self.params
        )

    @property
    def costs(self) -> Costs:
        return Costs(self.cost_ratio, FALSE_CONTINUE_COST, self.review_cost)


# H3 as `experiments/h3/README.md` pins it: the H1 model with the best val result, scored
# calibrated through its one calibration (H1's calibrate run on `wts-calls` v0 val).
PROTOCOL = Protocol(
    config=f"{H3}/multichannel-setfit.toml",
    dataset="wts-multichannel",
    version="0",
    model="h1-calls-setfit",
    model_version="minilm-i20-s2",
    entry_version="minilm-i20-s2",
    calibrated=True,
    seed=0,
    calibration_run="01a20136-eaec-73e2-9d00-8095011b1e78",
)


def load_exports(folders: Iterable[Path]) -> dict[str, Export]:
    """Every run export in `folders`, by run id; other JSON files are left alone."""
    runs: dict[str, Export] = {}
    for folder in folders:
        for path in sorted(folder.glob("*.json")):
            document = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(document, dict) or document.get("format") != EXPORT_FORMAT:
                continue
            run = document["run"]
            version = document.get("data_version") or {}
            runs[run["id"]] = {**run, "provisional": version.get("provisional")}
    return runs


def _json(value: object) -> object:
    """A computed value as its export holds it."""
    return json.loads(json.dumps(value))


def _one(found: Sequence[Export], what: str) -> Export:
    if len(found) != 1:
        raise ComparisonError(f"{what}: {len(found)} found, one expected")
    return found[0]


def _block(run: Export) -> dict[str, Any]:
    block = run["metrics"].get("fusion") if isinstance(run.get("metrics"), dict) else None
    if not isinstance(block, dict):
        raise ComparisonError(f"run {run['id']} holds no fusion block")
    return block


# ---- the runs -------------------------------------------------------------------------


def _check_config(run: Export, protocol: Protocol) -> None:
    """The config the run records is the protocol's: its seed, its model entries (val and
    test, calibrated as the protocol says) and, when the protocol says so, its stated
    `[fusion]` costs."""
    config = run["config"]
    if (config.get("kind"), config.get("seed")) != ("fusion", protocol.seed):
        msg = f"run {run['id']}: its config is not a fusion config of seed {protocol.seed}"
        raise ComparisonError(msg)
    stated = config.get("fusion")
    costs = {"cost_ratio": protocol.cost_ratio, "review_cost": protocol.review_cost}
    if stated != costs and (protocol.states_settings or stated is not None):
        raise ComparisonError(f"run {run['id']}: its config does not state the protocol's costs")
    entries = sorted(
        (entry["split"], entry["model"], entry["version"], entry["calibrated"])
        for entry in config.get("runs", [])
    )
    wanted = [
        (split, protocol.model, protocol.entry_version, protocol.calibrated)
        for split in ("test", "val")
    ]
    if entries != wanted:
        raise ComparisonError(f"run {run['id']}: its config's entries are not the protocol's")


def _check_run(run: Export, protocol: Protocol) -> None:
    """What every H3 run records: a clean fusion run of the protocol's model on the
    protocol's dataset version, with its seed and band."""
    band = {
        "threshold": protocol.threshold,
        "review_low": protocol.review_low,
        "review_high": protocol.review_high,
    }
    if (
        run["kind"] != "fusion"
        or run["dirty"] is not False
        or (run["model_name"], run["model_version"], run["prompt_style"])
        != (protocol.model, protocol.model_version, "")
        or (run["dataset"], str(run["dataset_version"])) != (protocol.dataset, protocol.version)
        or run["seed"] != protocol.seed
        or run["params"] != band
        or run["rows"]
    ):
        raise ComparisonError(
            f"run {run['id']}: not a clean fusion run of {protocol.model} "
            f"{protocol.model_version} on {protocol.dataset} v{protocol.version}, seed "
            f"{protocol.seed}, with the protocol's band"
        )
    _check_config(run, protocol)


def pair(runs: Mapping[str, Export], protocol: Protocol) -> tuple[Export, Export, list[Export]]:
    """The config's final run, the selection it follows and the config's other runs (later
    selections and reproductions, listed, never read for a figure)."""
    mine = [
        run
        for run in runs.values()
        if run["config_path"] == protocol.config and run["kind"] == "fusion"
    ]
    final = _one([run for run in mine if run["purpose"] == "final"], f"{protocol.config} on test")
    selection = runs.get(str(final["selected_by_id"]))
    if selection is None or selection["id"] not in {run["id"] for run in mine}:
        raise ComparisonError(f"{protocol.config}: the final run's selection is not committed")
    if (selection["purpose"], selection["split"], selection["selected_by_id"]) != (
        "selection",
        "val",
        None,
    ) or final["split"] != "test":
        raise ComparisonError(f"{protocol.config}: a val selection and the final run after it")
    for run in (selection, final):
        _check_run(run, protocol)
    if (selection["config_sha256"], selection["config_key"], selection["data_sha256"]) != (
        final["config_sha256"],
        final["config_key"],
        final["data_sha256"],
    ):
        raise ComparisonError(f"{protocol.config}: the two runs read other configs or data")
    if selection["provisional"] != final["provisional"]:
        raise ComparisonError(f"{protocol.config}: one dataset version is provisional or not")
    others = sorted(
        (run for run in mine if run["id"] not in (selection["id"], final["id"])),
        key=lambda run: (run["created_at"], run["id"]),
    )
    return selection, final, others


# ---- the blocks, computed again --------------------------------------------------------


def _calibration(
    runs: Mapping[str, Export], protocol: Protocol, selection: Export, final: Export
) -> dict[str, Any] | None:
    """The calibration both runs read: none for raw scores; for calibrated scores the
    same in both, and the calibrate run's that the protocol names, when it names one."""
    found: dict[str, Any] | None = _block(selection)["calibration"]
    if found != _block(final)["calibration"]:
        raise ComparisonError("the selection and the final run read other calibrations")
    kinds = {_block(selection)["score_kind"], _block(final)["score_kind"]}
    if kinds != {"calibrated" if protocol.calibrated else "raw"} or (
        (found is None) == protocol.calibrated
    ):
        raise ComparisonError("the runs' scores are not the protocol's (raw or calibrated)")
    if protocol.calibration_run is not None:
        source = runs.get(protocol.calibration_run)
        fitted = None if source is None else source["metrics"].get("calibration")
        if (
            source is None
            or source["kind"] != "calibrate"
            or (source["model_name"], source["model_version"])
            != (protocol.model, protocol.model_version)
            or not isinstance(fitted, dict)
            or {"method": fitted.get("method"), "params": fitted.get("params")} != found
        ):
            raise ComparisonError(
                f"the calibration the runs read is not calibrate run {protocol.calibration_run}'s"
            )
    return found


def _check_head(block: Mapping[str, Any], protocol: Protocol, stage: str) -> None:
    if (
        block.get("stage") != stage
        or block.get("settings") != _json(protocol.settings.as_dict())
        or block.get("seed") != protocol.seed
        or block.get("resamples") != RESAMPLES
    ):
        raise ComparisonError(
            f"the {stage} block was not computed with the protocol's settings, seed "
            f"{protocol.seed} and {RESAMPLES:,} resamples"
        )


def check_blocks(
    selection: Export, final: Export, protocol: Protocol, calibration: Mapping[str, Any] | None
) -> None:
    """Both blocks follow from their texts, as an import computes them."""
    chosen, frozen = _block(selection), _block(final)
    _check_head(chosen, protocol, "selection")
    _check_head(frozen, protocol, "test")
    try:
        texts = [text_of(text) for text in chosen["texts"]]
        again = selection_block(
            texts,
            protocol.settings,
            calibration,
            seed=protocol.seed,
            run_id=str(selection["id"]),
            recorded=chosen,
        )
        tested = [text_of(text) for text in frozen["texts"]]
        frozen_again = frozen_block(
            tested,
            protocol.settings,
            calibration,
            chosen,
            seed=protocol.seed,
            selection_run_id=str(selection["id"]),
        )
    except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
        raise ComparisonError(f"a block cannot be computed again ({exc})") from None
    if _json(again) != chosen:
        raise ComparisonError(f"run {selection['id']}: its block does not follow from its texts")
    if _json(frozen_again) != frozen:
        raise ComparisonError(f"run {final['id']}: its block does not follow from its texts")
    if {text.split for text in texts} != {"train", "val"} or {t.split for t in tested} != {"test"}:
        raise ComparisonError("the selection read train and val, the final run test")


# ---- every figure tallied again from the rows ------------------------------------------


def _mine(rows: Sequence[Mapping[str, Any]], method: str, pattern: str) -> list[Mapping[str, Any]]:
    return [
        row
        for row in rows
        if row["method"] == method and (pattern == ALL or row["pattern"] == pattern)
    ]


def _cost(row: Mapping[str, Any], costs: Costs) -> Fraction:
    return cost_of(Label(row["case_label"]), Outcome(row["outcome"]), costs)


def _judged(row: Mapping[str, Any]) -> bool:
    return is_stop_or_continue(Label(row["case_label"]))


def _counts(rows: Sequence[Mapping[str, Any]], pattern: str, costs: Costs) -> dict[str, object]:
    """A figure's counts and loss as the rows give them."""
    judged = [row for row in rows if _judged(row)]
    uncertain = [row for row in rows if not _judged(row)]
    loss = sum((_cost(row, costs) for row in judged), Fraction(0))
    outcomes = [(row["case_label"], row["outcome"]) for row in judged]
    return {
        "n": len(rows),
        "cases": len({row["case"] for row in rows}),
        "stop_or_continue": len(judged),
        "loss": round(float(loss / len(judged)), DIGITS) if judged else None,
        "false_stop": outcomes.count((Label.INTERESTED, Outcome.STOP)),
        "false_continue": outcomes.count((Label.DISENGAGED, Outcome.CONTINUE)),
        "review": sum(1 for row in rows if row["outcome"] == Outcome.REVIEW),
        "uncertain": {
            "n": len(uncertain),
            "forced": sum(1 for row in uncertain if row["outcome"] != Outcome.REVIEW),
            "review": sum(1 for row in uncertain if row["outcome"] == Outcome.REVIEW),
        },
        "interval": CASE_BOOTSTRAP if pattern == ALL else WILSON,
    }


def _same_accuracy(
    figure: Mapping[str, Any], rows: Sequence[Mapping[str, Any]], protocol: Protocol
) -> bool:
    """A pattern's Wilson interval is its rows' own; over every pattern the point is the
    right rows over the rows, its bootstrap drawn over the cases with the run's seed (its
    bounds follow from the block computed again)."""
    accuracy = figure["accuracy"]
    if not rows:
        return accuracy is None
    right = sum(1 for row in rows if row["right"])
    if figure["pattern"] != ALL:
        return bool(accuracy == wilson_interval(right, len(rows)).as_dict(DIGITS))
    point = round(right / len(rows), DIGITS)
    return (
        accuracy["estimate"],
        accuracy["n"],
        accuracy["seed"],
        accuracy["resamples"],
        accuracy["method"],
    ) == (
        point,
        len({row["case"] for row in rows}),
        protocol.seed,
        RESAMPLES,
        "percentile_bootstrap",
    )


def _check_rows(block: Mapping[str, Any], methods: Sequence[str], protocol: Protocol) -> None:
    """Each row's `right` is the action its case's label calls for, and every figure's
    counts, loss and accuracy are the rows' own."""
    rows = block["rows"]
    if any(row["right"] != (row["outcome"] == RIGHT[Label(row["case_label"])]) for row in rows):
        raise ComparisonError("a row's `right` is not the action its case's label calls for")
    figures = {(figure["method"], figure["pattern"]): figure for figure in block["figures"]}
    if set(figures) != {(method, pattern) for method in methods for pattern in PATTERN_NAMES}:
        raise ComparisonError("the block holds a figure per method and pattern")
    for (method, pattern), figure in figures.items():
        mine = _mine(rows, method, pattern)
        counts = _counts(mine, pattern, protocol.costs)
        if {key: figure[key] for key in counts} != counts or not _same_accuracy(
            figure, mine, protocol
        ):
            raise ComparisonError(f"the {method} figure on {pattern} is not its rows' tally")


def _case_costs(
    rows: Sequence[Mapping[str, Any]], method: str, costs: Costs
) -> dict[str, Fraction]:
    """Each stop-or-continue case's total cost over its patterns under `method`."""
    found: dict[str, Fraction] = {}
    for row in rows:
        if row["method"] == method and _judged(row):
            found[row["case"]] = found.get(row["case"], Fraction(0)) + _cost(row, costs)
    return found


def _check_comparison_rows(block: Mapping[str, Any], method: str, costs: Costs) -> None:
    """The paired difference's point estimate and its case count, from the rows: each
    case's cost under `method` minus its cost under `average`, over its patterns, summed
    and divided by the stop-or-continue rows."""
    rows = block["rows"]
    mine, base = _case_costs(rows, method, costs), _case_costs(rows, AVERAGE, costs)
    judged = sum(1 for row in rows if row["method"] == AVERAGE and _judged(row))
    if sorted(mine) != sorted(base) or not judged:
        raise ComparisonError(f"`{method}` and `average` decided other cases")
    total = sum((mine[case] - base[case] for case in base), Fraction(0))
    estimate = round(float(total / judged), DIGITS)
    compared = _comparison(block, method)
    if (compared["difference"]["estimate"], compared["cases"]) != (estimate, len(base)):
        raise ComparisonError(f"the {method} comparison is not its rows' paired difference")


# ---- the report's document -------------------------------------------------------------


def _comparison(block: Mapping[str, Any], method: str) -> Mapping[str, Any]:
    found = [item for item in block["comparisons"] if item["method"] == method]
    item = _one(found, f"the {method} comparison")
    if item["against"] != AVERAGE:
        raise ComparisonError("a comparison is with `average`")
    return item


def rule(difference: Mapping[str, Any]) -> str:
    """The protocol's verdict rule, read from the difference as stored (four places): a
    bound stored as 0.0 does not exclude zero."""
    if difference["estimate"] < 0 and difference["high"] < 0:
        return "supported"
    if difference["estimate"] > 0 and difference["low"] > 0:
        return "not_supported"
    return "inconclusive"


def _interval(figure: Mapping[str, Any]) -> dict[str, object]:
    return {key: figure[key] for key in ("estimate", "low", "high")}


def _figure(figure: Mapping[str, Any]) -> dict[str, object]:
    accuracy = figure["accuracy"]
    return {
        "method": figure["method"],
        "pattern": figure["pattern"],
        "rows": figure["n"],
        "cases": figure["cases"],
        "stop_or_continue": figure["stop_or_continue"],
        "loss": figure["loss"],
        "accuracy": None if accuracy is None else _interval(accuracy),
        "interval": figure["interval"],
        "false_stop": figure["false_stop"],
        "false_continue": figure["false_continue"],
        "review": figure["review"],
        "uncertain": dict(figure["uncertain"]),
    }


def _figures(block: Mapping[str, Any], methods: Sequence[str]) -> list[dict[str, object]]:
    """Per pattern (`all` first), each method's figure."""
    by_key = {(figure["method"], figure["pattern"]): figure for figure in block["figures"]}
    return [_figure(by_key[(method, pattern)]) for pattern in PATTERN_NAMES for method in methods]


def _learned(choice: Mapping[str, Any]) -> dict[str, object]:
    candidates = [
        {
            "C": entry["C"],
            "status": entry["status"],
            "val_loss": entry.get("loss"),
            "reason": entry.get("reason", ""),
            "numbers": entry.get("learned"),
        }
        for entry in choice.get("candidates", [])
    ]
    if choice["status"] != FITTED:
        return {
            "status": NOT_RUN,
            "reason": choice.get("reason", ""),
            "fit_rows": dict(choice.get("fit_rows", {})),
            "candidates": candidates,
        }
    return {
        "status": FITTED,
        "C": choice["C"],
        "numbers": choice["learned"],
        "val_loss": choice["loss"],
        "fit_rows": dict(choice["fit_rows"]),
        "candidates": candidates,
    }


def _selection(block: Mapping[str, Any], methods: Sequence[str]) -> dict[str, object]:
    weighted = block["choices"]["weighted"]
    return {
        "weighted": {
            "weights": dict(weighted["weights"]),
            "val_loss": weighted["loss"],
            "tied": weighted["tied"],
            "candidates": weighted["candidates"],
        },
        "learned": _learned(block["choices"]["learned"]),
        "val": _figures(block, methods),
    }


def _comparisons(block: Mapping[str, Any], methods: Sequence[str]) -> list[dict[str, object]]:
    """Per method other than `average`, its paired difference and verdict, beside its
    loss, its action accuracy and the UNCERTAIN cases it forced, over every pattern."""
    overall = {figure["method"]: figure for figure in block["figures"] if figure["pattern"] == ALL}
    found = []
    for method in methods[1:]:
        item = _comparison(block, method)
        expected = rule(item["difference"])
        if item["verdict"] != expected:
            raise ComparisonError(f"a stored verdict ({item['verdict']}) is not the rule's")
        found.append(
            {
                "method": method,
                "cases": item["cases"],
                "difference": _interval(item["difference"]),
                "verdict": VERDICT_WORDS[expected],
                "loss": overall[method]["loss"],
                "accuracy": _interval(overall[method]["accuracy"]),
                "uncertain": dict(overall[method]["uncertain"]),
            }
        )
    if [item["method"] for item in block["comparisons"]] != list(methods[1:]):
        raise ComparisonError("the final run compares every method but `average`, and no other")
    return found


def _test_looks(runs: Mapping[str, Export], protocol: Protocol) -> int:
    """Every committed run that read the dataset version's test split (a floor: a read
    with no committed export is not counted)."""
    return sum(
        1
        for run in runs.values()
        if run["split"] == "test"
        and (run["dataset"], str(run["dataset_version"])) == (protocol.dataset, protocol.version)
    )


def build(runs: Mapping[str, Export], protocol: Protocol = PROTOCOL) -> dict[str, object]:
    selection, final, others = pair(runs, protocol)
    calibration = _calibration(runs, protocol, selection, final)
    check_blocks(selection, final, protocol, calibration)
    chosen, frozen = _block(selection), _block(final)
    fitted = chosen["choices"]["learned"]["status"] == FITTED
    methods = METHODS if fitted else (AVERAGE, WEIGHTED)
    for block in (chosen, frozen):
        _check_rows(block, methods, protocol)
    for method in methods[1:]:
        _check_comparison_rows(frozen, method, protocol.costs)
    comparisons = _comparisons(frozen, methods)
    verdicts = {item["method"]: item["verdict"] for item in comparisons}
    return {
        "format": FORMAT,
        "protocol": f"{H3}/README.md",
        "config": protocol.config,
        "dataset": protocol.dataset,
        "version": protocol.version,
        "provisional": bool(final["provisional"]),
        "model": {
            "name": protocol.model,
            "version": protocol.model_version,
            "score_kind": frozen["score_kind"],
            "calibration": calibration,
            "calibration_run": protocol.calibration_run,
        },
        "settings": frozen["settings"],
        "costs": frozen["costs"],
        "seed": frozen["seed"],
        "resamples": frozen["resamples"],
        "selection_run": selection["id"],
        "final_run": final["id"],
        "commits": {"selection": selection["commit"], "final": final["commit"]},
        "other_runs": [
            {"id": run["id"], "purpose": run["purpose"], "reproduced": run["reproduced"]}
            for run in others
        ],
        "test_looks": _test_looks(runs, protocol),
        "counts": {**chosen["counts"], **frozen["counts"]},
        "selection": _selection(chosen, methods),
        "test": _figures(frozen, methods),
        "comparisons": comparisons,
        "verdicts": {
            WEIGHTED: verdicts[WEIGHTED],
            LEARNED: verdicts.get(LEARNED, NOT_RUN),
        },
    }


def dumps(document: Mapping[str, object]) -> str:
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


# ---- the report's tables, rendered from the document alone -----------------------------


def _f(value: float | None) -> str:
    return "" if value is None else f"{value:.4f}"


def _ci(figure: Mapping[str, Any] | None) -> str:
    if figure is None:
        return ""
    return f"{_f(figure['estimate'])} [{_f(figure['low'])}, {_f(figure['high'])}]"


def _table(head: Sequence[str], rows: Iterable[Sequence[str]]) -> list[str]:
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    return lines


def _mark(document: Mapping[str, Any]) -> str:
    return " (provisional)" if document["provisional"] else ""


def _title(document: Mapping[str, Any]) -> str:
    mark = ", **provisional**" if document["provisional"] else ""
    return f"`{document['dataset']}` v{document['version']}{mark}"


def _labels(counts: Mapping[str, int]) -> str:
    order = ("INTERESTED", "UNCERTAIN", "DISENGAGED")
    return ", ".join(f"{counts.get(label, 0)} {label}" for label in order)


def _counts_line(document: Mapping[str, Any]) -> str:
    counts = document["counts"]
    parts = [
        f"{split} {counts[split]['cases']} cases ({_labels(counts[split]['case_label'])})"
        for split in ("train", "val", "test")
        if split in counts
    ]
    test = next(f for f in document["test"] if f["pattern"] == ALL)
    val = next(f for f in document["selection"]["val"] if f["pattern"] == ALL)
    looks = document["test_looks"]
    times = "once" if looks == 1 else f"{looks} times"
    return (
        f"Cases: {'; '.join(parts)}. Each case is decided under its "
        f"{len(PATTERN_NAMES) - 1} patterns: val holds {val['rows']} rows "
        f"({val['stop_or_continue']} of them stop-or-continue), test {test['rows']} rows "
        f"({test['stop_or_continue']} stop-or-continue). The committed runs read its test "
        f"split {times} (a floor: a read with no committed export is not counted)."
    )


def _weights(weights: Mapping[str, float]) -> str:
    return ", ".join(f"{channel} {weights[channel]:g}" for channel in CHANNEL_ORDER)


def _six(value: float) -> str:
    """A learned number at the six places it is fitted to (`fusion_fit.PARAM_DIGITS`)."""
    return f"{value:.6f}"


def _numbers(numbers: Mapping[str, Any] | None) -> tuple[str, str, str]:
    if numbers is None:
        return "", "", ""
    score = ", ".join(_six(numbers["score"][c]) for c in CHANNEL_ORDER)
    presence = ", ".join(_six(numbers["presence"][c]) for c in CHANNEL_ORDER)
    return _six(numbers["intercept"]), score, presence


def _choice_rows(document: Mapping[str, Any]) -> list[list[str]]:
    selection = document["selection"]
    weighted, learned = selection["weighted"], selection["learned"]
    val = {f["method"]: f for f in selection["val"] if f["pattern"] == ALL}
    rows = [
        ["`average`", "no parameter", _f(val[AVERAGE]["loss"]), ""],
        [
            "`weighted`",
            _weights(weighted["weights"]),
            _f(weighted["val_loss"]),
            f"the least val loss of {weighted['candidates']} grid points; "
            f"{weighted['tied']} at that loss, the choice included",
        ],
    ]
    fit_rows = _labels(learned["fit_rows"])
    if learned["status"] == FITTED:
        rows.append(
            [
                "`learned`",
                f"C = {learned['C']:g}",
                _f(learned["val_loss"]),
                f"the least val loss of {len(learned['candidates'])} values of C; fitted on "
                f"{sum(learned['fit_rows'].values())} train rows ({fit_rows})",
            ]
        )
    else:
        rows.append(["`learned`", "**not run**", "", f"{learned['reason']} ({fit_rows})"])
    return rows


def _candidate_rows(document: Mapping[str, Any]) -> list[list[str]]:
    rows = []
    for entry in document["selection"]["learned"]["candidates"]:
        intercept, score, presence = _numbers(entry["numbers"])
        status = entry["status"] if entry["status"] == FITTED else f"refused: {entry['reason']}"
        rows.append([f"{entry['C']:g}", status, _f(entry["val_loss"]), intercept, score, presence])
    return rows


FIGURE_HEAD = (
    "Pattern",
    "Method",
    "Rows (stop-or-continue)",
    "Normalized loss",
    "Action accuracy [95%]",
    "False stops",
    "False continues",
    "Reviews",
    "UNCERTAIN forced",
)


def _figure_rows(figures: Sequence[Mapping[str, Any]]) -> list[list[str]]:
    return [
        [
            f"`{figure['pattern']}`",
            f"`{figure['method']}`",
            f"{figure['rows']} ({figure['stop_or_continue']})",
            _f(figure["loss"]),
            _ci(figure["accuracy"]),
            str(figure["false_stop"]),
            str(figure["false_continue"]),
            str(figure["review"]),
            f"{figure['uncertain']['forced']}/{figure['uncertain']['n']}",
        ]
        for figure in figures
    ]


VERDICT_HEAD = (
    "Method",
    "Test loss, every pattern",
    "Minus `average`'s [95%]",
    "Cases compared",
    "Action accuracy, every pattern [95%]",
    "UNCERTAIN forced",
    "Verdict",
)


def _verdict_rows(document: Mapping[str, Any]) -> list[list[str]]:
    mark = _mark(document)
    average = next(f for f in document["test"] if (f["pattern"], f["method"]) == (ALL, AVERAGE))
    rows = [
        [
            "`average`",
            _f(average["loss"]),
            "",
            "",
            _ci(average["accuracy"]),
            f"{average['uncertain']['forced']}/{average['uncertain']['n']}",
            "",
        ]
    ]
    for item in document["comparisons"]:
        rows.append(
            [
                f"`{item['method']}`",
                _f(item["loss"]),
                _ci(item["difference"]),
                str(item["cases"]),
                _ci(item["accuracy"]),
                f"{item['uncertain']['forced']}/{item['uncertain']['n']}",
                f"**{item['verdict']}**{mark}",
            ]
        )
    if document["verdicts"][LEARNED] == NOT_RUN:
        rows.append(["`learned`", "", "", "", "", "", f"**{NOT_RUN}**"])
    return rows


def _runs_part(document: Mapping[str, Any]) -> str:
    """The cases, the two runs and their commit, and what the scores and costs were."""
    model = document["model"]
    costs = document["costs"]
    band = document["settings"]["band"]
    calibration = (
        f"calibrated (its {model['calibration']['method']} calibration, calibrate run "
        f"`{model['calibration_run']}`)"
        if model["calibration"] is not None and model["calibration_run"]
        else model["score_kind"]
    )
    lines = [_counts_line(document), ""]
    lines += _table(
        ("Run", "Id", "Commit"),
        [
            [
                "Selection (train and val)",
                f"`{document['selection_run']}`",
                f"`{document['commits']['selection']}`",
            ],
            ["Final (test)", f"`{document['final_run']}`", f"`{document['commits']['final']}`"],
            *(
                [f"Later: {run['purpose']} (reproduced: {run['reproduced']})", f"`{run['id']}`", ""]
                for run in document["other_runs"]
            ),
        ],
    )
    lines += [
        "",
        f"Scores: `{model['name']}` {model['version']}, {calibration}. Costs (assumptions): "
        f"a false stop {costs['false_stop']:g}, a false continue {costs['false_continue']:g}, "
        f"a review {costs['review']:g}. Band: threshold {band['threshold']:g}, review band "
        f"[{band['review_low']:g}, {band['review_high']:g}). Intervals are 95%; every figure "
        "is shown as its run stores it, at four places.",
    ]
    return "\n".join(lines)


def _selection_part(document: Mapping[str, Any]) -> str:
    """What the selection chose, `learned`'s fits, and each method's val figures."""
    mark = _mark(document)
    lines = [f"What the selection chose on val{mark}:", ""]
    lines += _table(("Method", "Chosen", "Val loss", "How"), _choice_rows(document))
    if document["selection"]["learned"]["candidates"]:
        lines += ["", f"`learned`'s fits, one per value of C{mark}:", ""]
        lines += _table(
            (
                "C",
                "Status",
                "Val loss",
                "Intercept",
                "Score: call, email, form",
                "Presence: call, email, form",
            ),
            _candidate_rows(document),
        )
    val = [f for f in document["selection"]["val"] if f["pattern"] == ALL]
    lines += [
        "",
        f"Val, every pattern: the selection's own figures, in-sample for its choices{mark}:",
        "",
    ]
    lines += _table(FIGURE_HEAD, _figure_rows(val))
    return "\n".join(lines)


def _test_part(document: Mapping[str, Any]) -> str:
    """The test figures, per pattern and method."""
    lines = [
        f"Test, per pattern and method{_mark(document)}. Action accuracy: Wilson per pattern; "
        f"over every pattern (`all`) a percentile bootstrap over cases "
        f"({document['resamples']:,} resamples, seed {document['seed']}), a case's patterns "
        "drawn together:",
        "",
    ]
    lines += _table(FIGURE_HEAD, _figure_rows(document["test"]))
    return "\n".join(lines)


def _verdicts_part(document: Mapping[str, Any]) -> str:
    """The paired differences and verdicts, beside the accuracy and UNCERTAIN forced."""
    lines = [
        f"The verdicts{_mark(document)}: the paired difference in normalized loss to `average` "
        "over the stop-or-continue cases' patterns, a percentile bootstrap over cases, beside "
        "each method's action accuracy and the UNCERTAIN cases it forced, which the loss does "
        "not see:",
        "",
    ]
    lines += _table(VERDICT_HEAD, _verdict_rows(document))
    return "\n".join(lines)


def parts(document: Mapping[str, Any]) -> dict[str, str]:
    """The report's tables in their order, by name: the README's result sections take
    `runs` and `test` (Final), `selection` (Selection) and `verdicts` (Verdicts)."""
    return {
        "runs": _runs_part(document),
        "selection": _selection_part(document),
        "test": _test_part(document),
        "verdicts": _verdicts_part(document),
    }


def markdown(document: Mapping[str, Any]) -> str:
    """The report's tables under the dataset's heading, as `--markdown` prints them."""
    return "\n\n".join([f"### {_title(document)}", *parts(document).values()]) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="H3's comparisons, from the run exports")
    parser.add_argument("--check", action="store_true", help="fail when the file differs")
    parser.add_argument("--markdown", action="store_true", help="print the report's tables")
    options = parser.parse_args(argv)
    try:
        document = build(load_exports((RESULTS, *ELSEWHERE)))
    except ComparisonError as exc:
        sys.stderr.write(f"{exc}\n")
        return 2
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

"""H2's figures, comparisons and verdicts, from the committed run exports alone
(protocol: `experiments/h2/README.md`).

    uv run --project apps/api python experiments/h2/compare.py            # writes the file
    uv run --project apps/api python experiments/h2/compare.py --check    # fails on a difference
    uv run --project apps/api python experiments/h2/compare.py --markdown # the report's tables

It reads every run export under `experiments/h2/results/`, and those of the other
experiments (`experiments/*/results/`: the H1 val runs the selections read, the H1 test
runs of the same models, and every look at a test split, which it counts), and writes
`experiments/h2/results/comparisons.json`. Per dataset and model:

- the selection run and the final run of its config, checked: the selection reads the
  model's H1 val run (`source_run_id`), on calibrated scores, with the protocol's pinned
  settings; the final run follows it (`selected_by`); and both blocks are computed again
  from the exported rows with `scoring.thresholds` (a selection's from its settings and
  calibration, a test run's from its selection's block), as an import computes them, and
  must equal what the run recorded;
- `primary`: per cost ratio, the two-way thresholds chosen for expected loss and for
  accuracy, with the val loss each reached and the candidates tied with it, and on test
  their loss, false stops, false continues, gold-UNCERTAIN items forced, and the paired
  difference in loss with its interval and verdict, as the run records them;
- `extension`: the same for the three-way bands, per cost ratio and review cost, with the
  review rate and the gold-UNCERTAIN items each band forced and reviewed;
- `analytic`: the analytic threshold's test figures and its paired difference with the
  accuracy-chosen threshold (a comparison only: no verdict), and how many model-judged
  test items sit exactly on it (the engine continues a score at or over a threshold);
- whether the final run's rows equal H1's test run of the same model, item for item.

The same exports give the same bytes (`tests/unit/test_thesis_numbers_h2.py` holds the
file and the report's tables to them). Like every script here it imports
`intentguard.scoring` only, runs without Django or a database, and reads no text: the
exports hold ids, labels and scores.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from intentguard.domain.costs import is_stop_or_continue
from intentguard.scoring.benchmark import Row
from intentguard.scoring.thresholds import frozen_block, items_of, selection_block, settings_of

REPO = Path(__file__).resolve().parents[2]
H2 = "experiments/h2"
RESULTS = REPO / H2 / "results"
ELSEWHERE = tuple(
    folder for folder in sorted((REPO / "experiments").glob("*/results")) if folder != RESULTS
)
OUT = RESULTS / "comparisons.json"
EXPORT_FORMAT = "intentguard.experiment-run/1"
FORMAT = "intentguard.h2-comparisons/1"
COST_RATIOS = [1.0, 2.0, 5.0, 10.0]
REVIEW_COSTS = [0.1, 0.2, 0.5]
SETTINGS: dict[str, list[Any]] = {
    "cost_ratios": COST_RATIOS,
    "review_costs": REVIEW_COSTS,
    "objectives": ["expected_loss", "accuracy"],
}
SEED = 0
RESAMPLES = 2000
LOSS, ACCURACY = "expected_loss", "accuracy"
TWO_WAY, THREE_WAY, ANALYTIC = "two_way", "three_way", "analytic"
VERDICT_WORDS = {
    "supported": "supported",
    "not_supported": "not supported",
    "inconclusive": "inconclusive",
}
# The two analyses, in the report's order: the dataset, its tag in config names, and its
# version as an export records it.
DATASETS = (("wts-synthetic", "synthetic", "1"), ("wts-calls", "calls", "0"))
# The models, in the report's order: the report's key and the tag in config names.
MODELS = (
    ("baseline", "baseline"),
    ("zeroshot/direct", "zeroshot-direct"),
    ("tfidf", "tfidf"),
    ("setfit", "setfit"),
)
BLOCK_ONLY = ("source_run_id", "source_config_key")  # what the experiments slice adds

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
            runs[run["id"]] = {**run, "provisional": document["data_version"]["provisional"]}
    return runs


def _rows(run: Export) -> list[Row]:
    return [Row(**{"style": "", **row}) for row in run["rows"]]


def _block(run: Export) -> dict[str, Any]:
    block = run["metrics"].get("threshold")
    if not isinstance(block, dict):
        raise ComparisonError(f"run {run['id']} holds no threshold block")
    return block


def _one(found: Sequence[Export], what: str) -> Export:
    if len(found) != 1:
        raise ComparisonError(f"{what}: {len(found)} run(s) found, one expected")
    return found[0]


def _json(value: object) -> object:
    """A computed block as its export holds it."""
    return json.loads(json.dumps(value))


def _check_blocks(selection: Export, test: Export, source: Export) -> None:
    """Both blocks follow from the exported rows, as an import computes them."""
    chosen, frozen = _block(selection), _block(test)
    if (
        chosen["settings"] != SETTINGS
        or settings_of(selection["config"]["thresholds"]).as_dict() != SETTINGS
    ):
        raise ComparisonError(f"run {selection['id']} did not choose with the pinned settings")
    if (
        chosen["score_kind"] != "calibrated"
        or chosen["seed"] != SEED
        or chosen["resamples"] != RESAMPLES
    ):
        raise ComparisonError(f"run {selection['id']} is not calibrated, seed 0, 2,000 resamples")
    if [row["id"] for row in selection["rows"]] != [row["id"] for row in source["rows"]] or (
        selection["rows"] != source["rows"]
    ):
        raise ComparisonError(f"run {selection['id']}: its rows are not its source's")
    again = selection_block(
        _rows(selection),
        settings_of(chosen["settings"]),
        chosen["calibration"],
        seed=selection["seed"],
    )
    if _json(again) != {key: value for key, value in chosen.items() if key not in BLOCK_ONLY}:
        raise ComparisonError(f"run {selection['id']}: its block does not follow from its rows")
    again = frozen_block(_rows(test), chosen, seed=test["seed"])
    if _json(again) != {key: value for key, value in frozen.items() if key not in BLOCK_ONLY}:
        raise ComparisonError(f"run {test['id']}: its block does not follow from its rows")


def _identity(choice: Mapping[str, Any]) -> tuple[str, float, float, str | None]:
    return (choice["policy"], choice["cost_ratio"], choice["costs"]["review"], choice["objective"])


def _rate(figure: Mapping[str, Any], k: int) -> dict[str, object]:
    return {
        "k": k,
        "n": figure["n"],
        "estimate": figure["estimate"],
        "low": figure["low"],
        "high": figure["high"],
    }


def _interval(figure: Mapping[str, Any]) -> dict[str, float]:
    return {key: figure[key] for key in ("estimate", "low", "high")}


def _summary(chosen: Mapping[str, Any], scored: Mapping[str, Any]) -> dict[str, object]:
    """A choice as the report cites it: what val chose (and its val loss, the candidates
    tied with it) and what it did on test."""
    figures = scored["figures"]
    return {
        "threshold": chosen["threshold"],
        "review_low": chosen["review_low"],
        "review_high": chosen["review_high"],
        "val_loss": chosen["figures"]["loss"]["estimate"],
        "tied": chosen["tied"],
        "test_loss": _interval(figures["loss"]),
        "false_stop": _rate(figures["false_stop_rate"], figures["false_stop"]),
        "false_continue": _rate(figures["false_continue_rate"], figures["false_continue"]),
        "review": _rate(figures["review_rate"], figures["review"]),
        "uncertain": dict(figures["uncertain"]),
    }


def _comparison(
    test_block: Mapping[str, Any], policy: str, ratio: float, review: float, by: str
) -> Mapping[str, Any]:
    found = [
        item
        for item in test_block["comparisons"]
        if (item["policy"], item["cost_ratio"], item["review_cost"], item["chosen_by"])
        == (policy, ratio, review, by)
    ]
    item = _one(found, f"the {policy} {ratio}:1 {by} comparison")
    if item["against"] != ACCURACY:
        raise ComparisonError("a comparison is with the accuracy-chosen policy")
    return item


def _verdict(item: Mapping[str, Any]) -> str:
    """The protocol's rule on the difference as stored; it must be the run's own."""
    difference = item["difference"]
    if difference["estimate"] < 0 and difference["high"] < 0:
        expected = "supported"
    elif difference["estimate"] > 0 and difference["low"] > 0:
        expected = "not_supported"
    else:
        expected = "inconclusive"
    if item["verdict"] != expected:
        raise ComparisonError(f"a stored verdict ({item['verdict']}) is not the rule's")
    return VERDICT_WORDS[expected]


def _guards(block: Mapping[str, Any]) -> dict[str, int]:
    """What the guards decided, the same under every choice of the block."""
    found = {
        json.dumps(choice["figures"]["guard_decided"], sort_keys=True)
        for choice in block["choices"]
    }
    if len(found) != 1:
        raise ComparisonError("the guards' decisions differ between policies")
    guards: dict[str, int] = json.loads(found.pop())
    return guards


def _on_threshold(test: Export, threshold: float) -> int:
    """The model-judged stop-or-continue test items whose score, as the block reads it
    (calibrated), equals `threshold`: the engine continues a score at or over the
    threshold, so these items turn on that convention."""
    items = items_of(_rows(test), _block(test)["calibration"])
    return sum(
        1
        for item in items
        if is_stop_or_continue(item.gold) and not item.guarded and item.score == threshold
    )


def _policies(selection: Export, test: Export) -> dict[str, list[dict[str, object]]]:
    chosen = {_identity(choice): choice for choice in _block(selection)["choices"]}
    scored = {_identity(choice): choice for choice in _block(test)["choices"]}
    if chosen.keys() != scored.keys():
        raise ComparisonError(f"run {test['id']} did not score every choice of its selection")
    frozen = _block(test)

    def pair(policy: str, ratio: float, review: float) -> dict[str, object]:
        item = _comparison(frozen, policy, ratio, review, LOSS)
        return {
            "cost_ratio": ratio,
            "review_cost": review,
            LOSS: _summary(
                chosen[(policy, ratio, review, LOSS)], scored[(policy, ratio, review, LOSS)]
            ),
            ACCURACY: _summary(
                chosen[(policy, ratio, review, ACCURACY)], scored[(policy, ratio, review, ACCURACY)]
            ),
            "difference": _interval(item["difference"]),
            "verdict": _verdict(item),
        }

    ratios, reviews = COST_RATIOS, REVIEW_COSTS
    analytic = []
    for ratio in ratios:
        item = _comparison(frozen, TWO_WAY, ratio, 0.0, ANALYTIC)
        key = (ANALYTIC, ratio, 0.0, None)
        analytic.append(
            {
                "cost_ratio": ratio,
                ANALYTIC: _summary(chosen[key], scored[key]),
                "difference": _interval(item["difference"]),
                "on_threshold": _on_threshold(test, chosen[key]["threshold"]),
            }
        )
    return {
        "primary": [pair(TWO_WAY, ratio, 0.0) for ratio in ratios],
        "extension": [pair(THREE_WAY, ratio, review) for ratio in ratios for review in reviews],
        "analytic": analytic,
    }


def _h1_test_run(runs: Mapping[str, Export], test: Export) -> Export:
    """H1's test run of the same model on the same split (a final run, or a
    reproduction where the test items had their first look in Phase 1)."""
    return _one(
        [
            run
            for run in runs.values()
            if str(run["config_path"]).startswith("experiments/h1/")
            and run["kind"] == "eval"
            and run["split"] == "test"
            and (run["dataset"], run["dataset_version"])
            == (test["dataset"], test["dataset_version"])
            and (run["model_name"], run["model_version"], run["prompt_style"])
            == (test["model_name"], test["model_version"], test["prompt_style"])
        ],
        f"H1's test run of {test['model_name']}",
    )


def _scored(run: Export) -> list[tuple[object, ...]]:
    return sorted(
        (row["id"], row["expected"], row["predicted"], row["score"], row["guard"])
        for row in run["rows"]
    )


def model(
    runs: Mapping[str, Export], dataset: str, tag: str, key: str, slug: str
) -> dict[str, Any]:
    config = f"{H2}/{tag}-{slug}.toml"
    mine = [run for run in runs.values() if run["config_path"] == config]
    selection = _one([r for r in mine if r["split"] == "val"], f"{config} on val")
    test = _one([r for r in mine if r["split"] == "test"], f"{config} on test")
    if (
        (selection["purpose"], test["purpose"], test["selected_by_id"])
        != (
            "selection",
            "final",
            selection["id"],
        )
        or selection["dirty"]
        or test["dirty"]
    ):
        raise ComparisonError(f"{config}: a clean selection and the final run that follows it")
    source = runs.get(str(_block(selection)["source_run_id"]))
    if source is None or (source["kind"], source["split"], source["dataset"]) != (
        "eval",
        "val",
        dataset,
    ):
        raise ComparisonError(f"{config}: its source is not a committed eval val run")
    _check_blocks(selection, test, source)
    earlier = _h1_test_run(runs, test)
    return {
        "key": key,
        "model": test["model_name"],
        "version": test["model_version"],
        "prompt_style": test["prompt_style"],
        "selection_run": selection["id"],
        "test_run": test["id"],
        "source_run": source["id"],
        "h1_test_run": earlier["id"],
        "same_rows_as_h1": _scored(earlier) == _scored(test),
        "candidates": _block(selection)["candidates"]["thresholds"],
        "guard_decided": _guards(_block(test)),
        **_policies(selection, test),
        "val_counts": _block(selection)["counts"],
        "test_counts": _block(test)["counts"],
    }


def _test_looks(runs: Mapping[str, Export], dataset: str, version: str) -> int:
    """Every committed run that read the dataset version's test split (a floor: a read
    with no committed export is not counted)."""
    return sum(
        1
        for run in runs.values()
        if run["split"] == "test"
        and (run["dataset"], str(run["dataset_version"])) == (dataset, version)
    )


def _tally(models: Sequence[Mapping[str, Any]], part: str, *, skip_even: bool) -> dict[str, int]:
    counts = Counter(
        item["verdict"]
        for result in models
        for item in result[part]
        if not (skip_even and item["cost_ratio"] == 1.0)
    )
    return {word: counts.get(word, 0) for word in VERDICT_WORDS.values()}


def analysis(runs: Mapping[str, Export], dataset: str, tag: str, version: str) -> dict[str, Any]:
    models = [model(runs, dataset, tag, key, slug) for key, slug in MODELS]
    val, test = models[0].pop("val_counts"), models[0].pop("test_counts")
    for result in models[1:]:
        if (result.pop("val_counts"), result.pop("test_counts")) != (val, test):
            raise ComparisonError(f"{dataset}: the models' splits hold different items")
    provisional = {runs[result["test_run"]]["provisional"] for result in models}
    if len(provisional) != 1:
        raise ComparisonError(f"{dataset}: one dataset version is provisional or not")
    return {
        "dataset": dataset,
        "version": version,
        "provisional": provisional.pop(),
        "val": val,
        "test": test,
        "test_looks": _test_looks(runs, dataset, version),
        "models": models,
        "verdicts": {
            "primary": _tally(models, "primary", skip_even=True),
            "primary_even": _tally(models, "primary", skip_even=False),
            "extension": _tally(models, "extension", skip_even=False),
        },
    }


def build(runs: Mapping[str, Export]) -> dict[str, object]:
    return {
        "format": FORMAT,
        "protocol": f"{H2}/README.md",
        "settings": SETTINGS,
        "analyses": [analysis(runs, dataset, tag, version) for dataset, tag, version in DATASETS],
    }


def dumps(document: Mapping[str, object]) -> str:
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


# The report's tables (docs/benchmark-results.md, H2), rendered from the document alone.


def _f(value: float) -> str:
    return f"{value:.3f}"


def _t(value: float) -> str:
    return f"{value:.4f}"


def _ci(figure: Mapping[str, Any]) -> str:
    return f"{_f(figure['estimate'])} [{_f(figure['low'])}, {_f(figure['high'])}]"


def _share(figure: Mapping[str, Any]) -> str:
    return f"{figure['k']}/{figure['n']}: {_ci(figure)}"


def _ratio(value: float) -> str:
    return f"{value:g}:1"


def _policy(summary: Mapping[str, Any]) -> str:
    low, high = summary["review_low"], summary["review_high"]
    return _t(summary["threshold"]) if low == high else f"[{_t(low)}, {_t(high)})"


def _table(head: Sequence[str], rows: Iterable[Sequence[str]]) -> list[str]:
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    return lines


def _title(item: Mapping[str, Any]) -> str:
    mark = ", **provisional**" if item["provisional"] else ""
    return f"`{item['dataset']}` v{item['version']}{mark}"


def label(result: Mapping[str, Any], item: Mapping[str, Any]) -> str:
    """A model as the report names it, provisional on a provisional dataset."""
    if result["key"] in ("tfidf", "setfit"):
        name = f"`{result['model']}` {result['version']}"
    elif result["prompt_style"]:
        name = f"`{result['model']}` {result['prompt_style']}"
    else:
        name = f"`{result['model']}`"
    return name + (" (provisional)" if item["provisional"] else "")


def _counts_line(item: Mapping[str, Any]) -> str:
    val, test = item["val"], item["test"]
    guards = {json.dumps(result["guard_decided"], sort_keys=True) for result in item["models"]}
    guarded = json.loads(guards.pop()) if len(guards) == 1 else None
    errors = (
        ""
        if guarded is None
        else f" (under every policy: {guarded['false_stop']} false stops, "
        f"{guarded['false_continue']} false continues, {guarded['review']} reviews)"
    )
    return (
        f"{_title(item)}. Val: {val['items']} items, {val['stop_or_continue']} of them "
        f"stop-or-continue ({val['interested']} INTERESTED, {val['disengaged']} DISENGAGED), "
        f"{val['guard_decided']} of those decided by a guard. Test: {test['items']} items, "
        f"{test['stop_or_continue']} stop-or-continue ({test['interested']} INTERESTED, "
        f"{test['disengaged']} DISENGAGED), {test['guard_decided']} of those decided by a "
        f"guard{errors}, and {test['uncertain']} gold UNCERTAIN. The committed runs read its "
        f"test split {item['test_looks']} times, each a method's first look or a reproduction "
        "of one (a floor: a read with no committed export is not counted)."
    )


PRIMARY_HEAD = (
    "Model",
    "C_FS : C_FC",
    "Chosen by",
    "Threshold",
    "Val loss (candidates tied)",
    "Test loss [95%]",
    "False stops",
    "False continues",
    "Gold UNCERTAIN forced",
    "Loss minus accuracy [95%]",
    "Verdict",
)


def _primary_rows(item: Mapping[str, Any]) -> list[list[str]]:
    rows = []
    for result in item["models"]:
        name = label(result, item)
        for pair in result["primary"]:
            for by in (LOSS, ACCURACY):
                summary = pair[by]
                tied = "" if summary["tied"] is None else f" ({summary['tied']})"
                rows.append(
                    [
                        name,
                        _ratio(pair["cost_ratio"]),
                        "loss" if by == LOSS else "accuracy",
                        _policy(summary),
                        f"{_f(summary['val_loss'])}{tied}",
                        _ci(summary["test_loss"]),
                        _share(summary["false_stop"]),
                        _share(summary["false_continue"]),
                        f"{summary['uncertain']['forced']}/{summary['uncertain']['n']}",
                        _ci(pair["difference"]) if by == LOSS else "",
                        f"**{pair['verdict']}**" if by == LOSS else "",
                    ]
                )
    return rows


EXTENSION_HEAD = (
    "Model",
    "C_FS : C_FC",
    "Review cost",
    "Band by loss",
    "Test loss [95%]; reviews",
    "Gold UNCERTAIN forced / reviewed",
    "Band by accuracy",
    "Test loss [95%]; reviews",
    "Gold UNCERTAIN forced / reviewed",
    "Loss minus accuracy [95%]",
    "Verdict",
)


def _uncertain(summary: Mapping[str, Any]) -> str:
    figure = summary["uncertain"]
    return f"{figure['forced']}/{figure['n']} / {figure['review']}/{figure['n']}"


def _reviews(summary: Mapping[str, Any]) -> str:
    return f"{_ci(summary['test_loss'])}; {_share(summary['review'])}"


def _extension_rows(item: Mapping[str, Any]) -> list[list[str]]:
    return [
        [
            label(result, item),
            _ratio(pair["cost_ratio"]),
            f"{pair['review_cost']:g}",
            _policy(pair[LOSS]),
            _reviews(pair[LOSS]),
            _uncertain(pair[LOSS]),
            _policy(pair[ACCURACY]),
            _reviews(pair[ACCURACY]),
            _uncertain(pair[ACCURACY]),
            _ci(pair["difference"]),
            f"**{pair['verdict']}**",
        ]
        for result in item["models"]
        for pair in result["extension"]
    ]


ANALYTIC_HEAD = (
    "Model",
    "C_FS : C_FC",
    "Analytic threshold",
    "Test loss [95%]",
    "False stops",
    "False continues",
    "Judged items at the threshold",
    "Analytic minus accuracy-chosen [95%]",
)


def _analytic_rows(item: Mapping[str, Any]) -> list[list[str]]:
    return [
        [
            label(result, item),
            _ratio(row["cost_ratio"]),
            _t(row[ANALYTIC]["threshold"]),
            _ci(row[ANALYTIC]["test_loss"]),
            _share(row[ANALYTIC]["false_stop"]),
            _share(row[ANALYTIC]["false_continue"]),
            str(row["on_threshold"]),
            _ci(row["difference"]),
        ]
        for result in item["models"]
        for row in result["analytic"]
    ]


def _runs_rows(item: Mapping[str, Any]) -> list[list[str]]:
    return [
        [
            label(result, item),
            f"`{result['source_run']}`",
            f"`{result['selection_run']}`",
            f"`{result['test_run']}`",
            str(result["candidates"]),
            "yes" if result["same_rows_as_h1"] else "no",
        ]
        for result in item["models"]
    ]


def markdown(document: Mapping[str, Any]) -> str:
    lines: list[str] = []
    for item in document["analyses"]:
        lines += [f"### {_title(item)}", "", _counts_line(item), ""]
        lines += _table(
            (
                "Model",
                "H1 val run read",
                "Selection run",
                "Final run",
                "Candidate thresholds",
                "Test rows equal H1's",
            ),
            _runs_rows(item),
        )
        lines += ["", f"Primary analysis (two-way), {_title(item)}:", ""]
        lines += _table(PRIMARY_HEAD, _primary_rows(item))
        lines += ["", f"Extension (three-way), {_title(item)}:", ""]
        lines += _table(EXTENSION_HEAD, _extension_rows(item))
        lines += ["", f"The analytic row (a comparison, no verdict), {_title(item)}:", ""]
        lines += [*_table(ANALYTIC_HEAD, _analytic_rows(item)), ""]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="H2's comparisons, from the run exports")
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

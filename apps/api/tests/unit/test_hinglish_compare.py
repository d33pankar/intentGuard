"""The Hinglish track (slice 4.12, `experiments/hinglish/`): its comparison file, its report
section and the prose's figures, held to the run exports, and its selection rule held to
small runs made up here.

The track is exploratory: no hypothesis, no verdict. What the test holds is that nothing in
`experiments/hinglish/results/comparisons.json`, in the report's tables or in its prose is
typed: each is what the exports give, computed here by a route of its own where it is a count
or a selection, and by `compare.py` where it is a bootstrap (the thesis index test reads those
again). The protocol's own rules are held too: a cell under 10 items has no figure, the test
split of the training dataset was never read, and each run's config is the file committed.
"""

from __future__ import annotations

import hashlib
import importlib.util
import re
import subprocess
import sys
import tomllib
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from intentguard.scoring.benchmark import Row, macro_f1, metrics

REPO = Path(__file__).resolve().parents[4]
TRACK = REPO / "experiments" / "hinglish"
REPORT = REPO / "docs" / "benchmark-results.md"
BEGIN = "<!-- hinglish-tables:begin (generated: experiments/hinglish/compare.py --markdown) -->\n"
END = "<!-- hinglish-tables:end -->"
STYLES = ("hinglish_roman", "hinglish_devanagari")
LABELS = ("INTERESTED", "UNCERTAIN", "DISENGAGED")


@pytest.fixture(scope="module")
def compare() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hinglish_compare_test", TRACK / "compare.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def runs(compare: ModuleType) -> dict[str, Any]:
    return compare.load_exports([TRACK / "results"])  # type: ignore[no-any-return]


@pytest.fixture(scope="module")
def document(compare: ModuleType, runs: Mapping[str, Any]) -> dict[str, Any]:
    return compare.build(runs)  # type: ignore[no-any-return]


def _rows(run: Mapping[str, Any]) -> list[Row]:
    return sorted((Row(**row) for row in run["rows"]), key=lambda row: row.id)


def _final(runs: Mapping[str, Any], config: str, model: str, version: str | None = None) -> Any:
    (found,) = (
        run
        for run in runs.values()
        if run["config_path"] == f"experiments/hinglish/{config}.toml"
        and run["purpose"] == "final"
        and run["model_name"] == model
        and (version is None or run["model_version"] == version)
    )
    return found


# ---- the files are what the exports give ------------------------------------------------------


def test_the_comparison_file_is_what_the_exports_give(
    compare: ModuleType, document: Mapping[str, Any]
) -> None:
    assert (TRACK / "results" / "comparisons.json").read_text(encoding="utf-8") == compare.dumps(
        document
    )
    done = subprocess.run(  # noqa: S603 - this interpreter, the repository's own script
        [sys.executable, str(TRACK / "compare.py"), "--check"],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO,
    )
    assert (done.returncode, done.stderr) == (0, "")


def test_the_report_tables_are_what_compare_prints(
    compare: ModuleType, document: Mapping[str, Any]
) -> None:
    text = REPORT.read_text(encoding="utf-8")
    start = text.index(BEGIN) + len(BEGIN)

    assert text[start : text.index(END, start)] == compare.markdown(document)
    assert "provisional" in text[text.index("## 2026-11-24, Hinglish track") :][:2500]


def test_every_run_names_the_config_that_is_committed(runs: Mapping[str, Any]) -> None:
    assert len(runs) == 12 + 2 + 10  # the grid, the two registered, the evals' val and test
    for run in runs.values():
        digest = hashlib.sha256((REPO / run["config_path"]).read_bytes()).hexdigest()
        assert digest == run["config_sha256"], run["config_path"]
        assert not run["dirty"] and run["provisional"]


# ---- the selection: the rule, from the rows, and what followed it -----------------------------


def _macro(rows: Sequence[Row]) -> float:
    return round(macro_f1(rows), 3)


def _accuracy(rows: Sequence[Row]) -> float:
    return round(sum(1 for row in rows if row.expected == row.predicted) / len(rows), 3)


def test_the_selection_is_the_rule_applied_to_the_grids_rows(
    runs: Mapping[str, Any], document: Mapping[str, Any]
) -> None:
    grid = [
        run
        for run in runs.values()
        if run["kind"] == "train" and not run["artifacts"].get("bundle_sha256")
    ]
    assert len(grid) == 12
    for base in ("minilm", "multilingual"):
        mine = [run for run in grid if run["model_version"].startswith(f"{base}-")]
        assert len(mine) == 6
        keys = {}
        for run in mine:
            rows = _rows(run)
            hinglish = [row for row in rows if row.style in STYLES]
            assert len(hinglish) == 16 and len(rows) == 64
            pairs, seed = run["config"]["train"]["num_iterations"], run["config"]["train"]["seed"]
            keys[run["model_version"]] = (
                _macro(hinglish),
                _macro(rows),
                _accuracy(hinglish),
                -pairs,
                -seed,
            )
        best = max(keys, key=lambda version: keys[version])
        assert document["selection"]["selected"][base]["point"] == best
        assert document["selection"]["selected"][base]["registered"]["version"] == best


def test_the_selected_models_are_what_the_final_config_the_readme_and_the_registry_name(
    runs: Mapping[str, Any], document: Mapping[str, Any]
) -> None:
    chosen = {entry["point"] for entry in document["selection"]["selected"].values()}
    config = tomllib.loads((TRACK / "trained.toml").read_text(encoding="utf-8"))
    readme = (TRACK / "README.md").read_text(encoding="utf-8")
    selection = readme[readme.rindex("\n## Selection") :]

    assert {entry["version"] for entry in config["runs"]} == chosen
    assert all(f"**{point}**" in selection for point in chosen)
    for base, entry in document["selection"]["selected"].items():
        registered = entry["registered"]
        run = runs[registered["run"]]
        assert run["registered_model"] == {"name": "hinglish-setfit", "version": entry["point"]}
        assert registered["same_labels_as_the_grid_run"], base
        assert registered["checks"]["parity"]["passed"] is True
    multilingual = document["selection"]["selected"]["multilingual"]["registered"]
    assert multilingual["checks"]["quantization"]["kept"] is False  # fp32: int8 moved a val label


def test_the_grid_left_out_the_same_28_train_items_and_ran_under_its_limit(
    runs: Mapping[str, Any], document: Mapping[str, Any]
) -> None:
    grid = [run for run in runs.values() if run["kind"] == "train"]
    left_out = {tuple(run["artifacts"]["training"]["left_out"]) for run in grid}

    assert len(left_out) == 1
    (keys,) = left_out
    assert len(keys) == 28
    assert [key for key in keys if key.startswith("wtsh-")] == [
        "wtsh-071",
        "wtsh-075",
        "wtsh-078",
        "wtsh-079",
    ]
    probed = [run for run in grid if not run["artifacts"].get("bundle_sha256")]
    assert len(probed) == 12  # the registered runs, trained again, were not probed
    assert all(run["artifacts"]["probe"]["predicted_seconds"] < 1800 for run in probed)
    assert all(not point["not_run"] for point in document["selection"]["points"])


# ---- the rule on runs made up here: ties, a point the probe refused ----------------------------


def _made_up(
    tag: str,
    pairs: int,
    seed: int,
    hinglish_right: int,
    english_right: int,
    *,
    refused: bool = False,
) -> dict[str, Any]:
    """A grid run with 8 Hinglish and 8 English val items, `*_right` of each correct."""
    rows: list[Row] = []
    for index in range(16):
        hinglish = index < 8
        right = (hinglish_right if hinglish else english_right) > (index % 8)
        expected = LABELS[index % 3]
        predicted = expected if right else LABELS[(index + 1) % 3]
        key = f"wtsh-{index:03d}" if hinglish else f"wtsc-{index:03d}"
        style = "hinglish_roman" if hinglish else ""
        rows.append(Row(key, "x", expected, predicted, 0.5, None, style))
    base = {
        "minilm": "all-minilm-l6-v2",
        "multilingual": "paraphrase-multilingual-minilm-l12-v2",
    }[tag]
    return {
        "id": f"{tag}-{pairs}-{seed}",
        "kind": "train",
        "config_path": f"experiments/hinglish/train-setfit-{tag}-i{pairs}-s{seed}.toml",
        "dataset": "wts-calls-hinglish",
        "model_version": f"{tag}-i{pairs}-s{seed}",
        "config": {"train": {"base_model": base, "num_iterations": pairs, "seed": seed}},
        "rows": [] if refused else [asdict(row) for row in rows],
        "metrics": {} if refused else metrics(rows),
        "artifacts": {"probe": {"predicted_seconds": 9999}}
        if refused
        else {"training": {"left_out": [], "items": 10}},
    }


def _grid(
    points: Mapping[tuple[str, int, int], tuple[int, int]], **refused: bool
) -> dict[str, Any]:
    runs = {}
    for tag in ("minilm", "multilingual"):
        for pairs in (5, 20):
            for seed in (0, 1, 2):
                right = points.get((tag, pairs, seed), (2, 2))
                run = _made_up(
                    tag, pairs, seed, *right, refused=refused.get(f"{pairs}-{seed}", False)
                )
                runs[run["id"]] = run
    return runs


def _selected(compare: ModuleType, runs: Mapping[str, Any], tag: str = "minilm") -> str:
    return compare.selection(runs)["selected"][tag]["point"]  # type: ignore[no-any-return]


def test_the_best_hinglish_macro_f1_wins_whatever_the_whole_val_split_says(
    compare: ModuleType,
) -> None:
    runs = _grid({("minilm", 5, 1): (8, 0), ("minilm", 20, 0): (6, 8)})

    assert _selected(compare, runs) == "minilm-i5-s1"


def test_a_tie_on_the_hinglish_items_goes_to_the_whole_val_split_then_to_pairs_and_seed(
    compare: ModuleType,
) -> None:
    tied = {("minilm", 20, 1): (6, 4), ("minilm", 20, 2): (6, 7)}
    assert _selected(compare, _grid(tied)) == "minilm-i20-s2"
    # the same Hinglish and whole-val macro F1 cannot be told apart by accuracy here, so the
    # last two rules decide: fewer pairs, then the lower seed
    alike = {("minilm", 20, 1): (6, 6), ("minilm", 20, 2): (6, 6), ("minilm", 5, 2): (6, 6)}
    assert _selected(compare, _grid(alike)) == "minilm-i5-s2"
    assert _selected(compare, _grid({("minilm", 20, 1): (6, 6), ("minilm", 20, 2): (6, 6)})) == (
        "minilm-i20-s1"
    )


def test_a_point_the_probe_refused_is_listed_and_never_selected(compare: ModuleType) -> None:
    runs = _grid({("minilm", 20, 0): (8, 8)}, **{"20-0": True})
    result = compare.selection(runs)

    assert result["selected"]["minilm"]["point"] != "minilm-i20-s0"
    refused = [point for point in result["points"] if point["not_run"]]
    assert [point["point"] for point in refused] == ["minilm-i20-s0", "multilingual-i20-s0"]


def test_a_cell_under_ten_items_has_no_figure(compare: ModuleType) -> None:
    rows = [Row(f"a-{n}", "x", "INTERESTED", "INTERESTED", 0.9, None, "s") for n in range(10)]

    assert compare.cell(rows[:9]) == {"n": 9, "too_few": True}
    assert compare.cell([]) == {"n": 0, "too_few": True}
    full = compare.cell(rows)
    assert full["too_few"] is False and full["n"] == 10 and full["k"] == 10
    assert set(full["accuracy"]) == {"estimate", "low", "high"}


# ---- the final runs and their cells -----------------------------------------------------------


def test_the_devanagari_cell_is_too_few_for_every_model_and_the_others_are_not(
    document: Mapping[str, Any],
) -> None:
    for tag, model in document["models"].items():
        cells = model["cells"]
        assert cells["hinglish_devanagari"] == {"n": 7, "too_few": True}, tag
        assert (cells["all"]["n"], cells["hinglish_roman"]["n"]) == (32, 25), tag
        assert not cells["all"]["too_few"] and not cells["hinglish_roman"]["too_few"], tag
        assert model["provisional"] and model["dataset_version"] == "0", tag


def test_the_split_cells_are_the_runs_own_rows(
    runs: Mapping[str, Any], document: Mapping[str, Any]
) -> None:
    for model in document["models"].values():
        run = runs[model["run"]]
        rows = _rows(run)
        for name in ("all", *STYLES):
            chosen = rows if name == "all" else [row for row in rows if row.style == name]
            assert model["cells"][name]["n"] == len(chosen)
            if not model["cells"][name]["too_few"]:
                right = sum(1 for row in chosen if row.expected == row.predicted)
                assert model["cells"][name]["k"] == right
                assert model["cells"][name]["accuracy"]["estimate"] == round(right / len(chosen), 3)
                assert model["cells"][name]["macro_f1"]["estimate"] == _macro(chosen)
        assert (
            run["metrics"]["by_style"]["hinglish_roman"]
            == model["cells"]["hinglish_roman"]["accuracy"]["estimate"]
        )


def test_the_test_split_had_five_looks_and_the_training_datasets_none(
    runs: Mapping[str, Any], document: Mapping[str, Any]
) -> None:
    reads = [run for run in runs.values() if run["split"] == "test"]

    assert len(reads) == 5 and {run["purpose"] for run in reads} == {"final"}
    assert {run["dataset"] for run in reads} == {"wts-hinglish"}
    assert (
        len({(run["config_path"], run["model_name"], run["model_version"]) for run in reads}) == 5
    )
    assert document["looks"]["composite_test_reads"] == 0
    assert not [
        run
        for run in runs.values()
        if run["dataset"] == "wts-calls-hinglish" and run["split"] != "val"
    ]
    assert document["looks"]["by_purpose"] == {"final": 5}


# ---- the guards, and the prose of the report ---------------------------------------------------


def test_the_guard_comparison_and_the_prose_name_what_the_rows_say(
    runs: Mapping[str, Any], document: Mapping[str, Any]
) -> None:
    v1 = {row.id: row for row in _rows(_final(runs, "baseline-v1", "baseline"))}
    v2 = {row.id: row for row in _rows(_final(runs, "builtins-v2", "baseline"))}
    decided = (
        Counter(row.guard for row in v1.values() if row.guard),
        Counter(row.guard for row in v2.values() if row.guard),
    )

    assert dict(decided[0]) == {"opt_out": 1, "bare_reply": 10}
    assert dict(decided[1]) == {"opt_out": 1, "bare_reply": 4}
    changed = sorted(key for key in v1 if v1[key].guard != v2[key].guard)
    assert changed == ["wtsh-003", "wtsh-023", "wtsh-039", "wtsh-048", "wtsh-056", "wtsh-063"]
    assert all(v1[key].guard == "bare_reply" and v2[key].guard is None for key in changed)
    assert all(v1[key].style == "hinglish_devanagari" for key in changed)
    wrong_v1 = sorted(key for key, row in v1.items() if row.guard and row.predicted != row.expected)
    assert wrong_v1 == ["wtsh-003", "wtsh-039", "wtsh-063"]
    assert not [key for key, row in v2.items() if row.guard and row.predicted != row.expected]
    assert document["guards"]["test"]["v2"]["wrong"] == []
    assert sorted(item["key"] for item in document["guards"]["test"]["v1"]["wrong"]) == wrong_v1
    assert [item["key"] for item in document["guards"]["test"]["changed"]] == changed
    # the baseline's figures are the same under both guard sets
    assert [(row.id, row.predicted) for row in v1.values()] == [
        (row.id, row.predicted) for row in v2.values()
    ]
    val = document["guards"]["val"]
    assert (sum(val["v1"]["decided"].values()), sum(val["v2"]["decided"].values())) == (5, 2)
    section = REPORT.read_text(encoding="utf-8")
    for key in (*changed, "wtsh-068", "wtsh-062", "wtsh-070"):
        assert key in section, key


def test_the_prose_counts_of_the_report_are_the_runs(runs: Mapping[str, Any]) -> None:
    models = {
        "baseline": _final(runs, "builtins-v2", "baseline"),
        "minilm": _final(runs, "trained", "hinglish-setfit", "minilm-i20-s1"),
        "multilingual": _final(runs, "trained", "hinglish-setfit", "multilingual-i20-s2"),
        "zeroshot": _final(runs, "builtins-v2", "zeroshot"),
    }
    rows = {name: _rows(run) for name, run in models.items()}

    stopped = {
        name: sum(1 for row in each if row.scenario == "opt_out" and row.predicted == "DISENGAGED")
        for name, each in rows.items()
    }
    assert stopped == {"baseline": 1, "minilm": 3, "multilingual": 4, "zeroshot": 4}
    false_stops = {
        name: [r.id for r in each if r.expected == "INTERESTED" and r.predicted == "DISENGAGED"]
        for name, each in rows.items()
    }
    assert false_stops == {
        "baseline": [],
        "minilm": [],
        "multilingual": [],
        "zeroshot": ["wtsh-003"],
    }
    hesitant_stopped = {
        name: sum(1 for r in each if r.expected == "UNCERTAIN" and r.predicted == "DISENGAGED")
        for name, each in rows.items()
    }
    assert hesitant_stopped == {"baseline": 0, "minilm": 7, "multilingual": 2, "zeroshot": 8}
    assert Counter(row.predicted for row in rows["baseline"])["UNCERTAIN"] == 30
    correct = {
        name: sum(1 for row in each if row.expected == row.predicted) for name, each in rows.items()
    }
    assert correct == {"baseline": 15, "minilm": 21, "multilingual": 29, "zeroshot": 21}
    roman = {
        name: sum(1 for r in each if r.style == "hinglish_roman" and r.expected == r.predicted)
        for name, each in rows.items()
    }
    assert roman == {"baseline": 11, "minilm": 18, "multilingual": 22, "zeroshot": 18}


def test_the_prose_figures_of_the_selection_are_the_selection_tables(
    document: Mapping[str, Any],
) -> None:
    by_point = {point["point"]: point for point in document["selection"]["points"]}

    minilm, multilingual = by_point["minilm-i20-s1"], by_point["multilingual-i20-s2"]
    assert (minilm["combined_val"]["macro_f1"], minilm["hinglish_val"]["macro_f1"]) == (
        0.897,
        0.657,
    )
    assert (multilingual["combined_val"]["macro_f1"], multilingual["hinglish_val"]["macro_f1"]) == (
        0.936,
        0.859,
    )
    assert by_point["minilm-i20-s2"]["hinglish_val"]["macro_f1"] == 0.657
    assert by_point["minilm-i20-s2"]["combined_val"]["macro_f1"] == 0.878
    assert by_point["multilingual-i20-s0"]["hinglish_val"]["macro_f1"] == 0.859
    assert by_point["multilingual-i20-s0"]["combined_val"]["macro_f1"] == 0.931
    readme = (TRACK / "README.md").read_text(encoding="utf-8")
    for point in by_point.values():
        row = re.search(rf"\| \**{re.escape(point['point'])}\** \| ([^|]*)\|", readme)
        assert row is not None and float(row.group(1)) == point["hinglish_val"]["macro_f1"]

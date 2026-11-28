"""No claim without a measurement (EC1, EC4), as a test: every row of "Thesis numbers" in
`docs/benchmark-results.md` is read from its run exports again, by this file's own route,
and must say what they say.

`experiments/thesis_numbers.py` renders the table and the hypotheses' summaries
(`intentguard/experiments/hypotheses/*.toml`) from the committed exports. This test holds:

- the report's tables and the summary files to what the script renders, byte for byte;
- each printed row to its exports: the run ids exist as exports, with the purposes, config
  paths and commits the row prints; the value, interval and `n` are the export's figure at
  the printed precision (computed here from the export's metrics, blocks or rows, and for a
  paired difference by the protocol's bootstrap again); the verdict is the one the
  protocol's rule gives; and the dataset version is the run's;
- a number from a provisional dataset version, or from a model trained on one, says
  "provisional" in its row (and a number from neither does not);
- each summary result to the same exports by its key, its tally and verdict to its results,
  and every verdict of the index to a summary;
- every final run of H1, H2, H3, the Hinglish track and Phase 1 to a row that cites it (the two
  parity runs named as not indexed apart), and the checker itself on rows that are wrong (a
  changed value, interval or `n`, a lost "provisional", a run with no export).

A new key prefix needs its reader in `measured` below before its rows can pass: a row nobody
can read from an export fails here. The Hinglish track's (`hinglish.<dataset>.<model>.<cell>.
<figure>`: accuracy or macro F1 on the test split, overall or in a style) is read from the final
run's rows with a percentile bootstrap, and a cell under 10 items has no row.
"""

from __future__ import annotations

import functools
import importlib
import json
import re
import subprocess
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from intentguard.scoring.benchmark import Row, macro_f1
from intentguard.scoring.stats import bootstrap_interval, wilson_interval

REPO = Path(__file__).resolve().parents[4]
EXPERIMENTS = REPO / "experiments"
REPORT = REPO / "docs" / "benchmark-results.md"
SUMMARIES = REPO / "apps" / "api" / "src" / "intentguard" / "experiments" / "hypotheses"
EXPORT_FORMAT = "intentguard.experiment-run/1"
BEGIN = re.compile(r"<!-- thesis-numbers:begin[^>]*-->\n")
END = "<!-- thesis-numbers:end -->"
HEADING = "## 2026-11-23, Thesis numbers"
PROVISIONAL = "provisional"
RUN_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
DIGITS = {"h1": 3, "h2": 3, "h3": 4, "hinglish": 3}
MIN_CELL = 10  # a Hinglish cell under this many items is too few to compare, and not indexed
SEED, RESAMPLES = 0, 10_000
VERDICTS = ("supported", "not supported", "inconclusive")

Exports = Mapping[str, Mapping[str, Any]]


# ---- the exports, read raw -------------------------------------------------------------


@functools.cache
def exports() -> Exports:
    """Every run export under `experiments/*/results/`, by run id: its file, its run and
    whether its dataset version is provisional."""
    found: dict[str, dict[str, Any]] = {}
    for path in sorted(EXPERIMENTS.glob("*/results/*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        if document.get("format") != EXPORT_FORMAT:
            continue
        run = document["run"]
        data = document["data_version"]
        assert path.name == f"{run['id']}.json", f"{path} is not named for its run"
        assert run["id"] not in found, f"two exports of run {run['id']}"
        found[run["id"]] = {"path": path, "run": run, "provisional": bool(data["provisional"])}
    return found


def _rows(run: Mapping[str, Any]) -> list[Row]:
    return [Row(**{"style": "", **row}) for row in run["rows"]]


def trained_on_provisional(run: Mapping[str, Any]) -> bool:
    """Whether the model a run scored was trained on a provisional dataset version: a
    train run of that model and version, on one."""
    return any(
        item["provisional"]
        for item in exports().values()
        if item["run"]["kind"] == "train"
        and item["run"]["model_name"] == run["model_name"]
        and item["run"]["model_version"] == run["model_version"]
    )


# ---- the printed table -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Printed:
    """One row of the table as printed: its cells, taken apart."""

    key: str
    value: str
    interval: str
    n: str
    verdict: str
    runs: tuple[tuple[str, str], ...]  # (run id, purpose)
    configs: tuple[str, ...]
    dataset: str
    commits: tuple[str, ...]
    text: str  # the whole row


def parse_row(line: str) -> Printed:
    cells = [cell.strip() for cell in line.strip()[1:-1].split("|")]
    assert len(cells) == 10, f"{len(cells)} cells in {line[:80]}"
    key, _number, value, interval, n, verdict, runs, configs, dataset, commits = cells
    return Printed(
        key=key.strip("`"),
        value=value,
        interval=interval,
        n=n,
        verdict=verdict,
        runs=tuple(re.findall(r"`([^`]+)` \((\w+)\)", runs)),
        configs=tuple(re.findall(r"`([^`]+)`", configs)),
        dataset=dataset,
        commits=tuple(re.findall(r"`([^`]+)`", commits)),
        text=line,
    )


def generated_block(text: str) -> str:
    heading = text.index(HEADING)
    begin = BEGIN.search(text, heading)
    assert begin is not None, "the report holds the thesis-numbers block"
    return text[begin.end() : text.index(END, begin.end())]


def printed_rows() -> list[Printed]:
    block = generated_block(REPORT.read_text(encoding="utf-8"))
    return [parse_row(line) for line in block.splitlines() if line.startswith("| `")]


# ---- what the exports say ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Measured:
    """A figure as an export gives it, at full precision."""

    value: float
    low: float | None
    high: float | None
    n: int
    k: int | None = None
    verdict: str = ""  # the protocol's rule on the interval, "" for no verdict


def _rule(low: float, high: float, *, favours_positive: bool) -> str:
    """The protocol's verdict rule: a difference favours the method when it is above zero
    (a macro F1) or below it (a loss), and its interval must exclude zero."""
    better, worse = (low > 0, high < 0) if favours_positive else (high < 0, low > 0)
    return "supported" if better else "not supported" if worse else "inconclusive"


@functools.cache
def _paired(first: str, second: str) -> tuple[float, float, float, int]:
    """SetFit's macro F1 minus the other model's on the same items, with the protocol's
    paired percentile bootstrap (10,000 resamples of the items, seed 0)."""
    a = sorted(_rows(exports()[first]["run"]), key=lambda row: row.id)
    b = sorted(_rows(exports()[second]["run"]), key=lambda row: row.id)
    assert [row.id for row in a] == [row.id for row in b], "the same test items"
    pairs = list(zip(a, b, strict=True))

    def difference(sample: Sequence[tuple[Row, Row]]) -> float:
        return macro_f1([one for one, _ in sample]) - macro_f1([two for _, two in sample])

    interval = bootstrap_interval(pairs, difference, seed=SEED, resamples=RESAMPLES)
    return interval.estimate, interval.low, interval.high, len(pairs)


def _share(rows: Sequence[Row], keep: Any) -> Measured:
    chosen = [row for row in rows if keep(row)]
    k = sum(1 for row in chosen if row.expected == row.predicted)
    interval = wilson_interval(k, len(chosen))
    return Measured(interval.estimate, interval.low, interval.high, len(chosen), k)


def _recorded(figure: Mapping[str, Any], *, n: int, k: int | None = None) -> Measured:
    return Measured(figure["estimate"], figure["low"], figure["high"], n, k)


def _h1_figure(run: Mapping[str, Any], name: str) -> Measured:
    rows = _rows(run)
    intervals = run["metrics"]["intervals"]
    if name == "macro_f1":
        return _recorded(intervals["macro_f1"], n=len(rows))
    if name == "accuracy":
        right = sum(1 for row in rows if row.expected == row.predicted)
        return _recorded(intervals["accuracy"], n=len(rows), k=right)
    if name == "polite_deflection":
        return _share(rows, lambda row: row.scenario == "polite_deflection")
    if name == "unguarded":
        return _share(rows, lambda row: row.guard is None)
    if name == "false_stop":
        gold = [row for row in rows if row.expected == "INTERESTED"]
        stopped = sum(1 for row in gold if row.predicted == "DISENGAGED")
        assert stopped == run["metrics"]["false_stop"]
        return _recorded(intervals["false_stop_rate"], n=len(gold), k=stopped)
    assert name == "review", f"no H1 figure {name}"
    reviews = sum(1 for row in rows if row.predicted == "UNCERTAIN")
    return _recorded(intervals["review_rate"], n=len(rows), k=reviews)


def _h1(parts: list[str], runs: Sequence[str]) -> Measured:
    figure = parts[-1]
    if parts[1] == "calibration":
        metric, when = figure.split("_")
        block = exports()[runs[0]]["run"]["metrics"]["calibration"]["metrics"]
        return _recorded(block[metric][when], n=block["n"])
    if figure == "macro_f1_difference":
        estimate, low, high, n = _paired(runs[0], runs[1])
        favours = parts[2] != "setfit_vs_tfidf"
        verdict = _rule(low, high, favours_positive=True) if favours else ""
        return Measured(estimate, low, high, n, verdict=verdict)
    return _h1_figure(exports()[runs[-1]]["run"], figure)


def _h2(parts: list[str], runs: Sequence[str]) -> Measured:
    block = exports()[runs[0]]["run"]["metrics"]["threshold"]
    ratio = float(parts[3].removesuffix("to1"))
    two_way = [item for item in block["choices"] if item["policy"] == "two_way"]
    chosen = {item["objective"]: item for item in two_way if item["cost_ratio"] == ratio}
    figure = parts[4]
    if figure == "loss_difference":
        (comparison,) = (
            item
            for item in block["comparisons"]
            if item["policy"] == "two_way"
            and item["cost_ratio"] == ratio
            and item["chosen_by"] == "expected_loss"
            and item["against"] == "accuracy"
        )
        difference = comparison["difference"]
        verdict = _rule(difference["low"], difference["high"], favours_positive=False)
        assert verdict == comparison["verdict"], "the run's own verdict follows the rule"
        return Measured(
            difference["estimate"],
            difference["low"],
            difference["high"],
            difference["n"],
            None,
            verdict,
        )
    objective = {"loss_of_cost_choice": "expected_loss", "loss_of_accuracy_choice": "accuracy"}
    loss = chosen[objective[figure]]["figures"]
    return _recorded(loss["loss"], n=loss["n"])


def _h3(parts: list[str], runs: Sequence[str]) -> Measured:
    block = exports()[runs[0]]["run"]["metrics"]["fusion"]
    method, figure = parts[1], parts[2]
    if figure == "loss_difference":
        (comparison,) = (item for item in block["comparisons"] if item["method"] == method)
        difference = comparison["difference"]
        verdict = _rule(difference["low"], difference["high"], favours_positive=False)
        assert verdict == comparison["verdict"], "the run's own verdict follows the rule"
        low, high = difference["low"], difference["high"]
        return Measured(difference["estimate"], low, high, comparison["cases"], None, verdict)
    (everything,) = (
        item for item in block["figures"] if item["method"] == method and item["pattern"] == "all"
    )
    if figure == "loss":
        return Measured(everything["loss"], None, None, everything["stop_or_continue"])
    if figure == "action_accuracy":
        return _recorded(everything["accuracy"], n=everything["n"])
    assert figure == "uncertain_forced", f"no H3 figure {figure}"
    forced = everything["uncertain"]
    return Measured(forced["forced"] / forced["n"], None, None, forced["n"], forced["forced"])


def _hinglish(parts: list[str], runs: Sequence[str]) -> Measured:
    """`hinglish.<dataset>.<model>.<cell>.<figure>`: a figure over the final run's rows of one
    cell (`all`, or a style), with the percentile bootstrap of 2,000 resamples of the cell's
    items, seed 0 (the rows sorted by item id, as the track's protocol reads them)."""
    cell, figure = parts[3], parts[4]
    rows = sorted(_rows(exports()[runs[0]]["run"]), key=lambda row: row.id)
    chosen = rows if cell == "all" else [row for row in rows if row.style == cell]
    assert len(chosen) >= MIN_CELL, f"{len(chosen)} items in {cell}: too few to compare"
    assert figure in {"accuracy", "macro_f1"}, f"no Hinglish figure {figure}"

    def accuracy(sample: Sequence[Row]) -> float:
        return sum(1 for row in sample if row.expected == row.predicted) / len(sample)

    interval = bootstrap_interval(
        chosen, accuracy if figure == "accuracy" else macro_f1, seed=SEED, resamples=2000
    )
    k = sum(1 for row in chosen if row.expected == row.predicted) if figure == "accuracy" else None
    return Measured(interval.estimate, interval.low, interval.high, len(chosen), k)


def measured(key: str, runs: Sequence[str]) -> Measured:
    """The figure `key` names, from the exports of `runs`, by this file's own route."""
    parts = key.split(".")
    readers = {"h1": _h1, "h2": _h2, "h3": _h3, "hinglish": _hinglish}
    assert parts[0] in readers, f"{key}: no reader for it, add one before its rows can pass"
    return readers[parts[0]](parts, runs)


# ---- one row against its exports ---------------------------------------------------------------


def _fixed(value: float, digits: int) -> str:
    return f"{value:.{digits}f}"


def expected_printing(key: str, runs: Sequence[str]) -> tuple[str, str, str, str]:
    """The value, interval, n and verdict cells the exports give for `key`."""
    figure = measured(key, runs)
    digits = DIGITS[key.partition(".")[0]]
    value = _fixed(figure.value, digits)
    if figure.k is not None:
        value += f" ({figure.k}/{figure.n})"
    interval = ""
    if figure.low is not None and figure.high is not None:
        interval = f"[{_fixed(figure.low, digits)}, {_fixed(figure.high, digits)}]"
    return value, interval, str(figure.n), figure.verdict


def row_problems(row: Printed) -> list[str]:
    """What is wrong with a printed row, by the exports it names; nothing when it is its
    exports' figure."""
    problems: list[str] = []
    ids = [run for run, _ in row.runs]
    missing = [run for run in ids if not RUN_ID.match(run) or run not in exports()]
    if not ids or missing:
        return [f"{row.key}: no export for run(s) {missing or 'at all'}"]
    items = [exports()[run] for run in ids]
    for (run, purpose), item in zip(row.runs, items, strict=True):
        if purpose != item["run"]["purpose"]:
            problems.append(f"{run} is printed {purpose}, its export says {item['run']['purpose']}")
    configs = list(dict.fromkeys(item["run"]["config_path"] for item in items))
    if list(row.configs) != configs or not all((REPO / path).is_file() for path in configs):
        problems.append(f"configs {row.configs} are not the runs' {configs}")
    commits = [item["run"]["commit"] for item in items]
    if list(row.commits) != [commit[:9] for commit in commits] or not all(
        re.fullmatch(r"[0-9a-f]{40}", commit) for commit in commits
    ):
        problems.append(f"commits {row.commits} are not the runs' {commits}")
    first = items[0]["run"]
    named = f"`{first['dataset']}` v{first['dataset_version']}"
    if not row.dataset.startswith(named):
        problems.append(f"dataset {row.dataset!r} is not {named}")
    must_say = any(item["provisional"] or trained_on_provisional(item["run"]) for item in items)
    if (PROVISIONAL in row.dataset) != must_say or (PROVISIONAL in row.text) != must_say:
        problems.append(f"provisional {must_say} is not said as the exports have it")
    try:
        value, interval, n, verdict = expected_printing(row.key, ids)
    except AssertionError as exc:
        return [*problems, f"{row.key}: {exc}"]
    for name, printed, wanted in (
        ("value", row.value, value),
        ("interval", row.interval, interval),
        ("n", row.n, n),
    ):
        if printed != wanted:
            problems.append(f"{name} {printed!r} is not the export's {wanted!r}")
    says = f"**{verdict}**" + (f" ({PROVISIONAL})" if must_say else "") if verdict else ""
    if row.verdict != says:
        problems.append(f"verdict {row.verdict!r} is not {says!r}")
    return problems


# ---- the tests ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def script() -> ModuleType:
    """The index's package, imported from `experiments/` as the entry script imports it."""
    sys.path.insert(0, str(EXPERIMENTS))
    try:
        return importlib.import_module("thesis_index")
    finally:
        sys.path.remove(str(EXPERIMENTS))


@pytest.fixture(scope="module")
def built(script: ModuleType) -> Any:
    return script.build_all()


def test_the_report_and_the_summaries_are_what_the_script_renders(
    script: ModuleType, built: Any
) -> None:
    tracks, runs = built

    assert script.changes(tracks, runs) == []
    page = (REPO / "experiments" / "README.md").read_text(encoding="utf-8")
    start, end = script.block_of(
        page, script.README_HEADING, script.README_BEGIN, script.README_END
    )
    assert page[start:end] == script.readme_verdicts(tracks, runs)
    assert generated_block(REPORT.read_text(encoding="utf-8")) == script.markdown(tracks, runs)
    assert {path.name for path in SUMMARIES.glob("*.toml")} == {"h1.toml", "h2.toml", "h3.toml"}


def test_the_entry_script_checks_the_files_it_renders() -> None:
    done = subprocess.run(  # noqa: S603 - this interpreter, the repository's own script
        [sys.executable, str(EXPERIMENTS / "thesis_numbers.py"), "--check"],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO,
    )

    assert (done.returncode, done.stderr) == (0, "")


def test_the_index_has_a_row_per_number_and_the_hinglish_track_has_its_own() -> None:
    rows = printed_rows()
    keys = [row.key for row in rows]
    block = generated_block(REPORT.read_text(encoding="utf-8"))

    assert len(keys) == len(set(keys)) > 150
    assert {key.split(".")[0] for key in keys} == {"h1", "h2", "h3", "hinglish"}
    assert "### Hinglish track (exploratory, provisional)" in block


def test_a_track_with_no_row_says_so_and_names_no_track_of_its_own(
    script: ModuleType, built: Any
) -> None:
    tracks, runs = built
    empty = replace(tracks[0][0], title="A track with no run yet")

    page = script.markdown([(empty, [])], runs)

    assert page.startswith("### A track with no run yet")
    assert "No row yet" in page and "|" not in page
    assert "hinglish" not in page.lower()


def test_a_hinglish_cell_under_ten_items_has_no_row_and_no_row_has_a_verdict() -> None:
    """The track is exploratory: no verdict, and a cell too small to compare is not cited."""
    rows = [row for row in printed_rows() if row.key.startswith("hinglish.")]

    assert rows, "the Hinglish track has rows"
    assert {row.key.split(".")[3] for row in rows} == {"all", "hinglish_roman"}
    for row in rows:
        assert int(row.n) >= MIN_CELL and not row.verdict, row.key
        if ".setfit-" in row.key:
            assert "model trained on `wts-calls-hinglish`" in row.dataset, row.key


@pytest.mark.parametrize("row", printed_rows(), ids=lambda row: row.key)
def test_every_row_is_its_exports_figure(row: Printed) -> None:
    assert row_problems(row) == []


# The only final runs the index does not cite: Phase 1 parity rows for two zero-shot prompt
# styles that no hypothesis uses (H1 fixes `direct`). `phase1-parity.toml` holds each to its
# expected figures (`expect`), so they are measured, just not cited as thesis numbers.
NOT_INDEXED = {("zeroshot", "literal"), ("zeroshot", "role")}


def test_every_final_run_is_cited_or_named_as_not_indexed() -> None:
    cited = {run for row in printed_rows() for run, _ in row.runs}
    finals = {run_id for run_id, item in exports().items() if item["run"]["purpose"] == "final"}
    named = {
        run_id
        for run_id in finals
        if (exports()[run_id]["run"]["model_name"], exports()[run_id]["run"]["prompt_style"])
        in NOT_INDEXED
        and exports()[run_id]["path"].parts[-3] == "benchmark"
    }

    # H1's 7, H2's 8, H3's 1, the Hinglish track's 5 and the four Phase 1 parity finals
    assert len(finals) >= 25
    assert finals - cited == named, "an uncited final run that is not named above"
    assert len(named) == len(NOT_INDEXED)
    for run_id in named:
        run = exports()[run_id]["run"]
        (entry,) = (
            item
            for item in run["config"]["runs"]
            if item["split"] == "test"
            and item["model"] == run["model_name"]
            and item["prompt_style"] == (run["prompt_style"] or None)
        )
        expected = entry["expect"]
        assert {key: run["metrics"][key] for key in expected} == expected, run_id


def test_a_provisional_dataset_says_so_in_every_one_of_its_rows() -> None:
    rows = printed_rows()
    provisional = [
        row
        for row in rows
        if any(
            exports()[run]["provisional"] or trained_on_provisional(exports()[run]["run"])
            for run, _ in row.runs
        )
    ]

    datasets = {exports()[row.runs[0][0]]["run"]["dataset"] for row in provisional}
    assert datasets >= {"wts-calls", "wts-multichannel", "wts-hinglish"}
    assert provisional, "the index holds provisional numbers"
    for row in provisional:
        assert PROVISIONAL in row.dataset, row.key
        if row.verdict:
            assert row.verdict.endswith(f"({PROVISIONAL})"), row.key
    assert not any(PROVISIONAL in row.text for row in rows if row not in provisional)


def _first(prefix: str) -> Printed:
    return next(row for row in printed_rows() if row.key.startswith(prefix))


def test_the_checker_refuses_a_row_that_is_not_its_exports_figure() -> None:
    row = _first("h1.wts-calls.setfit.macro_f1")
    assert row_problems(row) == []
    low, _, _ = row.interval.strip("[]").partition(", ")
    gone = row.runs[0][0]
    wrong = {
        "value": replace(row, value="0.961"),
        "interval": replace(row, interval=f"[{low}, 0.999]"),
        "n": replace(row, n="97"),
        "provisional": replace(
            row,
            dataset=row.dataset.replace(" (provisional)", ""),
            text=row.text.replace(" (provisional)", ""),
        ),
        "run": replace(row, runs=(("01a20136-0000-7000-8000-000000000000", "final"),)),
        "purpose": replace(row, runs=((gone, "reproduction"),)),
        "commit": replace(row, commits=("0" * 9,)),
        "config": replace(row, configs=("experiments/h1/builtins-calls.toml",)),
        "dataset": replace(row, dataset="`wts-synthetic` v1"),
    }

    for name, bad in wrong.items():
        assert row_problems(bad), f"a wrong {name} passed"


def test_the_checker_refuses_a_verdict_the_rule_does_not_give() -> None:
    row = _first("h1.wts-calls.setfit_vs_baseline.macro_f1_difference")
    assert row.verdict == "**supported** (provisional)" and row_problems(row) == []
    silent = replace(row, verdict="**inconclusive** (provisional)")
    unmarked = replace(row, verdict="**supported**")

    assert row_problems(silent) and row_problems(unmarked)
    assert row_problems(replace(_first("h2.wts-calls.baseline.5to1.loss_difference"), n="50"))


def test_the_checker_refuses_a_key_nobody_can_read_from_an_export() -> None:
    unreadable = "nothing.wts-hinglish.setfit.macro_f1"  # a metric's name, not a secret
    row = replace(_first("h1.wts-calls.setfit.macro_f1"), key=unreadable)

    assert any("no reader" in problem for problem in row_problems(row))


# ---- the summaries -----------------------------------------------------------------------


def _summary(name: str) -> dict[str, Any]:
    return tomllib.loads((SUMMARIES / f"{name}.toml").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", ["h1", "h2", "h3"])
def test_every_summary_result_is_its_exports_figure(name: str) -> None:
    summary = _summary(name)
    digits = DIGITS[name]
    protocol = REPO / summary["protocol"]

    assert protocol.is_file() and summary["id"] == name.upper()
    assert summary["analyses"]
    for analysis in summary["analyses"]:
        results = analysis["results"]
        counts = {
            verdict: sum(1 for r in results if r["verdict"] == verdict) for verdict in VERDICTS
        }
        present = [verdict for verdict, count in counts.items() if count]
        assert analysis["verdict"] == (present[0] if len(present) == 1 else "mixed")
        assert (analysis["supported"], analysis["not_supported"], analysis["inconclusive"]) == (
            counts["supported"],
            counts["not supported"],
            counts["inconclusive"],
        )
        for result in results:
            ids = [run["id"] for run in result["runs"]]
            figure = measured(result["key"], ids)
            assert result["verdict"] == figure.verdict, result["key"]
            assert figure.low is not None and figure.high is not None, result["key"]
            assert (result["estimate"], result["low"], result["high"]) == tuple(
                float(_fixed(value, digits)) for value in (figure.value, figure.low, figure.high)
            ), result["key"]
            assert result["n"] == figure.n, result["key"]
            for run in result["runs"]:
                recorded = exports()[run["id"]]["run"]
                assert (run["purpose"], run["commit"]) == (recorded["purpose"], recorded["commit"])
                assert run["model"].startswith(recorded["model_name"])
            first = exports()[ids[0]]
            assert analysis["provisional"] == (
                first["provisional"] or trained_on_provisional(first["run"])
            )
            assert (analysis["dataset"], analysis["dataset_version"]) == (
                first["run"]["dataset"],
                first["run"]["dataset_version"],
            )


def test_every_verdict_of_the_index_is_in_a_summary() -> None:
    summarised = {
        result["key"]
        for name in ("h1", "h2", "h3")
        for analysis in _summary(name)["analyses"]
        for result in analysis["results"]
    }
    verdicts = {
        row.key
        for row in printed_rows()
        if row.verdict and ".1to1." not in row.key  # the 1:1 rows check the rules
    }

    assert verdicts == summarised
    assert len(verdicts) == 4 + 24 + 2

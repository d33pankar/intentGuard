"""Every H1 number the thesis cites follows from the committed exports (EC1a, EC4).

`experiments/h1/compare.py` computes H1's selection, test figures, comparisons,
verdicts and calibration figures from the run exports under `experiments/` (H1's own,
and the Phase 1 final runs the frozen benchmark's reproductions repeat). This test
computes them again and holds:

- `experiments/h1/results/comparisons.json` to what the exports give, byte for byte;
- the tables of the H1 section of `docs/benchmark-results.md` to what the document
  renders;
- the prose of that section to the document claim by claim: each sentence that cites
  a figure, a count or a verdict is rendered here from the cells it names (and the
  conditions its words state are checked), and once those are taken out no number and
  no verdict word is left, the protocol's own constants aside;
- every line of the section that names `wts-calls` or its models to say provisional;
- the quoted expectation to the protocol's, word for word;
- every run id the section cites to a committed export;
- the selection written in `experiments/h1/README.md` before the final runs to the
  protocol's rule over the grid's recorded val figures;
- the verdict rule at its boundaries, and the selection's tie-breaks.
"""

from __future__ import annotations

import importlib.util
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[4]
COMPARE = REPO / "experiments" / "h1" / "compare.py"
README = REPO / "experiments" / "h1" / "README.md"
REPORT = REPO / "docs" / "benchmark-results.md"
HEADING = "## 2026-11-22, H1:"
BEGIN = re.compile(r"<!-- h1-tables:begin[^>]*-->\n")
END = "<!-- h1-tables:end -->"
RUN_ID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")
# A figure as prose writes one: a signed decimal, an integer (with thousands commas) or
# a fraction, standing alone (not part of `EC4`, `v1`, `ADR-0031` or a commit hash).
NUMBER = re.compile(r"(?<![\w.\-/])-?\d+(?:,\d{3})*(?:\.\d+)?(?:/\d+)?(?![\w/])")
VERDICT_WORDS = re.compile(r"\b(?:supported|inconclusive)\b")
CODE = re.compile(r"`[^`]*`")
# The protocol's own constants, which the prose may name as written.
PROTOCOL = (
    "Phase 1",
    "threshold 0.5",
    "review band 0.4 to 0.6",
    "Intervals are 95%",
    "10,000 resamples, seed 0",
)
PROVISIONAL_NAMES = ("wts-calls", "h1-calls")


@pytest.fixture(scope="module")
def compare() -> ModuleType:
    spec = importlib.util.spec_from_file_location("h1_compare", COMPARE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def document(compare: ModuleType) -> dict[str, Any]:
    runs = compare.load_exports((compare.RESULTS, *compare.ELSEWHERE))
    built: dict[str, Any] = compare.build(runs)
    return built


def _section() -> str:
    text = REPORT.read_text(encoding="utf-8")
    start = text.index(HEADING)
    end = text.find("\n## ", start + len(HEADING))
    return text[start:] if end == -1 else text[start:end]


def _split(section: str) -> tuple[str, str]:
    """The generated tables, and the rest of the section."""
    begin = BEGIN.search(section)
    assert begin is not None, "the H1 section holds its generated tables"
    end = section.index(END, begin.end())
    return section[begin.end() : end], section[: begin.start()] + section[end + len(END) :]


def _quoted(text: str) -> str:
    return " ".join(line[1:].strip() for line in text.splitlines() if line.startswith(">"))


def _prose(text: str) -> str:
    """The prose without its heading line and its quotation, one space between words."""
    lines = text.splitlines()[1:]
    return " ".join(" ".join(line for line in lines if not line.startswith(">")).split())


def _units(section: str) -> list[str]:
    """Each table row, heading, bullet and paragraph of the section, quotations aside."""
    units: list[str] = []
    current: list[str] = []
    for line in section.splitlines():
        starts = line.startswith(("|", "#", "- ")) or not line.strip() or line.startswith(">")
        if starts and current:
            units.append(" ".join(current))
            current = []
        if line.startswith(("|", "#")):
            units.append(line)
        elif line.strip() and not line.startswith(">"):
            current.append(line.strip())
    if current:
        units.append(" ".join(current))
    return units


# Figures as the prose writes them.


def _f(value: float) -> str:
    return f"{value:.3f}"


def _ci(figure: Mapping[str, Any]) -> str:
    return f"{_f(figure['estimate'])} [{_f(figure['low'])}, {_f(figure['high'])}]"


def _share(figure: Mapping[str, Any]) -> str:
    return f"{figure['k']}/{figure['n']}"


def _p(value: float) -> str:
    return "p < 0.001" if value < 1e-3 else f"p = {value:.3f}"


def _verdict_claims(analyses: Sequence[Mapping[str, Any]]) -> list[str]:
    claims = []
    for item in analyses:
        mark = " (provisional)" if item["provisional"] else ""
        for other, result in item["comparisons"].items():
            test = result["mcnemar"]
            claims.append(
                f"- `{item['dataset']}`{mark}, SetFit against `{other}`: "
                f"**{result['verdict']}**{mark}, macro-F1 difference "
                f"{_ci(result['macro_f1_difference'])}; SetFit alone right on "
                f"{test['setfit_only']} items, `{other}` alone on {test['other_only']} "
                f"({_p(test['p_value'])})."
            )
    return claims


def _frozen_claims(frozen: Mapping[str, Any], calls: Mapping[str, Any]) -> list[str]:
    models = frozen["models"]
    f1 = {key: models[key]["macro_f1"]["estimate"] for key in models}
    differences = [result["macro_f1_difference"] for result in frozen["comparisons"].values()]
    assert all(d["low"] <= 0 <= d["high"] for d in differences), "both intervals hold zero"
    verdicts = [result["verdict"] for result in frozen["comparisons"].values()]
    assert verdicts == ["inconclusive", "inconclusive"], "its first part held"
    return [
        f"SetFit's macro F1 is {_f(f1['setfit'])} against {_f(f1['baseline'])} for "
        f"`baseline` and {_f(f1['zeroshot/direct'])} for `zeroshot/direct`, but on "
        f"{models['setfit']['n']} test items both intervals hold zero",
        f"learns this version's label rule from {calls['selection']['train_items']} training calls",
        f"{calls['items']} calls written and labelled blind by models",
        "Its first part held: the frozen benchmark ended "
        f"{verdicts[0]} against `baseline` and {verdicts[1]} against `zeroshot/direct`.",
    ]


def _expectation_claims(frozen: Mapping[str, Any], calls: Mapping[str, Any]) -> list[str]:
    here = {key: calls["models"][key]["macro_f1"]["estimate"] for key in calls["models"]}
    there = {key: frozen["models"][key]["macro_f1"]["estimate"] for key in frozen["models"]}
    builtins = ("baseline", "zeroshot/direct")
    assert all(abs(here[key] - there[key]) < 0.1 for key in builtins), "near"
    assert min(here["tfidf"], here["setfit"]) > max(here[key] for key in builtins)
    return [
        f"on `wts-calls` (provisional) `baseline` scored {_f(here['baseline'])} and "
        f"`zeroshot/direct` {_f(here['zeroshot/direct'])}, near their frozen-benchmark "
        f"figures ({_f(there['baseline'])} and {_f(there['zeroshot/direct'])}); only the "
        "two models trained on `wts-calls` ran high."
    ]


def _polite_claims(frozen: Mapping[str, Any], calls: Mapping[str, Any]) -> list[str]:
    def polite(item: Mapping[str, Any], key: str) -> Mapping[str, Any]:
        figure: Mapping[str, Any] = item["models"][key]["polite_deflection"]
        return figure

    assert polite(frozen, "setfit")["k"] == polite(frozen, "baseline")["k"], "equal"
    assert polite(calls, "tfidf")["k"] == polite(calls, "setfit")["k"], "also"
    counts = []
    for item in (frozen, calls):
        n = polite(item, "setfit")["n"]
        assert item["polite_deflection_gold"] == {"UNCERTAIN": n}, "every item gold UNCERTAIN"
        counts.append(f"{item['polite_deflection_gold']['UNCERTAIN']} of {n}")
    return [
        f"On the frozen benchmark SetFit gets {_share(polite(frozen, 'setfit'))}, equal to "
        f"`baseline` {_share(polite(frozen, 'baseline'))}, against `zeroshot/direct` "
        f"{_share(polite(frozen, 'zeroshot/direct'))} and `tfidf` "
        f"{_share(polite(frozen, 'tfidf'))}.",
        f"On `wts-calls` (provisional) SetFit gets {_share(polite(calls, 'setfit'))} against "
        f"`baseline` {_share(polite(calls, 'baseline'))} and `zeroshot/direct` "
        f"{_share(polite(calls, 'zeroshot/direct'))}, and `tfidf` also "
        f"{_share(polite(calls, 'tfidf'))}.",
        f"Every polite-deflection item is gold UNCERTAIN ({counts[0]} and {counts[1]})",
    ]


def _stop_claims(frozen: Mapping[str, Any], calls: Mapping[str, Any]) -> list[str]:
    stops = {
        (item["dataset"], key): item["models"][key]["false_stop"]
        for item in (frozen, calls)
        for key in ("zeroshot/direct", "setfit")
    }
    assert all(stops[(d["dataset"], "setfit")]["k"] == 0 for d in (frozen, calls)), "none"
    assert all(stops[(d["dataset"], "zeroshot/direct")]["k"] > 0 for d in (frozen, calls))
    return [
        "`zeroshot/direct` stops interested customers: "
        f"{_share(stops[(frozen['dataset'], 'zeroshot/direct')])} on the frozen benchmark and "
        f"{_share(stops[(calls['dataset'], 'zeroshot/direct')])} on `wts-calls` "
        f"(provisional). SetFit stops none: {_share(stops[(frozen['dataset'], 'setfit')])} "
        f"and {_share(stops[(calls['dataset'], 'setfit')])}."
    ]


def _exploratory_claims(frozen: Mapping[str, Any], calls: Mapping[str, Any]) -> list[str]:
    def f1(item: Mapping[str, Any], key: str) -> float:
        value: float = item["models"][key]["macro_f1"]["estimate"]
        return value

    assert f1(frozen, "tfidf") < f1(frozen, "baseline"), "below"
    assert f1(calls, "tfidf") > f1(calls, "baseline"), "above"
    gains = [
        item["exploratory"]["setfit_vs_tfidf"]["macro_f1_difference"] for item in (frozen, calls)
    ]
    assert all(gain["estimate"] > 0 for gain in gains), "exceeds"
    return [
        f"is below `baseline` on the frozen benchmark ({_f(f1(frozen, 'tfidf'))}, from "
        f"{frozen['selection']['train_items']} training calls) and above it on `wts-calls` "
        f"(provisional; {_f(f1(calls, 'tfidf'))}, from {calls['selection']['train_items']}).",
        f"SetFit's macro F1 exceeds `tfidf`'s by {_ci(gains[0])} on the frozen benchmark and "
        f"by {_ci(gains[1])} on `wts-calls` (provisional)",
    ]


def _selection_claims(frozen: Mapping[str, Any], calls: Mapping[str, Any]) -> list[str]:
    def chosen(item: Mapping[str, Any]) -> Mapping[str, Any]:
        selection = item["selection"]
        point: Mapping[str, Any] = next(
            p for p in selection["points"] if p["version"] == selection["selected"]
        )
        return point

    point = chosen(frozen)
    siblings = [
        p["macro_f1"]
        for p in frozen["selection"]["points"]
        if p["base_model"] == point["base_model"]
        and p["num_iterations"] == point["num_iterations"]
        and p["version"] != point["version"]
    ]
    return [
        f"the selected frozen-benchmark point led val at {_f(point['macro_f1'])} while "
        f"another seed of the same point scored {_f(min(siblings))}, and its test macro F1 "
        f"is {_f(frozen['models']['setfit']['macro_f1']['estimate'])}.",
        f"On `wts-calls` (provisional) the selected point went from "
        f"{_f(chosen(calls)['macro_f1'])} on val to "
        f"{_f(calls['models']['setfit']['macro_f1']['estimate'])} on test.",
    ]


def _transfer_claims(document: Mapping[str, Any], frozen: Mapping[str, Any]) -> list[str]:
    transfer = document["transfer"]
    own = frozen["models"]["setfit"]["macro_f1"]["estimate"]
    assert abs(transfer["macro_f1"]["estimate"] - own) < 0.02, "level with"
    return [
        f"scores the frozen benchmark's gold-labelled test items at {_ci(transfer['macro_f1'])} "
        f"macro F1 ({_share(transfer['accuracy'])} correct), level with the model trained on "
        f"the frozen benchmark itself ({_f(own)})."
    ]


def _calibration_claims(items: Sequence[Mapping[str, Any]]) -> list[str]:
    def brier(model: str) -> Mapping[str, Any]:
        found: Mapping[str, Any] = next(i["brier"] for i in items if i["model"] == model)
        return found

    def drop(item: Mapping[str, Any]) -> float:
        value: float = item["brier"]["before"]["estimate"] - item["brier"]["after"]["estimate"]
        return value

    assert all(drop(item) > 0 for item in items), "lowered every model's"
    assert min(items, key=drop)["model"] == "h1-synthetic-tfidf", "least"
    assert max(items, key=drop)["model"] == "h1-calls-tfidf", "most"

    def moved(model: str) -> str:
        figure = brier(model)
        return f"{_f(figure['before']['estimate'])} to {_f(figure['after']['estimate'])}"

    scored = [item["scored"] for item in items]
    return [
        "Isotonic fits lowered the out-of-fold Brier score of every model, least for the "
        f"frozen benchmark's `tfidf` ({moved('h1-synthetic-tfidf')}) and most for the "
        f"`wts-calls` `tfidf` (provisional; {moved('h1-calls-tfidf')}); the SetFit models "
        f"went from {moved('h1-synthetic-setfit')} on the frozen benchmark and from "
        f"{moved('h1-calls-setfit')} on `wts-calls` (provisional).",
        f"On {min(scored)} to {max(scored)} scored items every interval is wide.",
    ]


def claims(document: Mapping[str, Any]) -> list[str]:
    """Every sentence of the prose that cites a figure, rendered from the document."""
    analyses = {item["dataset"]: item for item in document["analyses"]}
    frozen, calls = analyses["wts-synthetic"], analyses["wts-calls"]
    return [
        *_verdict_claims(document["analyses"]),
        *_frozen_claims(frozen, calls),
        *_expectation_claims(frozen, calls),
        *_polite_claims(frozen, calls),
        *_stop_claims(frozen, calls),
        *_exploratory_claims(frozen, calls),
        *_selection_claims(frozen, calls),
        *_transfer_claims(document, frozen),
        *_calibration_claims(document["calibrations"]),
    ]


def test_comparisons_are_what_the_exports_give(
    compare: ModuleType, document: dict[str, Any]
) -> None:
    assert compare.OUT.read_text(encoding="utf-8") == compare.dumps(document)


def test_the_report_tables_are_rendered_from_the_exports(
    compare: ModuleType, document: dict[str, Any]
) -> None:
    tables, _ = _split(_section())
    assert tables == compare.markdown(document)


def test_every_claim_of_the_prose_is_its_cells(document: dict[str, Any]) -> None:
    _, rest = _split(_section())
    prose = _prose(rest)
    missing = [claim for claim in claims(document) if claim not in prose]
    assert missing == []


def test_the_prose_cites_nothing_else(document: dict[str, Any]) -> None:
    _, rest = _split(_section())
    prose = _prose(rest)
    for claim in claims(document):
        prose = prose.replace(claim, " ")
    prose = CODE.sub(" ", prose)
    for constant in PROTOCOL:
        prose = prose.replace(constant, " ")
    assert NUMBER.findall(prose) == []
    assert VERDICT_WORDS.findall(prose) == []


def test_every_line_naming_wts_calls_says_provisional() -> None:
    bare = [
        unit
        for unit in _units(_section())
        if any(name in unit for name in PROVISIONAL_NAMES) and "provisional" not in unit
    ]
    assert bare == []


def test_the_expectation_is_quoted_as_the_protocol_wrote_it() -> None:
    readme = README.read_text(encoding="utf-8")
    start = readme.index("## Expectation (written before the runs)")
    body = readme[start:].split("\n\n", 2)[1]
    _, rest = _split(_section())
    assert _quoted(rest) == " ".join(body.split())


def test_every_cited_run_is_a_committed_export() -> None:
    cited = set(RUN_ID.findall(_section()))
    assert len(cited) > 20
    missing = [
        run for run in sorted(cited) if not list(REPO.glob(f"experiments/*/results/{run}.json"))
    ]
    assert missing == []


def test_the_verdicts_follow_the_protocol(document: dict[str, Any]) -> None:
    for analysis in document["analyses"]:
        for result in analysis["comparisons"].values():
            difference = result["macro_f1_difference"]
            assert difference["resamples"] == 10_000 and difference["seed"] == 0
            expected = (
                "supported"
                if difference["low"] > 0
                else "not supported"
                if difference["high"] < 0
                else "inconclusive"
            )
            assert result["verdict"] == expected
        assert "verdict" not in analysis["exploratory"]["setfit_vs_tfidf"]


@pytest.mark.parametrize(
    ("low", "high", "verdict"),
    [
        (0.0, 0.3, "inconclusive"),  # a bound on zero does not exclude it
        (1e-9, 0.3, "supported"),
        (-0.3, 0.0, "inconclusive"),
        (-0.3, -1e-9, "not supported"),
        (-0.1, 0.1, "inconclusive"),
    ],
)
def test_the_verdict_rule_at_its_boundaries(
    compare: ModuleType, low: float, high: float, verdict: str
) -> None:
    assert compare.verdict(low, high) == verdict


def _point(version: str, *grid: int, f1: float, acc: float) -> dict[str, Any]:
    base, pairs, seed = grid
    return {
        "version": version,
        "base_model": ("all-minilm-l6-v2", "paraphrase-multilingual-minilm-l12-v2")[base],
        "num_iterations": pairs,
        "seed": seed,
        "macro_f1": f1,
        "accuracy": acc,
    }


def test_the_selection_tie_breaks(compare: ModuleType) -> None:
    ordered = [
        _point("higher-f1", 1, 20, 2, f1=0.81, acc=0.10),  # macro F1 first, whatever the accuracy
        _point("higher-accuracy", 1, 20, 2, f1=0.80, acc=0.90),
        _point("smaller-base", 0, 20, 2, f1=0.80, acc=0.80),
        _point("fewer-pairs", 1, 5, 2, f1=0.80, acc=0.80),
        _point("lower-seed", 1, 20, 0, f1=0.80, acc=0.80),
        _point("last", 1, 20, 1, f1=0.80, acc=0.80),
    ]
    assert compare.BASE_ORDER == ("all-minilm-l6-v2", "paraphrase-multilingual-minilm-l12-v2")
    for start in range(len(ordered)):
        shuffled = ordered[start:] + ordered[:start]
        assert [p["version"] for p in sorted(shuffled, key=compare._rank)] == [
            p["version"] for p in ordered
        ]


def _train_run(
    point: Mapping[str, Any], *, not_run: bool = False, registered: bool = False
) -> dict[str, Any]:
    figures = {"macro_f1": point["macro_f1"], "accuracy": point["accuracy"]}
    training: dict[str, Any] = {"details": {"seconds": 1.0}, "items": 16, "left_out": ["k"]}
    artifacts: dict[str, Any] = {"training": training}
    if registered:
        artifacts["bundle_sha256"] = "0" * 64
    return {
        "id": f"{point['version']}{'-registered' if registered else ''}",
        "kind": "train",
        "dataset": "wts-synthetic",
        "model_name": "h1-synthetic-setfit",
        "model_version": point["version"],
        "config_path": f"experiments/h1/train-{point['version']}.toml",
        "config": {"train": {key: point[key] for key in ("base_model", "num_iterations", "seed")}},
        "metrics": {"not_run": {"predicted_seconds": 9999}} if not_run else figures,
        "artifacts": artifacts,
    }


def test_the_selection_lists_a_refused_point_and_checks_the_registration(
    compare: ModuleType,
) -> None:
    points = [
        _point(f"b{base}-i{pairs}-s{seed}", base, pairs, seed, f1=0.5 + seed / 10, acc=0.5)
        for base in (0, 1)
        for pairs in (5, 20)
        for seed in (0, 1, 2)
    ]
    refused = "b1-i20-s2"  # the best figures, had it run
    runs = {
        run["id"]: run for run in [_train_run(p, not_run=p["version"] == refused) for p in points]
    }
    best = "b0-i5-s2"  # the highest macro F1 that ran; smaller base and fewer pairs first
    registered = _train_run(next(p for p in points if p["version"] == best), registered=True)
    chosen = compare.selection({**runs, registered["id"]: registered}, "wts-synthetic", "synthetic")
    assert chosen["selected"] == best
    assert [p["not_run"] for p in chosen["points"]].count(True) == 1
    other = _train_run(next(p for p in points if p["version"] == "b0-i5-s1"), registered=True)
    with pytest.raises(compare.ComparisonError, match="is registered, not"):
        compare.selection({**runs, other["id"]: other}, "wts-synthetic", "synthetic")


def test_the_readme_selection_is_the_rule_s(document: dict[str, Any]) -> None:
    text = README.read_text(encoding="utf-8")
    selection = text[text.index("## Selection") :]
    for analysis in document["analyses"]:
        chosen = analysis["selection"]
        line = re.search(rf"^- `{analysis['dataset']}`[^\n]*$", selection, re.MULTILINE)
        assert line is not None, analysis["dataset"]
        assert f"**{chosen['selected']}**" in line.group(0)
        for point in chosen["points"]:
            row = re.search(
                rf"^\| `{analysis['dataset']}` \| \**{re.escape(point['version'])}\** \|([^\n]*)$",
                selection,
                re.MULTILINE,
            )
            assert row is not None, (analysis["dataset"], point["version"])
            cells = [cell.strip() for cell in row.group(1).split("|")]
            if point["not_run"]:
                assert cells[0] == "not run"
            else:
                assert cells[:2] == [f"{point['macro_f1']:.3f}", f"{point['accuracy']:.3f}"]
            assert cells[2] == f"`{point['run']}`"

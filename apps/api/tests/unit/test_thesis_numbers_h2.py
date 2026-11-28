"""Every H2 number the thesis cites follows from the committed exports (EC1b, EC4).

`experiments/h2/compare.py` reads the run exports under `experiments/` (H2's own, the H1
val runs its selections read and the H1 test runs of the same models), computes each
threshold block again from the exported rows with `scoring.thresholds`, as an import
does, and refuses a difference. This test builds that document again and holds:

- `experiments/h2/results/comparisons.json` to it, byte for byte;
- the tables of the H2 section of `docs/benchmark-results.md` to what the document
  renders;
- the prose of that section to the document claim by claim: each sentence that cites a
  figure, a count, a sign or a verdict is rendered here from the cells it names (and the
  conditions its words state are checked), and once those are taken out no number and no
  verdict word is left, the protocol's own constants aside;
- every line of the section that names `wts-calls` or its models to say provisional;
- the quoted expectation to the protocol's, word for word, and the protocol's quotation
  of ADR-0033 to the ADR's;
- every run id the section cites to a committed export, and every config to the settings
  the protocol pins;
- every verdict to the protocol's rule, and `compare.py` to refuse an export whose block
  does not follow from its rows.
"""

from __future__ import annotations

import copy
import importlib.util
import re
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[4]
H2 = REPO / "experiments" / "h2"
COMPARE = H2 / "compare.py"
README = H2 / "README.md"
ADR = REPO / "docs" / "adr" / "0033-cost-sensitive-thresholds.md"
REPORT = REPO / "docs" / "benchmark-results.md"
HEADING = "## 2026-11-22, H2:"
BEGIN = re.compile(r"<!-- h2-tables:begin[^>]*-->\n")
END = "<!-- h2-tables:end -->"
RUN_ID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")
# A figure as prose writes one: a signed decimal, an integer (with thousands commas) or
# a fraction, standing alone (not part of `EC4`, `v1`, `ADR-0033` or a commit hash).
NUMBER = re.compile(r"(?<![\w.\-/])-?\d+(?:,\d{3})*(?:\.\d+)?(?:/\d+)?(?![\w/])")
VERDICT_WORDS = re.compile(r"\b(?:supported|inconclusive)\b")
# A count spelled out is a figure too ("two of its models"). `one` and `zero` are left
# out: the prose uses them as a pronoun ("the loss-chosen one") and as the interval's
# reference point ("excludes zero"); `two-way` and `three-way` name the policies.
WORDS = ("two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven")
NUMBER_WORDS = re.compile(rf"\b(?:{'|'.join(WORDS)}|twelve|twice)\b(?!-way)", re.IGNORECASE)
CODE = re.compile(r"`[^`]*`")
# The protocol's own constants, which the prose may name as written.
PROTOCOL = (
    "of 1, 2, 5 and 10 to 1",
    "a false continue costing 1",
    "a review cost of 0.1, 0.2 or 0.5",
    "Intervals are 95%",
    "2,000 resamples (seed 0)",
    "question 9",
    "1 to 1",
    "Thresholds and bands show four places; every other figure is the four-place value its "
    "run stores, rounded to three places for display",
    # `wts-calls`' status, as H1's protocol and open question 1 state it.
    "kept where two blind model labellers agreed",
    "until two people annotate the version that replaces it",
)
PROVISIONAL_NAMES = ("wts-calls", "h1-calls")
EVEN = 1.0  # the cost ratio at which both objectives choose alike, by construction
POLICY = {"threshold": 0.5, "review_low": 0.4, "review_high": 0.6}


@pytest.fixture(scope="module")
def compare() -> ModuleType:
    spec = importlib.util.spec_from_file_location("h2_compare", COMPARE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def runs(compare: ModuleType) -> dict[str, Any]:
    exports: dict[str, Any] = compare.load_exports((compare.RESULTS, *compare.ELSEWHERE))
    return exports


@pytest.fixture(scope="module")
def document(compare: ModuleType, runs: dict[str, Any]) -> dict[str, Any]:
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
    assert begin is not None, "the H2 section holds its generated tables"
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


def _t(value: float) -> str:
    return f"{value:.4f}"


def _ci(figure: Mapping[str, Any]) -> str:
    return f"{_f(figure['estimate'])} [{_f(figure['low'])}, {_f(figure['high'])}]"


def _k(figure: Mapping[str, Any]) -> str:
    return f"{figure['k']}/{figure['n']}"


def _ratio(value: float) -> str:
    return f"{value:g}:1"


def _closed(summary: Mapping[str, Any]) -> bool:
    return bool(summary["review_low"] == summary["review_high"])


def _span(values: Sequence[int]) -> str:
    """A range of counts as the prose says it: `5 or 6`, `4 to 11`."""
    low, high = min(values), max(values)
    return (
        str(low) if low == high else f"{low} or {high}" if high == low + 1 else f"{low} to {high}"
    )


def _listed(words: Sequence[str]) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def _word(count: int) -> str:
    """A small count as the prose spells it."""
    assert 2 <= count <= len(WORDS) + 1, count
    return WORDS[count - 2]


def _mark(item: Mapping[str, Any]) -> str:
    return " (provisional)" if item["provisional"] else ""


def _named(item: Mapping[str, Any]) -> str:
    return f"`{item['dataset']}` v{item['version']}{_mark(item)}"


def _model(item: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    found: Mapping[str, Any] = next(m for m in item["models"] if m["key"] == key)
    return found


def _uneven(result: Mapping[str, Any], part: str = "primary") -> list[Mapping[str, Any]]:
    return [pair for pair in result[part] if pair["cost_ratio"] != EVEN]


def _tally(item: Mapping[str, Any], part: str) -> str:
    counts = item["verdicts"]["primary" if part == "primary" else "extension"]
    mark = _mark(item)
    return (
        f"{counts['supported']} **supported**{mark}, {counts['inconclusive']} "
        f"**inconclusive**{mark}, {counts['not supported']} **not supported**{mark}"
    )


def _verdict_claims(analyses: Sequence[Mapping[str, Any]], label: Any) -> list[str]:
    claims = []
    for item in analyses:
        primary = sum(len(_uneven(result)) for result in item["models"])
        extension = sum(len(result["extension"]) for result in item["models"])
        assert sum(item["verdicts"]["primary"].values()) == primary
        assert sum(item["verdicts"]["extension"].values()) == extension
        claims.append(
            f"- {_named(item)}: in the primary analysis, of its {primary} comparisons beside "
            f"the 1 to 1 rows, {_tally(item, 'primary')}; in the extension, of its {extension} "
            f"comparisons, {_tally(item, 'extension')}."
        )
        for result in item["models"]:
            for pair in _uneven(result):
                if pair["verdict"] != "supported":
                    continue
                claims.append(
                    f"- **supported**{_mark(item)}: {label(result, item)} at "
                    f"{_ratio(pair['cost_ratio'])}, loss minus accuracy "
                    f"{_ci(pair['difference'])}, the loss-chosen threshold "
                    f"{_t(pair['expected_loss']['threshold'])} against the accuracy-chosen "
                    f"{_t(pair['accuracy']['threshold'])}."
                )
    even = [
        pair["difference"]
        for item in analyses
        for result in item["models"]
        for pair in result["primary"]
        if pair["cost_ratio"] == EVEN
    ]
    assert all(d == {"estimate": 0.0, "low": 0.0, "high": 0.0} for d in even), "exactly 0"
    claims.append(
        f"Each of the {len(even)} rows at 1 to 1 has the difference {_ci(even[0])}, as the "
        "protocol fixed before the runs."
    )
    return claims


def _expectation_claims(
    frozen: Mapping[str, Any], calls: Mapping[str, Any], label: Any
) -> list[str]:
    val = frozen["val"]
    judged = val["stop_or_continue"] - val["guard_decided"]
    candidates = sorted(result["candidates"] for result in frozen["models"])
    assert candidates[-1] <= 7, "at most seven"
    tied = max(
        pair[by]["tied"]
        for result in frozen["models"]
        for pair in result["primary"]
        for by in ("expected_loss", "accuracy")
    )
    counts = frozen["verdicts"]["primary"]
    assert counts["inconclusive"] == sum(counts.values()), "all inconclusive"
    separated = [
        result
        for result in frozen["models"]
        if all(
            pair[by]["val_loss"] == 0.0
            and pair["expected_loss"]["threshold"] == pair["accuracy"]["threshold"]
            for pair in result["primary"]
            for by in ("expected_loss", "accuracy")
        )
    ]
    other = [result for result in frozen["models"] if result not in separated]
    assert len(other) == 1
    differs = [
        pair
        for pair in other[0]["primary"]
        if pair["expected_loss"]["threshold"] != pair["accuracy"]["threshold"]
    ]
    assert all(p["difference"]["low"] <= 0 <= p["difference"]["high"] for p in differs)
    calls_judged = calls["val"]["stop_or_continue"] - calls["val"]["guard_decided"]
    calls_candidates = sorted(result["candidates"] for result in calls["models"])
    assert calls["verdicts"]["primary"]["supported"] > 0
    assert frozen["verdicts"]["primary"]["supported"] == 0
    return [
        f"The frozen val split had {val['stop_or_continue']} stop-or-continue items, "
        f"{val['guard_decided']} of them decided by a guard, and the calibrated scores of the "
        f"other {judged} gave {_span(candidates)} candidate thresholds per "
        "model: at most seven, as expected.",
        f"Most did not tie: a chosen threshold shared its val loss with at most {tied - 1} "
        "other candidate.",
        f"The frozen benchmark ended **inconclusive** in all {sum(counts.values())} "
        "comparisons beside the 1 to 1 rows, as expected, though not through ties.",
        f"For {len(separated)} of its {len(frozen['models'])} models val separated those "
        f"{judged} items perfectly (val loss {_f(0.0)} under both objectives at every ratio), "
        "so both objectives chose the same threshold at every ratio and the test difference "
        "was 0.",
        f"Only {label(other[0], frozen)} chose differently, at "
        f"{_listed([_ratio(p['cost_ratio']) for p in differs])}, and its test differences "
        f"({'; '.join(_ci(p['difference']) for p in differs)}) all hold zero.",
        f"`wts-calls` (provisional) gave {calls_judged} items that can move a threshold and "
        f"{_span(calls_candidates)} "
        "candidates per model, and the only **supported** verdicts (provisional).",
    ]


def _trade_claims(calls: Mapping[str, Any]) -> list[str]:
    baseline = _model(calls, "baseline")
    pairs = [pair for pair in _uneven(baseline) if pair["verdict"] == "supported"]
    loss = {(p["expected_loss"]["threshold"], _k(p["expected_loss"]["false_stop"])) for p in pairs}
    accuracy = {(p["accuracy"]["threshold"], _k(p["accuracy"]["false_stop"])) for p in pairs}
    assert len(loss) == len(accuracy) == 1, "the same thresholds at those ratios"
    pair = pairs[0]
    mine, theirs = pair["expected_loss"], pair["accuracy"]
    assert mine["false_stop"]["k"] == 0, "none"
    guards = baseline["guard_decided"]
    # The guards' items are all stops of gold-DISENGAGED items: an opt-out stops (a bare
    # reply would be a review), and none is a false stop.
    assert (guards["review"], guards["false_stop"], guards["false_continue"]) == (0, 0, 0)
    disengaged = mine["false_continue"]["n"]
    assert disengaged == calls["test"]["disengaged"]
    return [
        f"On `wts-calls` (provisional) at {_listed([_ratio(p['cost_ratio']) for p in pairs])}, "
        f"`baseline`'s loss-chosen threshold ({_t(mine['threshold'])}) stops none of the "
        f"{mine['false_stop']['n']} gold-INTERESTED test items ({_k(mine['false_stop'])}) where "
        f"the accuracy-chosen one ({_t(theirs['threshold'])}) stops "
        f"{_k(theirs['false_stop'])}, at the price of {_k(mine['false_continue'])} false "
        f"continues against {_k(theirs['false_continue'])}.",
        f"The rates' denominators count the items a guard decided (the protocol): the opt-out "
        f"guard stops {guards['n']} of the {disengaged} gold-DISENGAGED test items under every "
        f"policy, so the loss-chosen threshold's {mine['false_continue']['k']} false continues "
        f"are {mine['false_continue']['k']} of the {disengaged - guards['n']} the model judged.",
    ]


def _plain(result: Mapping[str, Any], item: Mapping[str, Any], label: Any) -> str:
    name: str = label(result, {**item, "provisional": False})
    return name


def _open_bands(result: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [p["expected_loss"] for p in result["extension"] if not _closed(p["expected_loss"])]


def _uncertain_claims(frozen: Mapping[str, Any], calls: Mapping[str, Any], label: Any) -> list[str]:
    def accuracy_reviews(item: Mapping[str, Any]) -> int:
        found: set[int] = {
            pair["accuracy"]["uncertain"]["review"]
            for result in item["models"]
            for pair in [*result["primary"], *result["extension"]]
        }
        assert len(found) == 1, "every accuracy-chosen policy"
        return found.pop()

    opened = [result for result in calls["models"] if _open_bands(result)]
    reviewed = [band["uncertain"]["review"] for r in opened for band in _open_bands(r)]
    n = calls["test"]["uncertain"]
    assert 2 * min(reviewed) > n, "most of them"
    single = [result for result in frozen["models"] if _open_bands(result)]
    assert len(single) == 1, "only one"
    bands = {band["uncertain"]["review"] for band in _open_bands(single[0])}
    assert len(bands) == 1
    m = frozen["test"]["uncertain"]
    return [
        "The loss these bands are judged by leaves the gold-UNCERTAIN items out (ADR-0033), "
        "and the open bands review most of them: on `wts-calls` (provisional) the open "
        f"loss-chosen bands of {_listed([_plain(r, calls, label) for r in opened])} review "
        f"{_span(reviewed)} of its {n} gold-UNCERTAIN test items, where every accuracy-chosen "
        f"policy reviews {accuracy_reviews(calls)} (the bare replies); on the frozen benchmark "
        f"only {_plain(single[0], frozen, label)}'s loss-chosen band is open, reviewing "
        f"{bands.pop()}/{m} against {accuracy_reviews(frozen)}/{m}."
    ]


def _extension_claims(frozen: Mapping[str, Any], calls: Mapping[str, Any]) -> list[str]:
    baseline = _model(calls, "baseline")
    cheap = [pair for pair in baseline["extension"] if pair["review_cost"] == 0.1]
    bands = {(p["expected_loss"]["review_low"], p["expected_loss"]["review_high"]) for p in cheap}
    reviews = {_k(p["expected_loss"]["review"]) for p in cheap}
    assert len(bands) == len(reviews) == 1, "at every ratio"
    low, high = bands.pop()
    both = [result for item in (frozen, calls) for result in item["models"]]
    assert all(_closed(pair["accuracy"]) for result in both for pair in result["extension"])
    assert all(
        _closed(pair["expected_loss"])
        for result in both
        for pair in result["extension"]
        if (pair["cost_ratio"], pair["review_cost"]) == (EVEN, 0.5)
    )
    counts = calls["verdicts"]
    return [
        f"On `wts-calls` (provisional) {counts['extension']['supported']} of the "
        f"{sum(counts['extension'].values())} extension comparisons are **supported** "
        f"(provisional), against {counts['primary']['supported']} of "
        f"{sum(counts['primary'].values())} in the primary analysis, and on the frozen "
        f"benchmark {frozen['verdicts']['extension']['supported']} of "
        f"{sum(frozen['verdicts']['extension'].values())}.",
        f"`baseline`'s loss-chosen band [{_t(low)}, {_t(high)}) at a review cost of 0.1 sends "
        f"{reviews.pop()} of the stop-or-continue test items to review at every ratio "
        "(provisional).",
        "Every accuracy-chosen band here is closed, the two-way accuracy threshold, and at "
        "1:1 with a review cost of 0.5 every loss-chosen band is closed too.",
    ]


def _analytic_claims(frozen: Mapping[str, Any], calls: Mapping[str, Any]) -> list[str]:
    def sides(item: Mapping[str, Any]) -> tuple[int, int, int, int]:
        found = []
        for result in item["models"]:
            mine = {
                r["cost_ratio"]: r["analytic"]["test_loss"]["estimate"] for r in result["analytic"]
            }
            for pair in _uneven(result):
                found.append(
                    mine[pair["cost_ratio"]] - pair["expected_loss"]["test_loss"]["estimate"]
                )
        below = sum(1 for d in found if d < 0)
        equal = sum(1 for d in found if d == 0)
        return below, equal, len(found) - below - equal, len(found)

    b, e, a, n = sides(frozen)
    assert all(
        r["analytic"]["threshold"] == 0.5
        for i in (frozen, calls)
        for x in i["models"]
        for r in x["analytic"]
        if r["cost_ratio"] == EVEN
    )
    cb, ce, ca, cn = sides(calls)
    return [
        f"Above 1 to 1 its test loss was below the loss-chosen threshold's in {b} of the {n} "
        f"model and ratio pairs of the frozen benchmark, equal in {e} and above in {a}; on "
        f"`wts-calls` (provisional) below in {cb} of {cn}, equal in {ce} and above in {ca}."
    ]


def _tie_claims(frozen: Mapping[str, Any], calls: Mapping[str, Any], label: Any) -> list[str]:
    def on(item: Mapping[str, Any]) -> list[tuple[str, int]]:
        found = []
        for result in item["models"]:
            row = next(r for r in result["analytic"] if r["cost_ratio"] == EVEN)
            if row["on_threshold"]:
                found.append((_plain(result, item, label), row["on_threshold"]))
        return found

    others = [
        r["on_threshold"]
        for item in (frozen, calls)
        for result in item["models"]
        for r in result["analytic"]
        if r["cost_ratio"] != EVEN
    ]
    assert not any(others), "at no other ratio"
    here, there = on(frozen), on(calls)
    total = sum(count for _, count in [*here, *there])
    return [
        f"At 1:1 the analytic threshold ({_t(0.5)}) is exactly the calibrated score of {total} "
        "model-judged test items, on isotonic steps at that value ("
        f"{_listed([f'{name} {count}' for name, count in here])} on the frozen benchmark; "
        f"{_listed([f'{name} {count}' for name, count in there])} on `wts-calls`, "
        "provisional): the engine continues a score at or over the threshold, which gives the "
        "figures shown, so these rows turn on that convention; at no other ratio does a judged "
        "item sit on it."
    ]


def _calibration_claims(calls: Mapping[str, Any], label: Any) -> list[str]:
    setfit = _model(calls, "setfit")
    assert all(pair["expected_loss"]["val_loss"] == 0.0 for pair in setfit["primary"])
    tests = [pair["expected_loss"]["test_loss"]["estimate"] for pair in setfit["primary"]]
    return [
        f"{label(setfit, calls)} reached a val loss of {_f(0.0)} at every ratio, on scores "
        f"calibrated on that same val split, and {_f(min(tests))} to {_f(max(tests))} on test."
    ]


def _multiplicity_claims(calls: Mapping[str, Any]) -> list[str]:
    supported = [
        result["key"]
        for result in calls["models"]
        for pair in _uneven(result)
        if pair["verdict"] == "supported"
    ]
    assert supported.count("baseline") == 2
    return [
        f"the {len(supported)} **supported** verdicts on `wts-calls` (provisional) are "
        f"{len(supported)} of {sum(calls['verdicts']['primary'].values())}, and "
        f"{supported.count('baseline')} of them are `baseline`'s at two ratios, so they are "
        "not independent."
    ]


def _sign_claims(analyses: Sequence[Mapping[str, Any]]) -> list[str]:
    pairs = [pair for item in analyses for result in item["models"] for pair in _uneven(result)]
    differ = [p for p in pairs if p["expected_loss"]["threshold"] != p["accuracy"]["threshold"]]
    assert all(p["difference"]["estimate"] < 0 for p in differ), "the lower test loss"
    assert all(p["difference"]["estimate"] <= 0 for p in pairs), "none above zero"
    holding = [p for p in differ if p["difference"]["low"] <= 0 <= p["difference"]["high"]]
    assert 2 * len(holding) > len(differ), "most of their intervals hold zero"
    return [
        f"Wherever the two objectives chose different thresholds ({len(differ)} of the "
        f"{len(pairs)} comparisons beside the 1 to 1 rows, on both datasets), the loss-chosen "
        "one had the lower test loss, and no difference was above zero; most of their "
        "intervals hold zero."
    ]


def _intro_claims(analyses: Sequence[Mapping[str, Any]]) -> list[str]:
    configs = sum(len(item["models"]) for item in analyses)
    assert configs == len(list(H2.glob("*.toml")))
    return [f"was committed with its {_word(configs)} configs before any H2 run."]


def _support_claims(calls: Mapping[str, Any]) -> list[str]:
    models = {
        result["key"]
        for result in calls["models"]
        for pair in _uneven(result)
        if pair["verdict"] == "supported"
    }
    return [
        f"On `wts-calls` (provisional) its support rests on model-written calls and "
        f"{_word(len(models))} of its models, and says nothing yet about people's calls."
    ]


def _rows_claims(analyses: Sequence[Mapping[str, Any]]) -> list[str]:
    results = [result for item in analyses for result in item["models"]]
    assert all(result["same_rows_as_h1"] for result in results)
    return [
        f"Each of the {len(results)} final runs scored the same rows as H1's test run of its "
        "model, item for item: H2 changed the decision, not the scores."
    ]


def claims(document: Mapping[str, Any], label: Any) -> list[str]:
    """Every sentence of the prose that cites a figure, rendered from the document."""
    analyses = {item["dataset"]: item for item in document["analyses"]}
    frozen, calls = analyses["wts-synthetic"], analyses["wts-calls"]
    return [
        *_intro_claims(document["analyses"]),
        *_verdict_claims(document["analyses"], label),
        *_support_claims(calls),
        *_expectation_claims(frozen, calls, label),
        *_trade_claims(calls),
        *_extension_claims(frozen, calls),
        *_uncertain_claims(frozen, calls, label),
        *_analytic_claims(frozen, calls),
        *_tie_claims(frozen, calls, label),
        *_calibration_claims(calls, label),
        *_multiplicity_claims(calls),
        *_sign_claims(document["analyses"]),
        *_rows_claims(document["analyses"]),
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


def test_every_claim_of_the_prose_is_its_cells(
    compare: ModuleType, document: dict[str, Any]
) -> None:
    _, rest = _split(_section())
    prose = _prose(rest)
    missing = [claim for claim in claims(document, compare.label) if claim not in prose]
    assert missing == []


def test_the_prose_cites_nothing_else(compare: ModuleType, document: dict[str, Any]) -> None:
    _, rest = _split(_section())
    prose = _prose(rest)
    for claim in claims(document, compare.label):
        prose = prose.replace(claim, " ")
    prose = CODE.sub(" ", prose)
    for constant in PROTOCOL:
        prose = prose.replace(constant, " ")
    assert NUMBER.findall(prose) == []
    assert NUMBER_WORDS.findall(prose) == []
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


def test_the_protocol_quotes_adr_0033_as_written() -> None:
    adr = ADR.read_text(encoding="utf-8")
    start = adr.index("## For the H2 protocol to quote")
    readings = adr[start : adr.index("\n## ", start + 1)].split("\n", 2)[2]
    readme = README.read_text(encoding="utf-8")
    begin = readme.index("## ADR-0033's readings")
    section = readme[begin : readme.index("\n## ", begin + 1)]
    quoted = "\n".join(
        line[2:] if line.startswith("> ") else line[1:]
        for line in section.splitlines()
        if line.startswith(">")
    )
    assert " ".join(quoted.split()) == " ".join(readings.split())


def test_every_cited_run_is_a_committed_export(document: dict[str, Any]) -> None:
    cited = set(RUN_ID.findall(_section()))
    runs = {
        result[key]
        for item in document["analyses"]
        for result in item["models"]
        for key in ("source_run", "selection_run", "test_run")
    }
    assert runs <= cited, "every run of the analysis is cited"
    missing = [
        run for run in sorted(cited) if not list(REPO.glob(f"experiments/*/results/{run}.json"))
    ]
    assert missing == []


def test_every_config_pins_the_protocol_s_settings(
    compare: ModuleType, document: dict[str, Any]
) -> None:
    readme = README.read_text(encoding="utf-8")
    configs = sorted(H2.glob("*.toml"))
    assert len(configs) == len(compare.DATASETS) * len(compare.MODELS)
    sources = {result["source_run"] for item in document["analyses"] for result in item["models"]}
    for path in configs:
        config = tomllib.loads(path.read_text(encoding="utf-8"))
        assert config["kind"] == "threshold" and config["seed"] == compare.SEED, path.name
        assert config["thresholds"] == compare.SETTINGS, path.name
        assert config["policy"] == POLICY, path.name
        val, test = config["runs"]
        assert (val["split"], test["split"], "source_run" in test) == ("val", "test", False)
        assert val["source_run"] in sources and f"`{val['source_run']}`" in readme, path.name


def _settings_table() -> dict[str, str]:
    """The README's "Settings (pinned)" table, as setting -> value."""
    readme = README.read_text(encoding="utf-8")
    begin = readme.index("## Settings (pinned)")
    section = readme[begin : readme.index("\n## ", begin + 1)]
    rows = {}
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if line.startswith("| `") and len(cells) == 2:
            rows[cells[0]] = cells[1]
    return rows


def _numbers(text: str) -> list[float]:
    return [float(value) for value in re.findall(r"\d+(?:\.\d+)?", text)]


def test_every_config_holds_the_readme_s_settings_table() -> None:
    table = _settings_table()
    ratios = table["`[thresholds]` `cost_ratios`"].split(" (")[0]
    policy = table["`[policy]`"].split(":")[0]
    stated = {
        "cost_ratios": _numbers(ratios),
        "review_costs": _numbers(table["`[thresholds]` `review_costs`"]),
        "objectives": re.findall(r"`([a-z_]+)`", table["`[thresholds]` `objectives`"]),
    }
    seed = int(_numbers(table["`seed`"].split(" (")[0])[0])
    threshold, low, high = _numbers(policy)
    configs = sorted(H2.glob("*.toml"))
    assert configs
    for path in configs:
        config = tomllib.loads(path.read_text(encoding="utf-8"))
        assert config["thresholds"] == stated, path.name
        assert config["seed"] == seed, path.name
        assert config["policy"] == {
            "threshold": threshold,
            "review_low": low,
            "review_high": high,
        }, path.name


def test_the_verdicts_follow_the_protocol(document: dict[str, Any]) -> None:
    for item in document["analyses"]:
        for result in item["models"]:
            for pair in [*result["primary"], *result["extension"]]:
                difference = pair["difference"]
                expected = (
                    "supported"
                    if difference["estimate"] < 0 and difference["high"] < 0
                    else "not supported"
                    if difference["estimate"] > 0 and difference["low"] > 0
                    else "inconclusive"
                )
                assert pair["verdict"] == expected
            assert all("verdict" not in row for row in result["analytic"])


@pytest.mark.parametrize(
    ("estimate", "low", "high", "verdict"),
    [
        (-0.2, -0.3, 0.0, "inconclusive"),  # a bound stored as 0.0 does not exclude zero
        (-0.2, -0.3, -0.0001, "supported"),
        (0.2, 0.0, 0.3, "inconclusive"),
        (0.2, 0.0001, 0.3, "not_supported"),
        (0.0, 0.0, 0.0, "inconclusive"),
    ],
)
def test_the_verdict_rule_at_its_boundaries(
    compare: ModuleType, estimate: float, low: float, high: float, verdict: str
) -> None:
    item = {"difference": {"estimate": estimate, "low": low, "high": high}, "verdict": verdict}
    assert compare._verdict(item) == compare.VERDICT_WORDS[verdict]
    wrong = "supported" if verdict != "supported" else "inconclusive"
    with pytest.raises(compare.ComparisonError, match="not the rule's"):
        compare._verdict({**item, "verdict": wrong})


def test_an_export_whose_block_does_not_follow_from_its_rows_is_refused(
    compare: ModuleType, runs: dict[str, Any], document: dict[str, Any]
) -> None:
    item = document["analyses"][0]
    result = item["models"][0]
    tampered = copy.deepcopy(runs)
    block = tampered[result["test_run"]]["metrics"]["threshold"]
    block["choices"][0]["figures"]["false_stop"] += 1
    with pytest.raises(compare.ComparisonError, match="does not follow from its rows"):
        compare.model(tampered, item["dataset"], "synthetic", result["key"], "baseline")
    tampered = copy.deepcopy(runs)
    tampered[result["selection_run"]]["rows"][0]["score"] += 0.25
    with pytest.raises(compare.ComparisonError, match="not its source's"):
        compare.model(tampered, item["dataset"], "synthetic", result["key"], "baseline")

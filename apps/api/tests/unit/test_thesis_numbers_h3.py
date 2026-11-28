"""Every H3 number the thesis cites follows from the committed exports (EC1c, EC4).

`experiments/h3/compare.py` reads the run exports under `experiments/` (H3's selection and
final run, and H1's calibrate run, whose calibration the scores pass through), computes
both fusion blocks again from their exported texts with `scoring.fusion_runs`, as an
import does, tallies every figure again from the blocks' rows, and refuses a difference.
This test builds that document again, computes the post hoc figures the prose cites from
the same exports, and holds:

- `experiments/h3/results/comparisons.json` to the document, byte for byte;
- the tables of the H3 section of `docs/benchmark-results.md` to what the document
  renders, and the tables of `experiments/h3/README.md`'s result sections to the same
  parts, each in its section, with no other table row there;
- the prose of the H3 section and of the README's results to the document claim by claim:
  each sentence that cites a figure, a count or a verdict is rendered here from the cells
  it names (and the conditions its words state are checked), and once those are taken out
  no number and no verdict word is left, the protocol's own constants aside;
- every line naming `wts-multichannel`, and every verdict, to say provisional;
- the quoted expectation to the protocol's, word for word;
- every run id the section and the README's results cite to a committed export, and the
  config to the settings the protocol and its README pin;
- every verdict to the protocol's rule, and `compare.py` to refuse an export whose block
  does not follow from its texts.
"""

from __future__ import annotations

import copy
import importlib.util
import itertools
import math
import re
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from intentguard.domain.costs import Costs, Outcome, cost_of
from intentguard.domain.decisions import PolicyParams, label_for_score
from intentguard.domain.fusion import LEARNED, WEIGHTED, learned_from_config
from intentguard.domain.labels import Label
from intentguard.scoring.calibration import calibrated, from_params
from intentguard.scoring.fusion_choices import choose_learned, choose_weights
from intentguard.scoring.fusion_runs import (
    PATTERN_CHANNELS,
    SCORE_DIGITS,
    WEIGHT_GRID,
    Case,
    Masked,
    Settings,
    cases_of,
    decide,
    masked,
    policy_of,
    text_of,
)

REPO = Path(__file__).resolve().parents[4]
H3 = REPO / "experiments" / "h3"
COMPARE = H3 / "compare.py"
README = H3 / "README.md"
REPORT = REPO / "docs" / "benchmark-results.md"
HEADING = "## 2026-11-23, H3:"
BEGIN = re.compile(r"<!-- h3-tables:begin[^>]*-->\n")
END = "<!-- h3-tables:end -->"
RESULTS = "## Results\n"
CORRECTIONS = "## Corrections after the runs"
RUN_ID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")
# A figure as prose writes one: a signed decimal, an integer (with thousands commas), a
# percentage or a fraction, standing alone (not part of `EC4`, `v0` or `ADR-0035`).
NUMBER = re.compile(r"(?<![\w.\-/])[-+]?\d+(?:,\d{3})*(?:\.\d+)?%?(?:/\d+)?(?![\w/])")
VERDICT_WORDS = re.compile(r"\b(?:supported|inconclusive|not run)\b")
# A count spelled out is a figure too. `one` and `zero` are left out: the prose uses them
# as a pronoun and as the interval's reference point ("excludes zero").
WORDS = ("two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven")
NUMBER_WORDS = re.compile(rf"\b(?:{'|'.join(WORDS)}|twelve|twice)\b", re.IGNORECASE)
CODE = re.compile(r"`[^`]*`")
# The protocol's own constants, which the prose may name as written.
PROTOCOL = (
    "question 9",
    "open question 1",
    "Every figure is shown as its run stores it, at four places",
    # `wts-multichannel`'s status, as its README and open question 1 state it.
    "kept where two blind model labellers agreed with every label",
    "until two people annotate the version that replaces it",
)
PROVISIONAL_NAMES = ("wts-multichannel",)
VERDICT_MARKS = ("**inconclusive**", "**supported**", "**not supported**", "**not run**")
# The README's result sections and the parts of `compare.py`'s tables each holds.
README_PARTS = {
    "### Selection": ("selection",),
    "### Final": ("runs", "test"),
    "### Verdicts": ("verdicts",),
}
# The cost ratios the prose says the choices were computed again at (`C_FC` = 1).
RATIOS = (1.0, 2.0, 5.0, 10.0, 100.0)
SINGLE = ("call", "email", "form")
DOUBLE = ("call+email", "call+form", "email+form")
FULL = "call+email+form"


@pytest.fixture(scope="module")
def compare() -> ModuleType:
    spec = importlib.util.spec_from_file_location("h3_compare", COMPARE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Its dataclasses read their module's namespace while the class is built.
    sys.modules[spec.name] = module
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


# ---- the post hoc figures, computed from the same exports --------------------------------


@dataclass(frozen=True)
class Route:
    """How a method's test outcomes differ from `average`'s on the stop-or-continue rows."""

    moved: int
    to_review: int
    from_review: int
    new_false_continues: int
    kinds: frozenset[tuple[str, str, str]]  # (case label, `average`'s outcome, the method's)
    false_continues_to_review: int
    right_continues_to_review: int
    by_case: Mapping[str, Fraction]  # each case's cost under the method minus `average`'s


@dataclass(frozen=True)
class PostHoc:
    """Figures outside the protocol's blocks, which the prose cites as post hoc."""

    texts: Mapping[str, tuple[int, int, int, int]]  # band = label, judged, refusals stopped, all
    test_texts: Mapping[str, tuple[int, int]]
    fisher_email_call: float
    routes: Mapping[str, Route]
    grid_false_stops: int  # the most false stops any grid point has on val
    fit_false_stops: Mapping[float, int]  # per value of C, on val
    by_ratio: Mapping[float, tuple[Mapping[str, float], float, Mapping[float, float | None]]]
    cases: int


def _block(runs: Mapping[str, Any], run_id: str) -> Mapping[str, Any]:
    block: Mapping[str, Any] = runs[run_id]["metrics"]["fusion"]
    return block


def _band_reads_label(text: Mapping[str, Any], fitted: Any, params: PolicyParams) -> bool:
    used = round(calibrated(fitted, text["score"]), SCORE_DIGITS)
    return bool(label_for_score(used, params) == text["label"])


def _text_tallies(
    texts: Sequence[Mapping[str, Any]], fitted: Any, params: PolicyParams
) -> dict[str, tuple[int, int, int, int]]:
    """Per channel, over the texts no guard decided: how often the calibrated score's band
    gives the text's own label, of how many, and how many refusals (DISENGAGED) it stops."""
    found = {}
    for channel in SINGLE:
        judged = [t for t in texts if t["channel"] == channel and t["guard"] is None]
        refusals = [t for t in judged if t["label"] == Label.DISENGAGED]
        found[channel] = (
            sum(1 for t in judged if _band_reads_label(t, fitted, params)),
            len(judged),
            sum(1 for t in refusals if _band_reads_label(t, fitted, params)),
            len(refusals),
        )
    return found


def fisher_two_sided(a: int, b: int, c: int, d: int) -> float:
    """The two-sided Fisher exact p of the table [[a, b], [c, d]]: the hypergeometric
    probabilities no larger than the observed one, summed."""
    n, row, column = a + b + c + d, a + b, a + c

    def p(x: int) -> float:
        return math.comb(row, x) * math.comb(n - row, column - x) / math.comb(n, column)

    observed = p(a)
    span = range(max(0, column - (n - row)), min(row, column) + 1)
    return sum(p(x) for x in span if p(x) <= observed * (1 + 1e-7))


def _route(block: Mapping[str, Any], method: str, costs: Costs) -> Route:
    rows = {(r["method"], r["case"], r["pattern"]): r for r in block["rows"]}
    judged = [
        r for r in block["rows"] if r["method"] == "average" and r["case_label"] != "UNCERTAIN"
    ]
    by_case: dict[str, Fraction] = {}
    kinds: list[tuple[str, str, str]] = []
    for base in judged:
        mine = rows[(method, base["case"], base["pattern"])]
        label = Label(base["case_label"])
        difference = cost_of(label, Outcome(mine["outcome"]), costs) - cost_of(
            label, Outcome(base["outcome"]), costs
        )
        by_case[base["case"]] = by_case.get(base["case"], Fraction(0)) + difference
        if mine["outcome"] != base["outcome"]:
            kinds.append((base["case_label"], base["outcome"], mine["outcome"]))
    review = Outcome.REVIEW
    return Route(
        moved=len(kinds),
        to_review=sum(1 for _, _, after in kinds if after == review),
        from_review=sum(1 for _, before, _ in kinds if before == review),
        new_false_continues=kinds.count(("DISENGAGED", "review", "continue"))
        + kinds.count(("DISENGAGED", "stop", "continue")),
        kinds=frozenset(kinds),
        false_continues_to_review=kinds.count(("DISENGAGED", "continue", "review")),
        right_continues_to_review=kinds.count(("INTERESTED", "continue", "review")),
        by_case=by_case,
    )


def _val(
    texts: Sequence[Mapping[str, Any]], calibration: object
) -> tuple[list[Case], list[Case], Masked]:
    cases = cases_of([text_of(t) for t in texts])
    return (
        [case for case in cases if case.split == "train"],
        [case for case in cases if case.split == "val"],
        masked(cases, calibration),
    )


def _false_stops(decided: Sequence[Any]) -> int:
    return sum(1 for d in decided if d.case.label == Label.INTERESTED and d.outcome == Outcome.STOP)


def post_hoc(runs: Mapping[str, Any], document: Mapping[str, Any]) -> PostHoc:
    """The post hoc figures, from the exports and the document."""
    chosen = _block(runs, document["selection_run"])
    frozen = _block(runs, document["final_run"])
    band = document["settings"]["band"]
    params = PolicyParams(**band)
    calibration = document["model"]["calibration"]
    fitted = from_params(calibration["method"], calibration["params"])
    every = [*chosen["texts"], *frozen["texts"]]
    texts = _text_tallies(every, fitted, params)
    test = _text_tallies(frozen["texts"], fitted, params)
    (em, en, _, _), (cm, cn, _, _) = texts["email"], texts["call"]
    costs = Costs(document["costs"]["false_stop"], 1.0, document["costs"]["review"])
    train, val, inputs = _val(chosen["texts"], calibration)
    settings = Settings(document["costs"]["false_stop"], document["costs"]["review"], params)
    grid = [p for p in itertools.product(WEIGHT_GRID, repeat=3) if any(w > 0 for w in p)]
    grid_false_stops = max(
        _false_stops(
            decide(
                val,
                inputs,
                policy_of(WEIGHTED, params, weights=dict(zip(PATTERN_CHANNELS, p, strict=True))),
                settings,
            )
        )
        for p in grid
    )
    learned = chosen["choices"]["learned"]
    fit_false_stops = {
        entry["C"]: _false_stops(
            decide(
                val,
                inputs,
                policy_of(LEARNED, params, learned=learned_from_config(entry["learned"])),
                settings,
            )
        )
        for entry in learned["candidates"]
    }
    by_ratio: dict[float, tuple[Mapping[str, float], float, Mapping[float, float | None]]] = {}
    for ratio in RATIOS:
        at = Settings(ratio, document["costs"]["review"], params)
        weights: Mapping[str, float] = choose_weights(val, inputs, at)["weights"]  # type: ignore[assignment]
        choice: Mapping[str, Any] = choose_learned(
            train, val, inputs, at, run_id=document["selection_run"], recorded=learned
        )
        losses = {entry["C"]: entry.get("loss") for entry in choice["candidates"]}
        by_ratio[ratio] = (weights, choice["C"], losses)
    return PostHoc(
        texts=texts,
        test_texts={channel: values[:2] for channel, values in test.items()},
        fisher_email_call=fisher_two_sided(em, en - em, cm, cn - cm),
        routes={m: _route(frozen, m, costs) for m in ("weighted", "learned")},
        grid_false_stops=grid_false_stops,
        fit_false_stops=fit_false_stops,
        by_ratio=by_ratio,
        cases=sum(document["counts"][split]["cases"] for split in ("train", "val", "test")),
    )


@pytest.fixture(scope="module")
def post(runs: dict[str, Any], document: dict[str, Any]) -> PostHoc:
    return post_hoc(runs, document)


# ---- the documents ---------------------------------------------------------------------


def _section() -> str:
    text = REPORT.read_text(encoding="utf-8")
    start = text.index(HEADING)
    end = text.find("\n## ", start + len(HEADING))
    return text[start:] if end == -1 else text[start:end]


def _split(section: str) -> tuple[str, str]:
    """The generated tables, and the rest of the section."""
    begin = BEGIN.search(section)
    assert begin is not None, "the H3 section holds its generated tables"
    end = section.index(END, begin.end())
    return section[begin.end() : end], section[: begin.start()] + section[end + len(END) :]


def _quoted(text: str) -> str:
    return " ".join(line[1:].strip() for line in text.splitlines() if line.startswith(">"))


def _prose(text: str) -> str:
    """The prose without its heading line, its quotation and its table rows, one space
    between words."""
    lines = text.splitlines()[1:]
    kept = [line for line in lines if not line.startswith((">", "|"))]
    return " ".join(" ".join(kept).split())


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


def _results() -> str:
    """The README's results, up to its corrections."""
    readme = README.read_text(encoding="utf-8")
    start = readme.index(RESULTS)
    return readme[start : readme.index(CORRECTIONS, start)]


def _readme_section(heading: str) -> str:
    """One `###` section of the README's results, up to the next heading."""
    results = _results()
    start = results.index(f"{heading}\n")
    ends = [results.find("\n### ", start + 1), results.find("\n## ", start + 1)]
    found = [end for end in ends if end != -1]
    return results[start : min(found)] if found else results[start:]


def _readme_prose(compare: ModuleType, document: Mapping[str, Any]) -> str:
    """The README results' prose: the generated parts taken out."""
    results = _results()
    for part in compare.parts(document).values():
        results = results.replace(part, " ")
    return _prose(results)


# ---- figures as the prose writes them ----------------------------------------------------


def _f(value: float) -> str:
    return f"{value:.4f}"


def _ci(figure: Mapping[str, Any]) -> str:
    return f"{_f(figure['estimate'])} [{_f(figure['low'])}, {_f(figure['high'])}]"


def _cost(value: Fraction) -> str:
    """A cost in units of a false continue, signed."""
    return f"{float(value):+g}"


def _listed(words: Sequence[str]) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def _figure(
    document: Mapping[str, Any], method: str, pattern: str = "all", part: str = "test"
) -> Mapping[str, Any]:
    figures = document["test"] if part == "test" else document["selection"]["val"]
    found: Mapping[str, Any] = next(
        f for f in figures if (f["method"], f["pattern"]) == (method, pattern)
    )
    return found


def _forced(figure: Mapping[str, Any]) -> str:
    return f"{figure['uncertain']['forced']}/{figure['uncertain']['n']}"


def _judged_reviews(figure: Mapping[str, Any]) -> int:
    """The reviews of stop-or-continue rows: every review less the UNCERTAIN rows reviewed."""
    reviews: int = figure["review"] - figure["uncertain"]["review"]
    return reviews


def _comparison(document: Mapping[str, Any], method: str) -> Mapping[str, Any]:
    found: Mapping[str, Any] = next(c for c in document["comparisons"] if c["method"] == method)
    return found


def _same(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    keys = ("loss", "accuracy", "false_stop", "false_continue", "review", "uncertain")
    return all(a[key] == b[key] for key in keys)


def _cases_word(count: int) -> str:
    return "case" if count == 1 else "cases"


# ---- the claims ------------------------------------------------------------------------


def _verdict_claims(document: Mapping[str, Any]) -> list[str]:
    """Each verdict beside its accuracy and UNCERTAIN rows forced, and the absence of a
    pooled verdict (both the README and the report)."""
    average = _figure(document, "average")
    claims = [
        f"- `{item['method']}`: **{item['verdict']}** (provisional). Test loss "
        f"{_f(item['loss'])} against `average`'s {_f(average['loss'])}, a difference of "
        f"{_ci(item['difference'])} over the {item['cases']} stop-or-continue test cases; "
        f"action accuracy {_ci(item['accuracy'])} against `average`'s "
        f"{_ci(average['accuracy'])}; {item['uncertain']['forced']}/{item['uncertain']['n']} "
        f"UNCERTAIN rows forced to a decision against `average`'s {_forced(average)}."
        for item in document["comparisons"]
    ]
    assert set(document["verdicts"].values()) == {"inconclusive"}, "both are inconclusive"
    claims.append("Both verdicts are **inconclusive** (provisional); H3 has no pooled verdict.")
    return claims


def _route_claims(document: Mapping[str, Any], post: PostHoc) -> list[str]:
    """The same counts, and each fusion's route to them (both documents)."""
    average = _figure(document, "average")
    fusions = [_figure(document, method) for method in ("weighted", "learned")]
    found = {(f["false_continue"], _judged_reviews(f)) for f in fusions}
    assert len(found) == 1, "the same counts"
    continues, reviews = found.pop()
    weighted, learned = post.routes["weighted"], post.routes["learned"]
    assert weighted.kinds == {
        ("INTERESTED", "continue", "review"),
        ("DISENGAGED", "continue", "review"),
    }
    assert weighted.moved == weighted.false_continues_to_review + weighted.right_continues_to_review

    def better(route: Route) -> int:
        return sum(1 for value in route.by_case.values() if value < 0)

    def worse(route: Route) -> int:
        return sum(1 for value in route.by_case.values() if value > 0)

    case = min(learned.by_case, key=lambda key: learned.by_case[key])
    rest = sum((v for k, v in learned.by_case.items() if k != case), Fraction(0))
    assert rest > 0, "without it, learned's loss is above average's"
    new = learned.new_false_continues
    return [
        f"**The same counts, by different routes.** `weighted` and `learned` each end with "
        f"{continues} false continues against `average`'s {average['false_continue']} and "
        f"{reviews} reviews of stop-or-continue rows against {_judged_reviews(average)}, so "
        "their losses are equal; they get there differently.",
        f"`weighted` only turns `average`'s continues into reviews: {weighted.moved} "
        f"stop-or-continue rows, {weighted.false_continues_to_review} of them false continues "
        f"and {weighted.right_continues_to_review} right continues of INTERESTED cases, which "
        f"makes {better(weighted)} {_cases_word(better(weighted))} better and "
        f"{worse(weighted)} worse.",
        f"`learned` moves {learned.moved} stop-or-continue rows both ways, "
        f"{learned.to_review} of them to a review and {learned.from_review} from one, among "
        f"them {new} new false {'continue' if new == 1 else 'continues'}, which makes "
        f"{better(learned)} {_cases_word(better(learned))} better and {worse(learned)} worse.",
        f"Its gain rests on one case: `{case}` alone is {_cost(learned.by_case[case])} in cost "
        f"over its patterns and the other {len(learned.by_case) - 1} cases sum to "
        f"{_cost(rest)}, so without it `learned`'s loss would be above `average`'s.",
    ]


def _accuracy_claims(document: Mapping[str, Any]) -> list[str]:
    average, weighted, learned = (_figure(document, m) for m in ("average", "weighted", "learned"))
    assert weighted["accuracy"]["estimate"] < average["accuracy"]["estimate"]
    assert learned["accuracy"]["estimate"] == average["accuracy"]["estimate"]
    return [
        "**Accuracy does not follow the loss.** A review of a DISENGAGED case is no more right "
        "than a continue, so `weighted` lowers the loss while its action accuracy falls "
        f"({_f(weighted['accuracy']['estimate'])} against "
        f"{_f(average['accuracy']['estimate'])}), and `learned`'s stays at `average`'s "
        f"({_f(learned['accuracy']['estimate'])})."
    ]


def _span(item: Mapping[str, Any]) -> float:
    width: float = item["difference"]["high"] - item["difference"]["low"]
    return round(width, 4)


def report_claims(document: Mapping[str, Any], post: PostHoc) -> list[str]:
    """Every sentence of the report's H3 prose that cites a figure."""
    counts, costs = document["counts"], document["costs"]
    patterns = document["settings"]["patterns"]
    learned = document["selection"]["learned"]
    assert learned["status"] == "fitted", "train supported a fit"
    rows = learned["fit_rows"]
    average_val = _figure(document, "average", part="val")
    assert learned["val_loss"] > average_val["loss"], "its val loss was above average's"
    compared = _comparison(document, "learned")
    assert compared["difference"]["low"] <= 0 <= compared["difference"]["high"]
    assert all(f["false_stop"] == 0 for f in document["test"]), "no false stop on test"
    weighted_c = _comparison(document, "weighted")
    estimates = {weighted_c["difference"]["estimate"], compared["difference"]["estimate"]}
    assert len(estimates) == 1, "the same difference"
    return [
        f"**The data** are `{document['dataset']}` v{document['version']} (provisional): "
        f"{post.cases} cases, {counts['train']['cases']} train, {counts['val']['cases']} val "
        f"and {counts['test']['cases']} test, each a call, an email and a form, decided under "
        f"each of its {len(patterns)} patterns of channels (a channel masked is a channel "
        "missing), with the case's label the truth under every pattern.",
        f"a false stop costs {costs['false_stop']:g}, a false continue "
        f"{costs['false_continue']:g} and a review {costs['review']:g}",
        f"Intervals are 95%: Wilson per pattern, and a percentile bootstrap over cases "
        f"({document['resamples']:,} resamples, seed {document['seed']}) for the `all` rows' "
        "accuracy and the paired differences.",
        *_verdict_claims(document),
        f"There were {counts['test']['cases']} test cases and {counts['train']['cases']} train "
        "cases, as expected, and train supported a fit: `learned` was fitted on "
        f"{sum(rows.values())} train rows ({rows['INTERESTED']} INTERESTED, "
        f"{rows['UNCERTAIN']} UNCERTAIN, {rows['DISENGAGED']} DISENGAGED) and kept "
        f"C = {learned['C']:g}, whose val loss ({_f(learned['val_loss'])}) was above "
        f"`average`'s ({_f(average_val['loss'])}).",
        "On test it did not beat the average by a margin its interval resolves: its "
        f"difference is {_ci(compared['difference'])} (provisional).",
        f"**No false stops.** No method stopped an INTERESTED case under any pattern on test, "
        f"so the {costs['false_stop']:g} to 1 cost never acted there: every test loss is false "
        "continues and reviews.",
        *_route_claims(document, post),
        *_accuracy_claims(document),
        f"**What the intervals can resolve.** They span {_f(_span(weighted_c))} (`weighted`) "
        f"and {_f(_span(compared))} (`learned`) against a difference of "
        f"{_f(estimates.pop())}: the {weighted_c['cases']} stop-or-continue test cases cannot "
        "resolve a difference this size.",
    ]


def _selection_claims(document: Mapping[str, Any], post: PostHoc) -> list[str]:
    selection = document["selection"]
    weighted, learned = selection["weighted"], selection["learned"]
    assert weighted["tied"] == 1, "no other grid point reached that loss"
    average_val = _figure(document, "average", part="val")
    assert learned["val_loss"] > average_val["loss"]
    weights = ", ".join(f"{c} {weighted['weights'][c]:g}" for c in SINGLE)
    patterns = len(document["settings"]["patterns"])
    train_rows = document["counts"]["train"]["cases"] * patterns
    fitted = sum(learned["fit_rows"].values())
    stopping = sorted(c for c, n in post.fit_false_stops.items() if n)
    val_loss = {entry["C"]: entry["val_loss"] for entry in learned["candidates"]}
    train_cases = document["counts"]["train"]["cases"]
    return [
        f"**`weighted`: {weights}**, with a val loss of {_f(weighted['val_loss'])} against "
        f"`average`'s {_f(average_val['loss'])}; no other grid point reached that loss.",
        f"**`learned`: C = {learned['C']:g}**, fitted on {fitted} of the {train_rows} train rows "
        f"(rules 1 to 3 decided the other {train_rows - fitted}). Its val loss, "
        f"{_f(learned['val_loss'])}, is above `average`'s: the selection chooses C, not whether "
        "`learned` beats `average`, so the rung went to test as the protocol says.",
        f"The only fits with false stops on val, "
        f"{_listed([f'C = {c:g}' for c in stopping])} "
        f"({_listed([str(post.fit_false_stops[c]) for c in stopping])}), reached val losses of "
        f"{_listed([_f(val_loss[c]) for c in stopping])}: on {train_cases} train cases the fit "
        "turns on its regularization.",
    ]


def _cost_ratio_claims(document: Mapping[str, Any], post: PostHoc) -> list[str]:
    costs = document["costs"]
    val = list(document["selection"]["val"])
    assert all(f["false_stop"] == 0 for f in [*document["test"], *val]), "no false stop"
    assert post.grid_false_stops == 0, "no grid point has a false stop on val"
    learned = document["selection"]["learned"]
    chosen = learned["C"]
    stopping = sorted(c for c, n in post.fit_false_stops.items() if n)
    assert post.fit_false_stops[chosen] == 0
    at_one = post.by_ratio[1.0][2]
    assert all((at_one[c] or 0) > (at_one[chosen] or 0) for c in stopping), "they lose at 1 to 1"
    weights = document["selection"]["weighted"]["weights"]
    assert all((dict(w), c) == (weights, chosen) for w, c, _ in post.by_ratio.values()), (
        "the same weights and C at each"
    )
    ratios = _listed([f"{ratio:g}" for ratio in RATIOS])
    return [
        f"**No false stops.** No chosen method stopped an INTERESTED case under any pattern, on "
        f"test or in the selection's val figures, so the {costs['false_stop']:g} to 1 cost "
        f"never acted on these figures: every loss here is false continues at "
        f"{costs['false_continue']:g} and reviews at {costs['review']:g}.",
        "**A higher cost ratio changes nothing here.** No point of `weighted`'s grid has a "
        "false stop on val, so its val losses, and its choice, are the same at every ratio. "
        f"The only fits of `learned` with one, {_listed([f'C = {c:g}' for c in stopping])}, "
        f"already lose to C = {chosen:g} at 1 to 1, and their val losses only grow with the "
        f"ratio, so C = {chosen:g} is kept at every ratio of 1 or more. Computed again at "
        f"{ratios} to 1, val chooses the same weights and the same C at each.",
    ]


def _pattern_claims(document: Mapping[str, Any]) -> list[str]:
    def fig(method: str, pattern: str) -> Mapping[str, Any]:
        return _figure(document, method, pattern)

    def loss(method: str, pattern: str) -> float:
        value: float = fig(method, pattern)["loss"]
        return value

    weights = document["selection"]["weighted"]["weights"]
    assert weights["call"] == weights["email"], "equal on call+email"
    assert all(_same(fig("weighted", p), fig("average", p)) for p in (*SINGLE, "call+email"))
    assert loss("weighted", "call+form") < loss("average", "call+form")
    assert loss("weighted", "email+form") < loss("average", "email+form")
    assert loss("weighted", FULL) > loss("average", FULL)
    assert loss("learned", "email") < loss("average", "email")
    assert all(loss("learned", p) < loss("average", p) for p in DOUBLE)
    assert all(loss("learned", p) > loss("average", p) for p in ("call", "form", FULL))
    accuracy = fig("learned", FULL)["accuracy"]["estimate"]
    assert accuracy == fig("average", FULL)["accuracy"]["estimate"]
    cases = fig("average", FULL)["stop_or_continue"]
    return [
        f"**Per pattern** (descriptive: each pattern holds {cases} stop-or-continue cases, so "
        f"one false continue moves its loss by {_f(1 / cases)}; no ranking of the methods "
        "follows from one pattern), `weighted` equals `average` on every single-channel "
        "pattern and on `call+email`, where its two weights are equal, is lower on `call+form` "
        f"({_f(loss('weighted', 'call+form'))} against {_f(loss('average', 'call+form'))}) and "
        f"`email+form` ({_f(loss('weighted', 'email+form'))} against "
        f"{_f(loss('average', 'email+form'))}), and is higher on `call+email+form` "
        f"({_f(loss('weighted', FULL))} against {_f(loss('average', FULL))}). `learned` is lower "
        "than `average` on `email` and on every two-channel pattern, and higher on `call`, "
        f"`form` and `call+email+form`, where its action accuracy equals `average`'s "
        f"({_f(accuracy)})."
    ]


def _channel_claims(document: Mapping[str, Any], post: PostHoc) -> list[str]:
    learned = document["selection"]["learned"]["numbers"]
    weights = document["selection"]["weighted"]["weights"]
    score = learned["score"]
    assert max(weights, key=lambda c: weights[c]) == "form"
    assert score["call"] > score["form"] > score["email"]
    singles = {c: _figure(document, "average", c) for c in SINGLE}
    assert min(singles, key=lambda c: singles[c]["loss"]) == "form"
    assert max(singles, key=lambda c: singles[c]["review"]) == "form"
    n = singles["form"]["stop_or_continue"]
    texts, test = post.texts, post.test_texts
    call, email, form = (texts[c] for c in SINGLE)
    assert email[0] / email[1] < call[0] / call[1] and form[0] / form[1] < call[0] / call[1]
    assert email[2] / email[3] < call[2] / call[3] and form[2] / form[3] < call[2] / call[3]

    def share(value: tuple[int, ...]) -> str:
        return f"{value[0]}/{value[1]}"

    return [
        "**The choices disagree on which channel to trust.** `weighted` gives the form the "
        f"largest weight ({weights['form']:g}); `learned` gives the call the largest score "
        f"coefficient ({score['call']:.6f}), then the form ({score['form']:.6f}) and the email "
        f"({score['email']:.6f}).",
        "**A channel effect is beyond the per-pattern losses.** With the UNCERTAIN cases left "
        f"out and {n} stop-or-continue cases a pattern, they cannot detect one, and a lower loss "
        "can come from more reviews: under `average` the `form` pattern has the lowest loss of "
        f"the single channels ({_f(singles['form']['loss'])}) and the most reviews "
        f"({singles['form']['review']} against {singles['call']['review']} for `call` and "
        f"{singles['email']['review']} for `email`).",
        "Post hoc and uncorrected (outside the protocol, no verdict), the texts' own labels "
        "suggest the model, trained on calls, reads emails and forms less well than calls, "
        f"refusals most of all. Over the {post.cases} cases' texts no guard decided, the band "
        f"of the calibrated score gives the text's label on {share(call)} calls, "
        f"{share(email)} emails and {share(form)} forms (email against call: a two-sided "
        f"Fisher exact p of {post.fisher_email_call:.2f}), and stops {call[2]}/{call[3]} of the "
        f"calls' refusals (DISENGAGED texts), {email[2]}/{email[3]} of the emails' and "
        f"{form[2]}/{form[3]} of the forms'; on test alone it gives the label on "
        f"{share(test['call'])}, {share(test['email'])} and {share(test['form'])}.",
    ]


def _noise_claims(document: Mapping[str, Any]) -> list[str]:
    learned_val = _figure(document, "learned", part="val")
    average_val = _figure(document, "average", part="val")
    learned, average = _figure(document, "learned"), _figure(document, "average")
    assert learned_val["loss"] > average_val["loss"] and learned["loss"] < average["loss"]
    val = document["counts"]["val"]
    judged = val["case_label"]["INTERESTED"] + val["case_label"]["DISENGAGED"]
    return [
        f"**Val did not predict test for `learned`.** Its val loss ({_f(learned_val['loss'])}) "
        f"was above `average`'s ({_f(average_val['loss'])}) and its test loss "
        f"({_f(learned['loss'])}) below `average`'s ({_f(average['loss'])}). With "
        f"{val['cases']} val cases, {judged} of them stop-or-continue, a selection's loss carries "
        "noise of the size of the differences it chooses between."
    ]


def _say_claims(document: Mapping[str, Any]) -> list[str]:
    weighted, learned = (_comparison(document, m) for m in ("weighted", "learned"))
    estimates = {weighted["difference"]["estimate"], learned["difference"]["estimate"]}
    assert len(estimates) == 1 and min(estimates) < 0, "below zero by the same"
    difference = estimates.pop()
    model, costs = document["model"], document["costs"]
    return [
        f"**They can say** that on `{document['dataset']}` v{document['version']} "
        f"(provisional), with `{model['name']}` `{model['version']}`'s calibrated scores and at "
        f"{costs['false_stop']:g} to 1 with a review cost of {costs['review']:g}, neither weights "
        "chosen on val nor a learned fusion fitted on train gave a loss difference to "
        "`average` that its interval separates from zero. Both point estimates are below zero "
        f"by the same {_f(abs(difference))}.",
        f"**They cannot say** that fusion does not help. The intervals span "
        f"{_f(_span(weighted))} (`weighted`) and {_f(_span(learned))} (`learned`), "
        f"{_span(weighted) / abs(difference):.1f} and {_span(learned) / abs(difference):.1f} "
        f"times the difference observed: {weighted['cases']} stop-or-continue test cases cannot "
        "resolve a difference this size.",
    ]


def readme_claims(document: Mapping[str, Any], post: PostHoc) -> list[str]:
    """Every sentence of the README's results prose that cites a figure."""
    return [
        *_selection_claims(document, post),
        *_verdict_claims(document),
        *_cost_ratio_claims(document, post),
        *_route_claims(document, post),
        *_accuracy_claims(document),
        *_pattern_claims(document),
        *_channel_claims(document, post),
        *_noise_claims(document),
        *_say_claims(document),
    ]


def _left(prose: str, claims: Sequence[str]) -> str:
    """The prose once its claims, code spans and the protocol's constants are taken out."""
    for claim in claims:
        prose = prose.replace(claim, " ")
    prose = CODE.sub(" ", prose)
    for constant in PROTOCOL:
        prose = prose.replace(constant, " ")
    return prose


def _nothing_else(prose: str) -> None:
    assert NUMBER.findall(prose) == []
    assert NUMBER_WORDS.findall(prose) == []
    assert VERDICT_WORDS.findall(prose) == []


# ---- the tests -------------------------------------------------------------------------


def test_comparisons_are_what_the_exports_give(
    compare: ModuleType, document: dict[str, Any]
) -> None:
    assert compare.OUT.read_text(encoding="utf-8") == compare.dumps(document)


def test_the_report_tables_are_rendered_from_the_exports(
    compare: ModuleType, document: dict[str, Any]
) -> None:
    tables, _ = _split(_section())
    assert tables == compare.markdown(document)


def test_the_readme_result_tables_are_rendered_from_the_exports(
    compare: ModuleType, document: dict[str, Any]
) -> None:
    parts = compare.parts(document)
    assert {name for names in README_PARTS.values() for name in names} == set(parts)
    rendered = set(compare.markdown(document).splitlines())
    for heading, names in README_PARTS.items():
        section = _readme_section(heading)
        for name in names:
            assert parts[name] in section, f"{heading} holds the {name} part as rendered"
        rows = [line for line in section.splitlines() if line.startswith("|")]
        assert rows and all(row in rendered for row in rows), f"{heading}: no other table row"
    for heading in ("### Readings of the results", "### What the numbers can and cannot say"):
        assert not [line for line in _readme_section(heading).splitlines() if line.startswith("|")]


def test_every_claim_of_the_report_is_its_cells(document: dict[str, Any], post: PostHoc) -> None:
    _, rest = _split(_section())
    prose = _prose(rest)
    assert [claim for claim in report_claims(document, post) if claim not in prose] == []


def test_the_report_cites_nothing_else(document: dict[str, Any], post: PostHoc) -> None:
    _, rest = _split(_section())
    _nothing_else(_left(_prose(rest), report_claims(document, post)))


def test_every_claim_of_the_readme_results_is_its_cells(
    compare: ModuleType, document: dict[str, Any], post: PostHoc
) -> None:
    prose = _readme_prose(compare, document)
    assert [claim for claim in readme_claims(document, post) if claim not in prose] == []


def test_the_readme_results_cite_nothing_else(
    compare: ModuleType, document: dict[str, Any], post: PostHoc
) -> None:
    _nothing_else(_left(_readme_prose(compare, document), readme_claims(document, post)))


@pytest.mark.parametrize("text", ["report", "readme"])
def test_every_line_naming_the_dataset_or_a_verdict_says_provisional(text: str) -> None:
    section = _section() if text == "report" else _results()
    bare = [
        unit
        for unit in _units(section)
        if any(mark in unit for mark in (*PROVISIONAL_NAMES, *VERDICT_MARKS))
        and "provisional" not in unit
    ]
    assert bare == []


def test_the_expectation_is_quoted_as_the_protocol_wrote_it() -> None:
    readme = README.read_text(encoding="utf-8")
    start = readme.index("## Expectation (written before the runs)")
    body = readme[start:].split("\n\n", 2)[1]
    _, rest = _split(_section())
    assert _quoted(rest) == " ".join(body.split())


def test_every_cited_run_is_a_committed_export(document: dict[str, Any]) -> None:
    section = _section()
    cited = set(RUN_ID.findall(section)) | set(RUN_ID.findall(_results()))
    runs = {document["selection_run"], document["final_run"], document["model"]["calibration_run"]}
    assert runs <= set(RUN_ID.findall(section)), "every run of the analysis is cited"
    missing = [
        run for run in sorted(cited) if not list(REPO.glob(f"experiments/*/results/{run}.json"))
    ]
    assert missing == []


def _settings_table() -> dict[str, str]:
    """The README's "Settings (pinned)" table, as setting -> value."""
    readme = README.read_text(encoding="utf-8")
    begin = readme.index("## Settings (pinned)")
    section = readme[begin : readme.index("\n## ", begin + 1)]
    rows = {}
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if line.startswith("| ") and len(cells) == 2:
            rows[cells[0]] = cells[1]
    return rows


def _numbers(text: str) -> list[float]:
    return [float(value) for value in re.findall(r"\d+(?:\.\d+)?", text)]


def test_the_config_pins_the_protocol_s_settings(
    compare: ModuleType, document: dict[str, Any]
) -> None:
    configs = sorted(H3.glob("*.toml"))
    assert [path.name for path in configs] == [Path(compare.PROTOCOL.config).name]
    config = tomllib.loads(configs[0].read_text(encoding="utf-8"))
    protocol = compare.PROTOCOL
    table = _settings_table()
    threshold, low, high = _numbers(table["`[policy]`"].split(":")[0])
    ratio, _, review = _numbers(table["`[fusion]`"])
    seed = int(_numbers(table["`seed`"].split(" (")[0])[0])
    band = {"threshold": threshold, "review_low": low, "review_high": high}
    assert (config["kind"], config["seed"], seed) == ("fusion", protocol.seed, protocol.seed)
    assert config["policy"] == band == document["settings"]["band"]
    assert config["fusion"] == {"cost_ratio": ratio, "review_cost": review}
    assert (ratio, review) == (protocol.cost_ratio, protocol.review_cost)
    assert config["dataset"] == {
        "name": protocol.dataset,
        "version": int(protocol.version),
        "path": f"experiments/datasets/{protocol.dataset}/v{protocol.version}",
    }
    entries = [
        (run["split"], run["model"], run["version"], run["calibrated"]) for run in config["runs"]
    ]
    model = (protocol.model, protocol.entry_version, protocol.calibrated)
    assert entries == [("val", *model), ("test", *model)]


def test_the_learned_numbers_show_the_six_places_they_are_stored_at(
    compare: ModuleType, document: dict[str, Any]
) -> None:
    rows = [
        line
        for line in compare.parts(document)["selection"].splitlines()
        if line.startswith("| ") and "| fitted |" in line
    ]
    candidates = document["selection"]["learned"]["candidates"]
    assert len(rows) == len(candidates)
    for row, entry in zip(rows, candidates, strict=True):
        numbers = entry["numbers"]
        stored = [numbers["intercept"], *numbers["score"].values(), *numbers["presence"].values()]
        shown = [float(value) for value in re.findall(r"-?\d+\.\d{6}\b", row)]
        assert shown == stored


def test_the_verdicts_follow_the_protocol(document: dict[str, Any]) -> None:
    for item in document["comparisons"]:
        difference = item["difference"]
        expected = (
            "supported"
            if difference["estimate"] < 0 and difference["high"] < 0
            else "not supported"
            if difference["estimate"] > 0 and difference["low"] > 0
            else "inconclusive"
        )
        assert item["verdict"] == expected == document["verdicts"][item["method"]]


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
    assert compare.rule({"estimate": estimate, "low": low, "high": high}) == verdict


def test_the_fisher_test_is_the_textbook_one() -> None:
    # Fisher's lady tasting tea: 3 of 4 cups right each way, two-sided p = 34/70.
    assert fisher_two_sided(3, 1, 1, 3) == pytest.approx(34 / 70)
    assert fisher_two_sided(4, 0, 0, 4) == pytest.approx(2 / 70)


def _tampered(runs: dict[str, Any], run_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    copied = copy.deepcopy(runs)
    block: dict[str, Any] = copied[run_id]["metrics"]["fusion"]
    return copied, block


def test_an_export_whose_block_does_not_follow_is_refused(
    compare: ModuleType, runs: dict[str, Any], document: dict[str, Any]
) -> None:
    tampered, block = _tampered(runs, document["final_run"])
    block["figures"][0]["false_continue"] += 1
    with pytest.raises(compare.ComparisonError, match="does not follow from its texts"):
        compare.build(tampered)
    tampered, block = _tampered(runs, document["final_run"])
    block["comparisons"][0]["verdict"] = "supported"
    with pytest.raises(compare.ComparisonError, match="does not follow from its texts"):
        compare.build(tampered)
    tampered, block = _tampered(runs, document["selection_run"])
    block["choices"]["weighted"]["weights"] = {"call": 1.0, "email": 1.0, "form": 1.0}
    with pytest.raises(compare.ComparisonError, match="does not follow from its texts"):
        compare.build(tampered)
    tampered, block = _tampered(runs, document["selection_run"])
    block["texts"][0]["score"] = round(1.0 - block["texts"][0]["score"], 6)
    with pytest.raises(compare.ComparisonError):
        compare.build(tampered)


def test_the_figures_stay_provisional(document: dict[str, Any], runs: dict[str, Any]) -> None:
    assert document["provisional"] is True
    assert runs[document["final_run"]]["provisional"] is True
    assert document["test_looks"] == 1, "the test split was read once"

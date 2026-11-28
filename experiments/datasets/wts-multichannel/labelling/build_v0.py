"""Build `wts-multichannel` v0 from the written cases and the two blind labellings.

Usage (from this folder):
    uv run --project ../../../../apps/api python build_v0.py drafts.jsonl --refs blind-refs.json \
        --labels-1 labels-sonnet.jsonl --labels-2 labels-fable.jsonl --out ../v0

The drafts are held to `check_cases.py` first: the build stops on any problem. A case is
kept only where both labellers gave its written case label and each of its three written
text labels. Per scenario, the kept cases are taken by draft key, the first `KEPT[scenario]`
of them; a scenario with fewer stops the build, naming every shortfall, and nothing is
written. The chosen cases are numbered `wtsm-001` upward in scenario order (the spec's),
then by draft key.

Splits are by case (a case never straddles two), stratified by case label: the
`SPLIT_TOTALS` (20 train, 16 val, 24 test) are shared out over the case labels in
proportion, the largest remainders first and ties to the labels in alphabetical order
(20 cases a label: DISENGAGED and INTERESTED 7 / 5 / 8, UNCERTAIN 6 / 6 / 8). Within a
case label, the cases are grouped by scenario (the spec's order), each group taken by draft
key and shuffled with `SEED` (one generator, labels in alphabetical order), and the groups
in turn are dealt through an even pattern of the label's split counts, so each scenario is
spread over the splits too.

Writes `<out>/items.jsonl` (one line per text, the case's texts by channel) and
`<out>/manifest.json`, and prints the counts. Deterministic: the same inputs give the same
bytes. The texts are stored as ingest stores them (`check_cases.stored_text`).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import random
import sys
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from types import ModuleType
from typing import Any

SEED = 20261123
KEPT: Mapping[str, int] = {
    "all_warm": 10,
    "one_commits": 10,
    "all_closed": 6,
    "polite_then_refusal": 7,
    "opt_out_one_channel": 7,
    "all_vague": 7,
    "commit_and_refuse": 7,
    "thin_mixed": 6,
}
SPLITS = ("train", "val", "test")
SPLIT_TOTALS: Mapping[str, int] = {"train": 20, "val": 16, "test": 24}
CASE_PREFIX = "wtsm"
WRITERS = "a model (Claude Opus)"  # who wrote the cases: confirm before the build is committed
LABELLERS = "Claude Sonnet and Claude Fable"
_RAW_LINE_BREAKS = {"\x85": "\\u0085", "\u2028": "\\u2028", "\u2029": "\\u2029"}


def _load_checker() -> ModuleType:
    """`check_cases.py` beside this file, by path: the build runs under `python -I` too,
    where this folder is not on `sys.path`."""
    path = Path(__file__).resolve().with_name("check_cases.py")
    spec = importlib.util.spec_from_file_location("check_cases", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


cc = _load_checker()


Case = Any  # a check_cases.Case: the checker is loaded by path


class BuildError(Exception):
    """The build stops: its message says why. Nothing is written."""


@dataclass(frozen=True, slots=True)
class Labelling:
    case_label: str
    texts: Mapping[int, str]  # order -> label


@dataclass(frozen=True, slots=True)
class Built:
    items: bytes
    manifest: bytes
    report: tuple[str, ...]


# ---- the labellings ----------------------------------------------------------------------


def read_refs(value: object, keys: Sequence[str]) -> dict[str, str]:
    """`blind-refs.json`: each neutral reference to its draft key, one per draft."""
    if not isinstance(value, dict) or not all(
        isinstance(ref, str) and isinstance(key, str) for ref, key in value.items()
    ):
        raise BuildError("blind-refs.json must map each reference to a draft key")
    mapped = Counter(value.values())
    if repeated := sorted(key for key, n in mapped.items() if n > 1):
        raise BuildError(f"blind-refs.json maps several references to {', '.join(repeated[:5])}")
    if set(mapped) != set(keys):
        missing = sorted(set(keys) - set(mapped))
        unknown = sorted(set(mapped) - set(keys))
        raise BuildError(
            "blind-refs.json does not match the drafts: "
            f"missing {missing[:5]}, unknown {unknown[:5]}"
        )
    return dict(value)


def _labelling(value: object, where: str) -> Labelling:
    if not isinstance(value, dict) or not {"ref", "texts", "case_label"} <= set(value):
        raise BuildError(f"{where}: needs ref, texts and case_label")
    if not set(value) <= {"ref", "texts", "case_label", "note"}:
        raise BuildError(
            f"{where}: unknown fields {sorted(set(value) - {'ref', 'texts', 'case_label', 'note'})}"
        )
    if not isinstance(value["case_label"], str) or value["case_label"] not in cc.LABELS:
        raise BuildError(f"{where}: case_label must be one of {', '.join(cc.LABELS)}")
    texts = value["texts"]
    if not isinstance(texts, list) or not all(
        isinstance(text, dict) and set(text) == {"order", "label"} for text in texts
    ):
        raise BuildError(f"{where}: texts must be a list of {{order, label}}")
    orders = sorted(text["order"] for text in texts if type(text["order"]) is int)
    if orders != list(cc.ORDERS) or not all(
        isinstance(text["label"], str) and text["label"] in cc.LABELS for text in texts
    ):
        raise BuildError(f"{where}: texts must label orders 1, 2 and 3 once each, with a label")
    return Labelling(
        case_label=str(value["case_label"]),
        texts={int(text["order"]): str(text["label"]) for text in texts},
    )


def read_labels(lines: Sequence[str], refs: Mapping[str, str], name: str) -> dict[str, Labelling]:
    """A labeller's file: every draft labelled exactly once, by its reference."""
    labelled: dict[str, Labelling] = {}
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        where = f"{name} line {number}"
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            raise BuildError(f"{where}: not JSON") from None
        labelling = _labelling(value, where)
        ref = value["ref"]
        if not isinstance(ref, str) or ref not in refs:
            raise BuildError(f"{where}: unknown reference {ref!r}")
        if refs[ref] in labelled:
            raise BuildError(f"{where}: reference {ref} labelled twice")
        labelled[refs[ref]] = labelling
    if missing := sorted(set(refs.values()) - set(labelled)):
        raise BuildError(f"{name}: {len(missing)} case(s) not labelled, for example {missing[0]}")
    return labelled


def agrees(case: Case, labelling: Labelling) -> bool:
    """Whether a labelling gives the case's written case label and every text label."""
    return labelling.case_label == case.case_label and all(
        labelling.texts[text.order] == text.label for text in case.texts
    )


# ---- choice and splits -------------------------------------------------------------------


def choose(cases: Sequence[Case], agreed: set[str], kept: Mapping[str, int]) -> list[Case]:
    """Per scenario, the first `kept[scenario]` agreed cases by draft key; a shortfall in
    any scenario stops the build."""
    chosen: list[Case] = []
    short: list[str] = []
    for scenario in cc.SCENARIOS:
        want = kept.get(scenario, 0)
        candidates = sorted(
            (case for case in cases if case.scenario == scenario and case.key in agreed),
            key=lambda case: case.key,
        )
        if len(candidates) < want:
            short.append(f"{scenario} has {len(candidates)} agreed of the {want} it keeps")
        chosen.extend(candidates[:want])
    if short:
        raise BuildError("SHORT of agreed cases, nothing written: " + "; ".join(short))
    return chosen


def allocate(counts: Mapping[str, int], totals: Mapping[str, int]) -> dict[str, dict[str, int]]:
    """Each label's cases per split: in proportion to the split totals, floors first, then
    the largest remainders, ties to the labels in alphabetical order, then split order."""
    labels = sorted(counts)
    whole = sum(counts.values())
    if whole != sum(totals.values()):
        raise BuildError(f"{whole} cases chosen, but the splits hold {sum(totals.values())}")
    quota = {
        (label, split): Fraction(counts[label] * totals[split], whole)
        for label in labels
        for split in SPLITS
    }
    cells = {cell: int(q) for cell, q in quota.items()}
    rows = {label: counts[label] - sum(cells[(label, s)] for s in SPLITS) for label in labels}
    columns = {split: totals[split] - sum(cells[(lb, split)] for lb in labels) for split in SPLITS}
    ranked = sorted(
        quota,
        key=lambda cell: (
            -(quota[cell] - int(quota[cell])),
            labels.index(cell[0]),
            SPLITS.index(cell[1]),
        ),
    )
    for _ in range(2):  # the remainders, then (never with the spec's counts) any cell left
        for label, split in ranked:
            if rows[label] > 0 and columns[split] > 0:
                cells[(label, split)] += 1
                rows[label] -= 1
                columns[split] -= 1
    return {label: {split: cells[(label, split)] for split in SPLITS} for label in labels}


def pattern(counts: Mapping[str, int]) -> list[str]:
    """The splits in an even order: split `s`'s k-th place at (2k + 1) / (2 n_s)."""
    places = [
        (Fraction(2 * k + 1, 2 * counts[split]), SPLITS.index(split), split)
        for split in SPLITS
        for k in range(counts[split])
    ]
    return [split for _, _, split in sorted(places)]


def deal(chosen: Sequence[Case], totals: Mapping[str, int], seed: int) -> dict[str, str]:
    """Each chosen case's split (see the module's docstring)."""
    by_label: dict[str, list[Case]] = defaultdict(list)
    for case in chosen:
        by_label[case.case_label].append(case)
    shares = allocate({label: len(cases) for label, cases in by_label.items()}, totals)
    rng = random.Random(seed)  # noqa: S311 - a seeded, reproducible split, not a secret
    split_of: dict[str, str] = {}
    for label in sorted(by_label):
        dealt: list[Case] = []
        for scenario in cc.SCENARIOS:
            group = sorted(
                (case for case in by_label[label] if case.scenario == scenario),
                key=lambda case: case.key,
            )
            rng.shuffle(group)
            dealt.extend(group)
        for case, split in zip(dealt, pattern(shares[label]), strict=True):
            split_of[case.key] = split
    return split_of


# ---- the files ---------------------------------------------------------------------------


def _json_line(value: Mapping[str, object]) -> str:
    line = json.dumps(value, ensure_ascii=False, allow_nan=False)
    for raw, escaped in _RAW_LINE_BREAKS.items():
        line = line.replace(raw, escaped)
    return line


def items_of(chosen: Sequence[Case], split_of: Mapping[str, str]) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    for number, case in enumerate(chosen, 1):
        name = f"{CASE_PREFIX}-{number:03d}"
        for text in sorted(case.texts, key=lambda text: text.channel):
            items.append(
                {
                    "key": f"{name}-{text.channel}",
                    "case": name,
                    "split": split_of[case.key],
                    "label": text.label,
                    "case_label": case.case_label,
                    "channel": text.channel,
                    "order": text.order,
                    "scenario": case.scenario,
                    "text": text.stored,
                }
            )
    return items


def _split_rule(totals: Mapping[str, int]) -> str:
    return (
        f"by case ({totals['train']} train, {totals['val']} val, {totals['test']} test cases; a "
        "case never straddles two splits), stratified by case label (the totals shared in "
        "proportion, largest remainders first, ties to the labels in alphabetical order); "
        "within a case label the cases grouped by scenario, shuffled with the seed and dealt "
        "through an even pattern of the label's split counts"
    )


def manifest_of(
    *,
    written: Mapping[str, int],
    kept: Mapping[str, int],
    chosen: Mapping[str, int],
    stats: Mapping[str, int],
    totals: Mapping[str, int],
    seed: int,
) -> dict[str, object]:
    provenance: dict[str, object] = {
        "source": "experiments/datasets/wts-multichannel/README.md",
        "texts": f"synthetic cases written by {WRITERS} in the slice 4.9 build session, from the "
        "annotation contracts alone, with fictional institutions and people: one customer and "
        "campaign in one month, a call transcript, an email reply and a feedback form in a time "
        "order; each text stored as ingest stores it (an email through "
        "domain.email_reply.email_words, a form rendered by domain.feedback.render)",
        "labels": "the text labels and the case label each case was written for, kept only where "
        f"two independent blind model labellers ({LABELLERS}, one case's texts in time order "
        "under a neutral reference, shuffled, never a scenario or a written label) both gave "
        "the case label and all three text labels",
        "provisional": "model-written and model-labelled: every number from this version says "
        "so, until two people annotate it through the tool and their version replaces it",
        "written": dict(sorted(written.items())),
        "kept_by_both_labellers": dict(sorted(kept.items())),
        "chosen": dict(sorted(chosen.items())),
        **stats,
        "checked": "check_cases.py on every written case: the scenario's texts and "
        "wts-case-rule-1, the formats and word ranges, the worker's opt-out rule on exactly the "
        "one opt-out text of each opt_out_one_channel case and its bare-reply rule only on thin "
        "texts, no do-not-contact words elsewhere, no near-duplicates among the texts, no "
        "near-duplicate or containment with any wts-synthetic v1 or wts-calls v0 text, no copy "
        "of a baseline training or probe line, no phone number, email address, link or "
        "Devanagari",
    }
    return {
        "version": 0,
        "task": "multichannel",
        "provisional": True,
        "label_rule": cc.LABEL_RULE,
        "case_label_rule": cc.CASE_LABEL_RULE,
        "split_rule": _split_rule(totals),
        "seed": seed,
        "provenance": provenance,
    }


def _stats(
    cases: Sequence[Case], first: Mapping[str, Labelling], second: Mapping[str, Labelling]
) -> dict[str, int]:
    each_other = sum(1 for case in cases if first[case.key] == second[case.key])
    texts = sum(
        1
        for case in cases
        for text in case.texts
        if first[case.key].texts[text.order] == second[case.key].texts[text.order] == text.label
    )
    case_labels = sum(
        1
        for case in cases
        if first[case.key].case_label == second[case.key].case_label == case.case_label
    )
    return {
        "labellers_agreed_with_each_other": each_other,
        "labellers_agreed_with_the_written_labels": sum(
            1 for case in cases if agrees(case, first[case.key]) and agrees(case, second[case.key])
        ),
        "case_labels_both_labellers_gave_as_written": case_labels,
        "texts_both_labellers_gave_as_written": texts,
    }


def build(
    cases: Sequence[Case],
    refs_value: object,
    first_lines: Sequence[str],
    second_lines: Sequence[str],
    *,
    kept: Mapping[str, int] = KEPT,
    totals: Mapping[str, int] = SPLIT_TOTALS,
    seed: int = SEED,
) -> Built:
    """The version's two files from checked cases and the evidence. Pure."""
    refs = read_refs(refs_value, [case.key for case in cases])
    first = read_labels(first_lines, refs, "labels-1")
    second = read_labels(second_lines, refs, "labels-2")
    agreed = {
        case.key
        for case in cases
        if agrees(case, first[case.key]) and agrees(case, second[case.key])
    }
    chosen = choose(cases, agreed, kept)
    split_of = deal(chosen, totals, seed)
    items = items_of(chosen, split_of)
    written = Counter(case.scenario for case in cases)
    kept_counts = Counter(case.scenario for case in cases if case.key in agreed)
    chosen_counts = Counter(case.scenario for case in chosen)
    stats = _stats(cases, first, second)
    manifest = manifest_of(
        written=written,
        kept=kept_counts,
        chosen=chosen_counts,
        stats=stats,
        totals=totals,
        seed=seed,
    )
    body = "".join(_json_line(item) + "\n" for item in items).encode("utf-8")
    manifest_bytes = (
        json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n"
    ).encode("utf-8")
    return Built(
        items=body,
        manifest=manifest_bytes,
        report=_report(items, written, kept_counts, stats, cases),
    )


def _report(
    items: Sequence[Mapping[str, object]],
    written: Mapping[str, int],
    agreed: Mapping[str, int],
    stats: Mapping[str, int],
    cases: Sequence[Case],
) -> tuple[str, ...]:
    """What the build prints: per scenario, the cases written, the cases both labellers
    agreed on (all eligible), and the chosen cases per split; then the chosen per case
    label. Printed only: the files' bytes never depend on it."""
    by_case = {str(item["case"]): item for item in items}
    lines = [
        f"{len(by_case)} cases chosen, {len(items)} texts",
        f"labellers agreed with each other on "
        f"{stats['labellers_agreed_with_each_other']}/{len(cases)} cases, "
        f"with the written labels on {stats['labellers_agreed_with_the_written_labels']}",
    ]
    splits = Counter(str(item["split"]) for item in by_case.values())
    lines.append("chosen cases per split: " + ", ".join(f"{s} {splits[s]}" for s in SPLITS))
    lines.append(f"  {'scenario':20} written  agreed  chosen   chosen per split")
    for scenario in cc.SCENARIOS:
        per = Counter(
            str(item["split"]) for item in by_case.values() if item["scenario"] == scenario
        )
        lines.append(
            f"  {scenario:20} {written.get(scenario, 0):7} {agreed.get(scenario, 0):7} "
            f"{sum(per.values()):7}   " + ", ".join(f"{s} {per[s]}" for s in SPLITS)
        )
    lines.append(f"  {'case label':20} chosen per split")
    by_label = Counter((str(item["case_label"]), str(item["split"])) for item in by_case.values())
    for label in sorted({str(item["case_label"]) for item in by_case.values()}):
        lines.append(f"  {label:20} " + ", ".join(f"{s} {by_label[(label, s)]}" for s in SPLITS))
    return tuple(lines)


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build wts-multichannel v0.")
    parser.add_argument("drafts", nargs="+", type=Path)
    parser.add_argument("--refs", type=Path, required=True)
    parser.add_argument("--labels-1", type=Path, required=True)
    parser.add_argument("--labels-2", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    inputs = [*args.drafts, args.refs, args.labels_1, args.labels_2]
    if missing := [str(path) for path in inputs if not path.is_file()]:
        print(f"build_v0: stopped: no such file: {', '.join(missing)}", file=sys.stderr)
        return 2
    report = cc.check(cc.read_lines(args.drafts), cc.load_references())
    try:
        if report.problems:
            for problem in report.problems:
                print(problem.line(), file=sys.stderr)
            raise BuildError(
                f"the drafts fail check_cases.py ({len(report.problems)} problem(s)), "
                "nothing written"
            )
        built = build(
            report.cases,
            json.loads(args.refs.read_text(encoding="utf-8")),
            _lines(args.labels_1),
            _lines(args.labels_2),
        )
    except json.JSONDecodeError:
        print(f"build_v0: stopped: {args.refs} is not JSON", file=sys.stderr)
        return 1
    except BuildError as exc:
        print(f"build_v0: stopped: {exc}", file=sys.stderr)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "items.jsonl").write_bytes(built.items)
    (args.out / "manifest.json").write_bytes(built.manifest)
    for line in built.report:
        print(line)
    for name, data in (("items.jsonl", built.items), ("manifest.json", built.manifest)):
        print(f"sha256 of {name} {hashlib.sha256(data).hexdigest()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

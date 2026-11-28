"""Build wts-hinglish v0 from the written calls and the two blind labellings.

A call is kept only where both labellers gave the label it was written for. From the kept
calls each scenario takes its target counts per label (10 per scenario), chosen
deterministically: per scenario and label, about 3 in 13 in `hinglish_devanagari` (as the
writers wrote them), the lowest draft keys first, `varied_style` balancing its manners, and
a call that is a near-duplicate of one already chosen skipped. Each chosen call gets a
stable key (`wtsh-001` ...) in scenario order, then draft-key order. Splits are seeded and
stratified: within a scenario the calls, sorted by label and style and shuffled, are dealt
through the pattern test, train, test, train, val (4 test, 4 train, 2 val of 10), and the
pattern's starting point is chosen per scenario so that the Devanagari calls spread over the
splits as 2:2:1. The build stops, writing nothing, when a split lacks a style or a draft is
not labelled twice.

Usage (from this folder or anywhere):
    python3 build_v0.py writer-a/drafts.jsonl writer-b/drafts.jsonl --refs blind-refs.json \
        --labels-1 labeller-sonnet/labels.jsonl --labels-2 labeller-fable/labels.jsonl \
        --out ../v0 [--section readme-counts.md]
Needs the API's environment (`uv run python`, from apps/api, or the venv's python): it reads
`intentguard.domain.near_duplicates`. Writes <out>/items.jsonl and <out>/manifest.json (the
export layout of slice 4.1) and, beside the labelling folder, `readme-counts.md`: the counts
by scenario, label, style and split and the agreement table, for the dataset's README
(default: `labelling/readme-counts.md` next to `--out`'s parent). Prints the counts.
Deterministic: the same inputs give the same bytes, and nothing depends on the clock.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path

from intentguard.domain.near_duplicates import near_duplicates, tokens

SEED = 20261123
PATTERN = ("test", "train", "test", "train", "val")
SPLITS = ("train", "val", "test")
SPLIT_WEIGHTS = {"test": 2, "train": 2, "val": 1}  # the Devanagari calls' spread, of 5
SCENARIOS = (
    "clear_interest",
    "explicit_rejection",
    "polite_deflection",
    "not_now",
    "contradictory",
    "varied_style",
    "opt_out",
    "thin_reply",
)
LABELS = ("INTERESTED", "UNCERTAIN", "DISENGAGED")
TARGETS: dict[str, dict[str, int]] = {
    "clear_interest": {"INTERESTED": 10},
    "explicit_rejection": {"DISENGAGED": 10},
    "polite_deflection": {"UNCERTAIN": 10},
    "not_now": {"UNCERTAIN": 7, "INTERESTED": 3},
    "contradictory": {"UNCERTAIN": 8, "INTERESTED": 1, "DISENGAGED": 1},
    "varied_style": {"INTERESTED": 3, "UNCERTAIN": 4, "DISENGAGED": 3},
    "opt_out": {"DISENGAGED": 10},
    "thin_reply": {"UNCERTAIN": 10},
}
ROMAN, DEVANAGARI = "hinglish_roman", "hinglish_devanagari"
STYLES = (DEVANAGARI, ROMAN)
MANNERS = ("terse", "verbose", "indirect")
DEVANAGARI_SHARE = (3, 13)  # the writers' share of each scenario
LABEL_RULE = "wts-label-rule-1"
Row = dict[str, str]


def read_jsonl(path: Path) -> list[Row]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def read_labels(path: Path, refs: Mapping[str, str], keys: set[str]) -> tuple[dict[str, str], int]:
    """Draft key -> label, and the notes, from one labeller's file. Every call exactly once."""
    labels: dict[str, str] = {}
    notes = 0
    for row in read_jsonl(path):
        ref, label = str(row["ref"]), str(row["label"])
        if ref not in refs:
            raise SystemExit(f"{path}: unknown reference {ref}")
        if label not in LABELS:
            raise SystemExit(f"{path}: {ref} has the label {label!r}")
        if refs[ref] in labels:
            raise SystemExit(f"{path}: {ref} is labelled twice")
        labels[refs[ref]] = label
        notes += 1 if row.get("note") else 0
    if set(labels) != keys:
        raise SystemExit(f"{path}: {len(keys - set(labels))} call(s) are not labelled")
    return labels, notes


def take(
    candidates: Sequence[Row],
    n: int,
    used: Counter[str] | None,
    chosen_tokens: list[frozenset[str]],
    skipped: list[str],
) -> list[Row]:
    """Up to `n` of the candidates: lowest draft key first, or the manner used least so far
    (`used`, when given). A call that is a near-duplicate of one chosen is skipped."""
    remaining = sorted(candidates, key=lambda r: r["key"])
    out: list[Row] = []
    while len(out) < n and remaining:
        if used is not None:
            remaining.sort(key=lambda r: (used[r["manner"]], r["key"]))
        row = remaining.pop(0)
        words = tokens(row["text"])
        if any(near_duplicates(words, other) for other in chosen_tokens):
            skipped.append(row["key"])
            continue
        out.append(row)
        chosen_tokens.append(words)
        if used is not None:
            used[row["manner"]] += 1
    return out


def choose(
    kept_by: Mapping[tuple[str, str], list[Row]],
) -> tuple[list[Row], dict[str, int], list[str]]:
    """The chosen calls, what fell short (scenario/label -> missing), the near-duplicates skipped."""
    chosen: list[Row] = []
    chosen_tokens: list[frozenset[str]] = []
    shortfall: dict[str, int] = {}
    skipped: list[str] = []
    for scenario in SCENARIOS:
        used: Counter[str] | None = Counter() if scenario == "varied_style" else None
        for label, n in TARGETS[scenario].items():
            pool = kept_by.get((scenario, label), [])
            want = (DEVANAGARI_SHARE[0] * n + DEVANAGARI_SHARE[1] // 2) // DEVANAGARI_SHARE[1]
            dev = [r for r in pool if r["style"] == DEVANAGARI]
            rom = [r for r in pool if r["style"] == ROMAN]
            got = take(dev, min(want, len(dev)), used, chosen_tokens, skipped)
            got += take(rom, n - len(got), used, chosen_tokens, skipped)
            if len(got) < n:  # not enough of one script: fill from the other
                left = [r for r in pool if r not in got]
                got += take(left, n - len(got), used, chosen_tokens, skipped)
            if len(got) < n:
                shortfall[f"{scenario}/{label}"] = n - len(got)
            chosen.extend(got)
    return chosen, shortfall, sorted(set(skipped))


def deal(chosen: Sequence[Row]) -> dict[str, str]:
    """Draft key -> split."""
    rng = random.Random(SEED)
    split_of: dict[str, str] = {}
    cumulative = Counter[str]()
    for scenario in SCENARIOS:
        rows = sorted((r for r in chosen if r["scenario"] == scenario), key=lambda r: r["key"])
        dealt: list[Row] = []
        for label in sorted({r["label"] for r in rows}):
            for style in STYLES:
                members = [r for r in rows if r["label"] == label and r["style"] == style]
                rng.shuffle(members)
                dealt.extend(members)
        n_dev = sum(1 for r in dealt if r["style"] == DEVANAGARI)
        best: tuple[int, int] | None = None
        for offset in range(len(PATTERN)):
            seen = cumulative.copy()
            for i, r in enumerate(dealt):
                if r["style"] == DEVANAGARI:
                    seen[PATTERN[(i + offset) % len(PATTERN)]] += 1
            total = sum(cumulative.values()) + n_dev
            loss = sum((len(PATTERN) * seen[s] - SPLIT_WEIGHTS[s] * total) ** 2 for s in SPLITS)
            if best is None or loss < best[0]:
                best = (loss, offset)
        offset = best[1] if best else 0
        for i, r in enumerate(dealt):
            split = PATTERN[(i + offset) % len(PATTERN)]
            split_of[r["key"]] = split
            if r["style"] == DEVANAGARI:
                cumulative[split] += 1
    return split_of


def kappa(first: Mapping[str, str], second: Mapping[str, str]) -> float | None:
    """Cohen's kappa over the calls both labelled; None when chance agreement is total."""
    keys = sorted(first)
    n = len(keys)
    observed = sum(1 for k in keys if first[k] == second[k]) / n
    expected = sum(
        (sum(1 for k in keys if first[k] == lab) / n)
        * (sum(1 for k in keys if second[k] == lab) / n)
        for lab in LABELS
    )
    return None if expected == 1 else (observed - expected) / (1 - expected)


def _table(header: Sequence[str], rows: Sequence[Sequence[object]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(lines) + "\n"


def section(
    items: Sequence[Row],
    drafts: Mapping[str, Row],
    firsts: Sequence[Mapping[str, str]],
    names: Sequence[str],
    notes: Sequence[int],
    shortfall: Mapping[str, int],
    skipped: Sequence[str],
) -> str:
    """The README's counts and agreement table (Markdown)."""
    first, second = firsts
    out = ["## Counts (generated by `labelling/build_v0.py`)\n"]
    by = Counter((i["scenario"], i["label"]) for i in items)
    out.append("Calls by scenario and label:\n\n")
    out.append(
        _table(
            ["scenario", *LABELS, "total"],
            [
                [s, *(by[(s, lab)] for lab in LABELS), sum(by[(s, lab)] for lab in LABELS)]
                for s in SCENARIOS
            ]
            + [["all", *(sum(by[(s, lab)] for s in SCENARIOS) for lab in LABELS), len(items)]],
        )
    )
    by = Counter((i["scenario"], i["style"]) for i in items)
    out.append("\nCalls by scenario and style:\n\n")
    out.append(
        _table(
            ["scenario", *STYLES],
            [[s, *(by[(s, st)] for st in STYLES)] for s in SCENARIOS]
            + [["all", *(sum(by[(s, st)] for s in SCENARIOS) for st in STYLES)]],
        )
    )
    out.append("\nCalls by split:\n\n")
    rows = []
    for split in SPLITS:
        mine = [i for i in items if i["split"] == split]
        rows.append(
            [
                split,
                len(mine),
                *(sum(1 for i in mine if i["label"] == lab) for lab in LABELS),
                *(sum(1 for i in mine if i["style"] == st) for st in STYLES),
            ]
        )
    out.append(_table(["split", "calls", *LABELS, *STYLES], rows))
    by = Counter((i["scenario"], i["split"]) for i in items)
    out.append("\nCalls by scenario and split:\n\n")
    out.append(
        _table(["scenario", *SPLITS], [[s, *(by[(s, sp)] for sp in SPLITS)] for s in SCENARIOS])
    )
    if shortfall:
        out.append(
            f"\nShort of agreed calls (scenario/label: missing): {json.dumps(dict(sorted(shortfall.items())))}\n"
        )
    if skipped:
        out.append(
            f"\nAgreed calls skipped as near-duplicates of a chosen call: {', '.join(skipped)}\n"
        )
    out.append("\n## Agreement\n")
    rows = []
    for s in SCENARIOS:
        keys = sorted(k for k, r in drafts.items() if r["scenario"] == s)
        a = sum(1 for k in keys if first[k] == drafts[k]["label"])
        b = sum(1 for k in keys if second[k] == drafts[k]["label"])
        both = sum(1 for k in keys if first[k] == second[k] == drafts[k]["label"])
        same = sum(1 for k in keys if first[k] == second[k])
        kept = sum(1 for i in items if i["scenario"] == s)
        rows.append([s, len(keys), a, b, both, same, kept])
    total = [sum(r[c] for r in rows) for c in range(1, 7)]
    out.append(
        f"Per scenario: calls written, then the calls where each labeller ({names[0]}, {names[1]}) gave the written label, both did, the two labellers agree with each other (whatever the label), and the calls kept:\n\n"
    )
    out.append(
        _table(
            [
                "scenario",
                "written",
                names[0],
                names[1],
                "both = written",
                "labellers agree",
                "kept",
            ],
            [*rows, ["all", *total]],
        )
    )
    for name, labels in zip(names, firsts, strict=True):
        out.append(f"\nWritten label (rows) against {name}'s label (columns):\n\n")
        cells = Counter((drafts[k]["label"], labels[k]) for k in drafts)
        out.append(
            _table(
                ["written", *LABELS], [[w, *(cells[(w, lab)] for lab in LABELS)] for w in LABELS]
            )
        )
    k = kappa(first, second)
    out.append(
        f"\nCohen's kappa between the two labellers: {'n/a (every label alike)' if k is None else f'{k:.3f}'}. Notes where a labeller hesitated: {names[0]} {notes[0]}, {names[1]} {notes[1]}.\n"
    )
    left = sorted(k for k in drafts if not first[k] == second[k] == drafts[k]["label"])
    out.append(
        f"\nCalls where a labeller did not give the written label ({len(left)}): {', '.join(left) if left else 'none'}.\n"
    )
    return "".join(out)


def labeller_name(path: Path) -> str:
    return (
        path.parent.name.removeprefix("labeller-")
        if path.name == "labels.jsonl"
        else path.stem.removeprefix("labels-")
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("drafts", nargs="+", type=Path)
    parser.add_argument("--refs", type=Path, required=True)
    parser.add_argument("--labels-1", type=Path, required=True)
    parser.add_argument("--labels-2", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--section", type=Path, default=None)
    args = parser.parse_args()
    section_path = args.section or args.out.resolve().parent / "labelling" / "readme-counts.md"

    drafts = {r["key"]: r for path in args.drafts for r in read_jsonl(path)}
    refs: dict[str, str] = json.loads(args.refs.read_text(encoding="utf-8"))
    if set(refs.values()) != set(drafts):
        raise SystemExit("blind-refs.json and the drafts name different calls")
    first, notes_1 = read_labels(args.labels_1, refs, set(drafts))
    second, notes_2 = read_labels(args.labels_2, refs, set(drafts))

    agree = {k for k in drafts if first[k] == second[k] == drafts[k]["label"]}
    kept_by: dict[tuple[str, str], list[Row]] = defaultdict(list)
    for key in sorted(agree):
        kept_by[(drafts[key]["scenario"], drafts[key]["label"])].append(drafts[key])
    chosen, shortfall, skipped = choose(kept_by)
    split_of = deal(chosen)

    ordered = sorted(chosen, key=lambda r: (SCENARIOS.index(r["scenario"]), r["key"]))
    items: list[Row] = []
    manner_of: dict[str, str] = {}
    for n, r in enumerate(ordered, 1):
        key = f"wtsh-{n:03d}"
        items.append(
            {
                "key": key,
                "split": split_of[r["key"]],
                "label": r["label"],
                "text": r["text"],
                "scenario": r["scenario"],
                "style": r["style"],
                "channel": "call",
            }
        )
        if r["manner"]:
            manner_of[key] = r["manner"]
    missing = [
        f"{split}/{style}"
        for split in SPLITS
        for style in STYLES
        if not any(i["split"] == split and i["style"] == style for i in items)
    ]
    if missing:
        raise SystemExit(f"build stopped, nothing written: no call for {', '.join(missing)}")

    written = Counter(r["scenario"] for r in drafts.values())
    kept = Counter(drafts[k]["scenario"] for k in agree)
    both_agree = sum(1 for k in drafts if first[k] == second[k])
    provenance = {
        "source": "experiments/datasets/wts-hinglish/README.md",
        "texts": "synthetic outbound sales calls in Hinglish (code-mixed Hindi and English in Latin script) and Hindi in Devanagari, written by two model writers in the slice 4.12 build session, from the annotation contract alone, with fictional institutions and people",
        "labels": "the label each call was written for, kept only where two independent blind model labellers (text only, shuffled, neutral references) both gave it",
        "provisional": "model-written and model-labelled: every number from this version says so, until a Hindi speaker annotates it through the tool and that version replaces it (question 21)",
        "written": dict(sorted(written.items())),
        "kept_by_both_labellers": dict(sorted(kept.items())),
        "labellers_agreed_with_each_other": both_agree,
        "labellers_agreed_with_the_written_label": len(agree),
        "style": "the script of the customer's turns: hinglish_roman or hinglish_devanagari; the agent speaks English or romanized Hinglish in both",
        "manner_of_varied_style_calls": dict(sorted(manner_of.items())),
        "checked": "no near-duplicate or containment with any wts-synthetic v1, wts-calls or wts-multichannel text, no copy of a baseline training or probe line, no near-duplicate pair across splits, the version 1 English opt-out rule on no call outside opt_out, the bare-reply rule (Unicode letters) on exactly the thin_reply calls, and the script rule on every call; opt_out calls are not required to trip any guard",
    }
    manifest = {
        "version": 0,
        "rule": "seeded, stratified per scenario: 4 test, 2 val, 4 train of each scenario's 10, its calls sorted by label and style before they are dealt (so a label with few calls in a scenario may miss a split), Devanagari calls spread 2:2:1 over test, train, val",
        "seed": SEED,
        "label_rule": LABEL_RULE,
        "provisional": True,
        "provenance": provenance,
        "leakage_report": {},
    }
    args.out.mkdir(parents=True, exist_ok=True)
    body = "".join(json.dumps(i, ensure_ascii=False, sort_keys=True) + "\n" for i in items)
    (args.out / "items.jsonl").write_text(body, encoding="utf-8")
    (args.out / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8"
    )
    names = [labeller_name(args.labels_1), labeller_name(args.labels_2)]
    section_path.parent.mkdir(parents=True, exist_ok=True)
    section_path.write_text(
        section(items, drafts, (first, second), names, (notes_1, notes_2), shortfall, skipped),
        encoding="utf-8",
    )

    counts = Counter((i["scenario"], i["split"], i["label"]) for i in items)
    print(f"{len(items)} items; sha256 of items.jsonl {hashlib.sha256(body.encode()).hexdigest()}")
    print(
        f"labellers agreed with each other on {both_agree}/{len(drafts)}, with the written label on {len(agree)}"
    )
    if shortfall:
        print("SHORT of agreed calls:", json.dumps(shortfall))
    if skipped:
        print("skipped as near-duplicates:", ", ".join(skipped))
    for scenario in SCENARIOS:
        print(f"  {scenario:20} written {written[scenario]:3} kept {kept[scenario]:3}  ", end="")
        print(
            ", ".join(
                f"{s}:{lab[0]}={counts[(scenario, s, lab)]}"
                for s in SPLITS
                for lab in sorted(TARGETS[scenario])
            )
        )


if __name__ == "__main__":
    main()

"""Build wts-calls v0 from the written calls and the two blind labellings.

A call is kept only where both labellers gave the label it was written for. From the
kept calls, each scenario takes its target counts per label (and, for varied_style, an
even spread of styles), the lowest draft keys first. Each kept call gets a stable key
(`wtsc-001` ...) in scenario order. Splits are seeded and stratified: within a
scenario, the calls sorted by label and style and shuffled are dealt through the pattern
test, train, test, train, val, which gives 12 test, 12 train and 6 val of 30 and keeps
each label's share alike in every split.

Usage (from this folder): python3 build_v0.py drafts.jsonl --refs blind-refs.json \
       --labels-1 labels-sonnet.jsonl --labels-2 labels-fable.jsonl --out ../v0
Writes <folder>/items.jsonl and <folder>/manifest.json (the export layout of slice 4.1)
and prints the counts. Deterministic: the same inputs give the same bytes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

SEED = 20261122
PATTERN = ("test", "train", "test", "train", "val")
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
TARGETS: dict[str, dict[str, int]] = {
    "clear_interest": {"INTERESTED": 30},
    "explicit_rejection": {"DISENGAGED": 30},
    "polite_deflection": {"UNCERTAIN": 30},
    "not_now": {"UNCERTAIN": 22, "INTERESTED": 8},
    "contradictory": {"UNCERTAIN": 24, "INTERESTED": 3, "DISENGAGED": 3},
    "varied_style": {"INTERESTED": 10, "UNCERTAIN": 10, "DISENGAGED": 10},
    "opt_out": {"DISENGAGED": 30},
    "thin_reply": {"UNCERTAIN": 30},
}
STYLES = ("terse", "verbose", "code_mixed", "indirect")
LABEL_RULE = "wts-label-rule-1"


def read_jsonl(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def pick(candidates: list[dict[str, object]], scenario: str, label: str, n: int) -> list[dict[str, object]]:
    """The first `n` by draft key; for varied_style, styles taken in turn."""
    ordered = sorted(candidates, key=lambda r: str(r["key"]))
    if scenario != "varied_style":
        return ordered[:n]
    by_style = {style: [r for r in ordered if r["style"] == style] for style in STYLES}
    chosen: list[dict[str, object]] = []
    while len(chosen) < n and any(by_style.values()):
        for style in STYLES:
            if by_style[style] and len(chosen) < n:
                chosen.append(by_style[style].pop(0))
    return chosen


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("drafts", nargs="+", type=Path)
    parser.add_argument("--refs", type=Path, required=True)
    parser.add_argument("--labels-1", type=Path, required=True)
    parser.add_argument("--labels-2", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    drafts = {str(r["key"]): r for path in args.drafts for r in read_jsonl(path)}
    refs: dict[str, str] = json.loads(args.refs.read_text())
    first = {refs[str(r["ref"])]: str(r["label"]) for r in read_jsonl(args.labels_1)}
    second = {refs[str(r["ref"])]: str(r["label"]) for r in read_jsonl(args.labels_2)}
    assert set(first) == set(drafts) == set(second), "every draft labelled twice"

    agree = {k for k in drafts if first[k] == second[k] == drafts[k]["label"]}
    kept_by: dict[tuple[str, str], list[dict[str, object]]] = defaultdict(list)
    for key in agree:
        row = drafts[key]
        kept_by[(str(row["scenario"]), str(row["label"]))].append(row)

    chosen: list[dict[str, object]] = []
    shortfall: dict[str, int] = {}
    for scenario in SCENARIOS:
        for label, n in TARGETS[scenario].items():
            got = pick(kept_by[(scenario, label)], scenario, label, n)
            if len(got) < n:
                shortfall[f"{scenario}/{label}"] = n - len(got)
            chosen.extend(got)
    if shortfall:
        print("SHORT of agreed calls:", json.dumps(shortfall))

    rng = random.Random(SEED)
    items: list[dict[str, object]] = []
    split_of: dict[str, str] = {}
    for scenario in SCENARIOS:
        rows = [r for r in chosen if r["scenario"] == scenario]
        groups: dict[str, list[dict[str, object]]] = defaultdict(list)
        for r in sorted(rows, key=lambda r: str(r["key"])):
            groups[str(r["label"])].append(r)
        dealt: list[dict[str, object]] = []
        for turn, label in enumerate(sorted(groups)):
            # Styles in turn (varied_style), each shuffled, the order rotated per label so
            # that every split, val included, gets each style.
            by_style: dict[str, list[dict[str, object]]] = defaultdict(list)
            for r in groups[label]:
                by_style[str(r["style"])].append(r)
            styles = sorted(by_style)
            for style in styles[turn % len(styles) :] + styles[: turn % len(styles)]:
                members = by_style[style][:]
                rng.shuffle(members)
                dealt.extend(members)
        for i, r in enumerate(dealt):
            split_of[str(r["key"])] = PATTERN[i % len(PATTERN)]
    ordered = sorted(chosen, key=lambda r: (SCENARIOS.index(str(r["scenario"])), str(r["key"])))
    for n, r in enumerate(ordered, 1):
        item: dict[str, object] = {
            "key": f"wtsc-{n:03d}",
            "split": split_of[str(r["key"])],
            "label": r["label"],
            "text": r["text"],
            "scenario": r["scenario"],
            "channel": "call",
        }
        if r["style"]:
            item["style"] = r["style"]
        items.append(item)

    written = Counter(str(r["scenario"]) for r in drafts.values())
    kept = Counter(str(drafts[k]["scenario"]) for k in agree)
    both_agree = sum(1 for k in drafts if first[k] == second[k])
    provenance = {
        "source": "experiments/datasets/wts-calls/README.md",
        "texts": "synthetic outbound sales calls written by a model (Claude Opus) in the slice 4.3 build session, "
        "from the annotation contract alone, with fictional institutions and people",
        "labels": "the label each call was written for, kept only where two independent blind model "
        "labellers (Claude Sonnet and Claude Fable, text only, shuffled, neutral references) both gave it",
        "provisional": "model-written and model-labelled: every number from this version says so, until two "
        "people annotate it through the tool and their version replaces it",
        "written": dict(sorted(written.items())),
        "kept_by_both_labellers": dict(sorted(kept.items())),
        "labellers_agreed_with_each_other": both_agree,
        "labellers_agreed_with_the_written_label": len(agree),
        "checked": "no near-duplicate or containment with any wts-synthetic v1 text, no copy of a baseline "
        "training or probe line, the opt-out rule on exactly the opt_out calls and the bare-reply rule "
        "on exactly the thin_reply calls (the worker's guards)",
    }
    manifest = {
        "version": 0,
        "rule": "seeded, stratified per scenario and label: 12 test, 6 val, 12 train of each scenario's 30",
        "seed": SEED,
        "label_rule": LABEL_RULE,
        "provisional": True,
        "provenance": provenance,
        "leakage_report": {},
    }
    args.out.mkdir(parents=True, exist_ok=True)
    body = "".join(json.dumps(i, ensure_ascii=False, sort_keys=True) + "\n" for i in items)
    (args.out / "items.jsonl").write_text(body, encoding="utf-8")
    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    counts = Counter((str(i["scenario"]), str(i["split"]), str(i["label"])) for i in items)
    print(f"{len(items)} items; sha256 of items.jsonl {hashlib.sha256(body.encode()).hexdigest()}")
    print(f"labellers agreed with each other on {both_agree}/{len(drafts)}, with the written label on {len(agree)}")
    for scenario in SCENARIOS:
        print(f"  {scenario:20} written {written[scenario]:3} kept {kept[scenario]:3}  ", end="")
        print(", ".join(f"{s}:{l[0]}={counts[(scenario, s, l)]}" for s in ("train", "val", "test") for l in sorted(TARGETS[scenario])))


if __name__ == "__main__":
    main()

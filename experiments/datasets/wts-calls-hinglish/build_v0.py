"""Build wts-calls-hinglish v0: `wts-calls` v0 and `wts-hinglish` v0 in one folder, for the
Hinglish track's training (`experiments/hinglish/README.md`).

It composes and invents nothing. `items.jsonl` is the two versions' `items.jsonl` files, one
after the other, byte for byte: every item keeps its key (`wtsc-` and `wtsh-` never collide),
split, label, text, scenario and style (a `wts-calls` item has a style only where it was
written with one, and none is added). So each item keeps the split of its source, a test item
stays a test item, and the composite's test split is its two sources' test splits.
`manifest.json` says what it was made of, with each source's file hashes.

Usage (from anywhere; plain Python, no dependencies):
    python3 build_v0.py --calls ../wts-calls/v0 --hinglish ../wts-hinglish/v0 --out v0
Deterministic: the same inputs give the same bytes, and nothing depends on the clock.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

ITEMS = "items.jsonl"
MANIFEST = "manifest.json"
SOURCES = ("wts-calls", "wts-hinglish")  # the order of the composite's items


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _lines(data: bytes) -> list[dict[str, object]]:
    return [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]


def compose(sources: dict[str, Path]) -> tuple[bytes, bytes]:
    """The composite's `items.jsonl` and `manifest.json` bytes, from the two source folders."""
    body = b""
    described: dict[str, object] = {}
    seen: set[str] = set()
    for name in SOURCES:
        items_bytes = (sources[name] / ITEMS).read_bytes()
        manifest_bytes = (sources[name] / MANIFEST).read_bytes()
        manifest = json.loads(manifest_bytes)
        items = _lines(items_bytes)
        keys = {str(item["key"]) for item in items}
        if keys & seen or len(keys) != len(items):
            msg = f"{name}: an item key is repeated"
            raise SystemExit(msg)
        if not manifest.get("provisional") or manifest.get("label_rule") != "wts-label-rule-1":
            msg = f"{name}: expected a provisional version under wts-label-rule-1"
            raise SystemExit(msg)
        seen |= keys
        if not items_bytes.endswith(b"\n"):
            msg = f"{name}: items.jsonl does not end with a newline"
            raise SystemExit(msg)
        body += items_bytes
        described[name] = {
            "version": manifest["version"],
            "items": len(items),
            "splits": dict(sorted(Counter(str(item["split"]) for item in items).items())),
            "items_sha256": _sha256(items_bytes),
            "manifest_sha256": _sha256(manifest_bytes),
            "source": f"experiments/datasets/{name}/README.md",
        }
    manifest = {
        "label_rule": "wts-label-rule-1",
        "leakage_report": {},
        "provenance": {
            "composed_from": described,
            "labels": "each source's own: the label a model writer wrote the call for, kept "
            "only where two independent blind model labellers both gave it",
            "provisional": "model-written and model-labelled: every number from this version "
            "says so, until a Hindi speaker annotates the Hinglish calls and people annotate "
            "the others through the tool (open questions 1 and 21)",
            "source": "experiments/datasets/wts-calls-hinglish/README.md",
            "style": "as the sources have it: `hinglish_roman` or `hinglish_devanagari` on "
            "every Hinglish call, a manner (`terse`, `verbose`, `code_mixed`, `indirect`) on "
            "the `wts-calls` varied-style calls, none on the other `wts-calls` calls",
            "texts": "the two sources' texts, unchanged",
        },
        "provisional": True,
        "rule": "no new split: every item keeps the split of its source version, so the "
        "composite's train, val and test are its sources' train, val and test; written for "
        "training on both and selecting on the Hinglish val items, and its test split is "
        "never read for training or selection",
        "version": 0,
    }
    text = json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    return body, text.encode("utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--calls", type=Path, required=True, help="wts-calls v0's folder")
    parser.add_argument("--hinglish", type=Path, required=True, help="wts-hinglish v0's folder")
    parser.add_argument("--out", type=Path, required=True, help="the folder to write")
    args = parser.parse_args()
    items, manifest = compose({"wts-calls": args.calls, "wts-hinglish": args.hinglish})
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / ITEMS).write_bytes(items)
    (args.out / MANIFEST).write_bytes(manifest)
    splits = Counter(str(item["split"]) for item in _lines(items))
    sys.stdout.write(f"{sum(splits.values())} items: {dict(sorted(splits.items()))}\n")


if __name__ == "__main__":
    main()

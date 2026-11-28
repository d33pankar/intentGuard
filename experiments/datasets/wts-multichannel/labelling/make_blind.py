"""Make the two blind labelling packets for `wts-multichannel` v0, and `blind-refs.json`.

Usage (from this folder):
    uv run --project ../../../../apps/api python make_blind.py drafts.jsonl --refs blind-refs.json \
        --packets <the first labeller's folder>/to-label.jsonl \
                  <the second labeller's folder>/to-label.jsonl

The drafts are held to `check_cases.py` first: nothing is written on any problem. Each case
gets one neutral reference (`r-` and six hex digits, drawn at random), the same in both
packets; each packet holds every case once, in its own shuffled order (the two orders
differ). A packet line is `{"ref", "texts": [{"order", "channel", "text"}, ...]}`: the case's
stored texts in time order (`check_cases.stored_text`), a form's with its `rating` and
`max_rating` beside the text. Nothing else: no key, scenario or label. `blind-refs.json`
maps each reference to its draft key.

Existing outputs are never overwritten without `--force`: the labels name the references,
so new references would orphan them. `--seed` makes the references and the shuffles
reproducible (the self-tests); without it they come from the system's randomness.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import random
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

REF_PREFIX = "r-"
REF_HEX = 6
PACKETS = 2
SHUFFLE_TRIES = 100
_RAW_LINE_BREAKS = {"\x85": "\\u0085", "\u2028": "\\u2028", "\u2029": "\\u2029"}

Case = Any  # a check_cases.Case: the checker is loaded by path


def _load_checker() -> ModuleType:
    path = Path(__file__).resolve().with_name("check_cases.py")
    spec = importlib.util.spec_from_file_location("check_cases", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


cc = _load_checker()


def references(keys: Sequence[str], rng: random.Random) -> dict[str, str]:
    """A distinct neutral reference for each draft key: reference -> key."""
    refs: dict[str, str] = {}
    for key in keys:
        while True:
            ref = f"{REF_PREFIX}{rng.getrandbits(4 * REF_HEX):0{REF_HEX}x}"
            if ref not in refs:
                refs[ref] = key
                break
    return refs


def packet_line(ref: str, case: Case) -> dict[str, object]:
    """One case as a labeller sees it: its stored texts in time order, nothing else."""
    texts: list[dict[str, object]] = []
    for text in case.texts:
        entry: dict[str, object] = {"order": text.order, "channel": text.channel}
        if text.form is not None:
            entry["rating"] = text.form.rating
            entry["max_rating"] = text.form.max_rating
        entry["text"] = text.stored
        texts.append(entry)
    return {"ref": ref, "texts": texts}


def shuffles(refs: Sequence[str], rng: random.Random, count: int = PACKETS) -> list[list[str]]:
    """`count` shuffled orders of `refs`, pairwise different when there are two or more."""
    orders: list[list[str]] = []
    for _ in range(count):
        order = list(refs)
        for _ in range(SHUFFLE_TRIES):
            rng.shuffle(order)
            if len(refs) < 2 or order not in orders:  # one reference has one order
                break
        orders.append(order)
    return orders


def _json_line(value: Mapping[str, object]) -> str:
    line = json.dumps(value, ensure_ascii=False, allow_nan=False)
    for raw, escaped in _RAW_LINE_BREAKS.items():
        line = line.replace(raw, escaped)
    return line


def make(cases: Sequence[Case], rng: random.Random) -> tuple[dict[str, str], list[bytes]]:
    """The references (reference -> key) and the packets' bytes. Pure given `rng`."""
    keys = [case.key for case in cases]
    refs = references(keys, rng)
    by_key = {case.key: case for case in cases}
    packets = [
        "".join(_json_line(packet_line(ref, by_key[refs[ref]])) + "\n" for ref in order).encode()
        for order in shuffles(sorted(refs), rng)
    ]
    return refs, packets


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Make the blind labelling packets.")
    parser.add_argument("drafts", nargs="+", type=Path)
    parser.add_argument("--refs", type=Path, required=True)
    parser.add_argument("--packets", type=Path, nargs=PACKETS, required=True)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    outputs = [args.refs, *args.packets]
    if len({path.resolve() for path in outputs}) != len(outputs):
        print("make_blind: the references and the two packets need three different paths")
        return 1
    if not args.force and (existing := [str(path) for path in outputs if path.exists()]):
        print(f"make_blind: stopped, {', '.join(existing)} exist (labels name the references)")
        return 1
    if missing := [str(path) for path in args.drafts if not path.is_file()]:
        print(f"make_blind: no such file: {', '.join(missing)}")
        return 2
    report = cc.check(cc.read_lines(args.drafts), cc.load_references())
    if report.problems:
        for problem in report.problems:
            print(problem.line())
        print(f"make_blind: stopped, the drafts fail check_cases.py ({len(report.problems)})")
        return 1
    rng = random.SystemRandom() if args.seed is None else random.Random(args.seed)  # noqa: S311
    refs, packets = make(report.cases, rng)
    for path, data in zip(args.packets, packets, strict=True):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    body = json.dumps(dict(sorted(refs.items())), indent=1, ensure_ascii=False) + "\n"
    args.refs.write_text(body, encoding="utf-8")
    packets_at = ", ".join(map(str, args.packets))
    print(f"{len(refs)} cases; references in {args.refs}; packets in {packets_at}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

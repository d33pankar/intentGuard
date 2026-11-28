"""Make the two blind labelling packets for `wts-hinglish` v0, and `blind-refs.json`.

Usage (from apps/api):
    uv run python ../../experiments/datasets/wts-hinglish/labelling/make_blind.py \
        ../../experiments/datasets/wts-hinglish/labelling/writer-a/drafts.jsonl \
        ../../experiments/datasets/wts-hinglish/labelling/writer-b/drafts.jsonl \
        [--labellers sonnet fable] [--seed N] [--force] [--partial]

Writes, next to this script:
    labeller-<name>/to-label.jsonl   one call per line, `{"ref", "text"}`, the call's text and
                                     nothing else (no key, scenario, label, style or manner),
                                     shuffled; the two labellers' orders differ
    blind-refs.json                  each neutral reference (`r-` and six hex digits, drawn at
                                     random, the same in both packets) -> the draft key

The drafts are held to `check_drafts.py` first (both files together, so overlaps across the
writers count): nothing is written on any problem. Existing outputs are never overwritten
without `--force`: the labels name the references, so new references would orphan them.
`--seed` makes the references and the shuffles reproducible (the self-tests); without it
they come from the system's randomness.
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

HERE = Path(__file__).resolve().parent
REF_PREFIX = "r-"
REF_HEX = 6
DEFAULT_LABELLERS = ("sonnet", "fable")
SHUFFLE_TRIES = 100
_RAW_LINE_BREAKS = {"\x85": "\\u0085", " ": "\\u2028", " ": "\\u2029"}


def _load_checker() -> ModuleType:
    path = HERE / "check_drafts.py"
    spec = importlib.util.spec_from_file_location("check_drafts", path)
    if spec is None or spec.loader is None:
        msg = f"cannot load {path}"
        raise ImportError(msg)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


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


def shuffles(refs: Sequence[str], rng: random.Random, count: int) -> list[list[str]]:
    """`count` shuffled orders of `refs`, pairwise different when there are two or more."""
    orders: list[list[str]] = []
    for _ in range(count):
        order = list(refs)
        for _ in range(SHUFFLE_TRIES):
            rng.shuffle(order)
            if len(refs) < 2 or order not in orders:
                break
        orders.append(order)
    return orders


def _json_line(value: Mapping[str, object]) -> str:
    line = json.dumps(value, ensure_ascii=False, allow_nan=False)
    for raw, escaped in _RAW_LINE_BREAKS.items():
        line = line.replace(raw, escaped)
    return line


def make(
    rows: Sequence[Mapping[str, object]], rng: random.Random, packets: int
) -> tuple[dict[str, str], list[bytes]]:
    """The references (reference -> key) and each packet's bytes. Pure given `rng`."""
    text_of = {str(row["key"]): str(row["text"]) for row in rows}
    refs = references(sorted(text_of), rng)
    return refs, [
        "".join(
            _json_line({"ref": ref, "text": text_of[refs[ref]]}) + "\n" for ref in order
        ).encode()
        for order in shuffles(sorted(refs), rng, packets)
    ]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Make the blind labelling packets.")
    parser.add_argument("drafts", nargs="+", type=Path)
    parser.add_argument("--labellers", nargs="+", default=list(DEFAULT_LABELLERS))
    parser.add_argument("--out-dir", type=Path, default=HERE)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--partial", action="store_true", help="pass to the checker (self-tests)")
    args = parser.parse_args(argv)
    if len(args.labellers) < 2 or len(set(args.labellers)) != len(args.labellers):
        print("make_blind: two or more different labeller names are needed")
        return 1
    packets = [args.out_dir / f"labeller-{name}" / "to-label.jsonl" for name in args.labellers]
    refs_path = args.out_dir / "blind-refs.json"
    if not args.force and (existing := [str(p) for p in (refs_path, *packets) if p.exists()]):
        print(f"make_blind: stopped, {', '.join(existing)} exist (labels name the references)")
        return 1
    if missing := [str(p) for p in args.drafts if not p.is_file()]:
        print(f"make_blind: no such file: {', '.join(missing)}")
        return 2
    cd = _load_checker()
    files = {str(p): p.read_text(encoding="utf-8") for p in args.drafts}
    problems, _ = cd.check(files, cd.load_references(), partial=args.partial)
    if problems:
        for problem in problems:
            print(problem.line())
        print(f"make_blind: stopped, the drafts fail check_drafts.py ({len(problems)})")
        return 1
    rows = [
        json.loads(line) for body in files.values() for line in body.splitlines() if line.strip()
    ]
    rng = random.SystemRandom() if args.seed is None else random.Random(args.seed)
    refs, data = make(rows, rng, len(packets))
    for path, body in zip(packets, data, strict=True):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    refs_path.write_text(
        json.dumps(dict(sorted(refs.items())), indent=1, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(
        f"{len(refs)} calls; references in {refs_path}; packets in {', '.join(map(str, packets))}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

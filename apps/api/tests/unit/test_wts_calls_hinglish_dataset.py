"""`wts-calls-hinglish` version 0 (`experiments/datasets/wts-calls-hinglish/`, slice 4.12): its
bytes are pinned, as its two sources' are, and it is held to what it is made of.

The version composes and invents nothing: `items.jsonl` is `wts-calls` v0's and `wts-hinglish`
v0's item files one after the other, so every item keeps its key, split, label, text,
scenario and style, and its test split is its sources' test splits. It is provisional, as
both are: model-written and model-labelled calls. A changed byte fails here before any
number from it moves.

The hashes below were pinned when version 0 was built (2026-11-24).
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

from intentguard.domain.near_duplicates import overlaps, tokens
from intentguard.scoring.dataset_files import FROZEN_LABEL_RULE, read_folder

REPO = Path(__file__).resolve().parents[4]
FOLDER = REPO / "experiments" / "datasets" / "wts-calls-hinglish"
VERSION = FOLDER / "v0"
CALLS = REPO / "experiments" / "datasets" / "wts-calls" / "v0"
HINGLISH = REPO / "experiments" / "datasets" / "wts-hinglish" / "v0"

PINNED = {
    "items.jsonl": "7af183cb49922ff236ed73b88b82d7265b1d9316795222c9db5ef6b3ad595e16",
    "manifest.json": "82dad566980185a2c2b613a8b6f54b0cc3157e34522ea0f88a98b2ef6890b55e",
}
CONTENT_SHA256 = "d73c761e59f01458fa2841d6fc981f66c24f548d48ccf74575b863784ae408d0"
MANIFEST_SHA256 = "8b1a2b55ace3e230198d20019cce46e09ff787d934325e4bc66e0eee0dcc66c3"
STYLES = ("hinglish_roman", "hinglish_devanagari")


def _lines(folder: Path) -> list[dict[str, str]]:
    text = (folder / "items.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def test_the_files_keep_their_bytes() -> None:
    hashes = {name: hashlib.sha256((VERSION / name).read_bytes()).hexdigest() for name in PINNED}

    assert hashes == PINNED, f"pin these: {hashes}"
    listed = sorted(path.name for path in VERSION.iterdir() if not path.name.startswith("."))
    assert listed == sorted(PINNED)


def test_the_reader_registers_a_provisional_version_zero() -> None:
    files = read_folder(VERSION)

    assert (files.layout, files.version, files.task) == ("export", 0, "intent")
    assert files.provisional and files.label_rule == FROZEN_LABEL_RULE
    assert {split: files.split_size(split) for split in ("train", "val", "test")} == {
        "train": 128,
        "val": 64,
        "test": 128,
    }
    assert files.files == PINNED, f"pin these: {files.files}"
    assert (files.content_sha256, files.manifest_sha256) == (CONTENT_SHA256, MANIFEST_SHA256), (
        f"pin these: {files.content_sha256} {files.manifest_sha256}"
    )


def test_the_items_are_the_two_sources_items_byte_for_byte() -> None:
    body = (VERSION / "items.jsonl").read_bytes()

    assert body == (CALLS / "items.jsonl").read_bytes() + (HINGLISH / "items.jsonl").read_bytes()
    keys = [item["key"] for item in _lines(VERSION)]
    assert len(keys) == len(set(keys)) == 320
    assert keys[:240] == [item["key"] for item in _lines(CALLS)]
    assert keys[240:] == [item["key"] for item in _lines(HINGLISH)]
    assert {key[:5] for key in keys} == {"wtsc-", "wtsh-"}


def test_every_item_keeps_the_split_of_its_source_and_no_hinglish_test_call_trains() -> None:
    items = _lines(VERSION)
    source = {item["key"]: item["split"] for item in _lines(CALLS) + _lines(HINGLISH)}

    assert {item["key"]: item["split"] for item in items} == source
    splits = Counter((item["key"][:5], item["split"]) for item in items)
    assert splits == {
        ("wtsc-", "train"): 96,
        ("wtsc-", "val"): 48,
        ("wtsc-", "test"): 96,
        ("wtsh-", "train"): 32,
        ("wtsh-", "val"): 16,
        ("wtsh-", "test"): 32,
    }
    train_val = {item["text"] for item in items if item["split"] != "test"}
    test = {item["text"] for item in items if item["split"] == "test"}
    assert train_val.isdisjoint(test)


def test_no_test_call_near_duplicates_or_contains_a_train_or_val_call() -> None:
    """`near_duplicates.overlaps` over the composed items: no near-duplicate pair and no
    containment (either way round) links a test item to a train or val item, so the test split
    holds nothing the models train or select on, in whole or in part. Each source's own test
    holds its items against the other datasets, never one source against the other."""
    items = _lines(VERSION)
    split_of = {item["key"]: item["split"] for item in items}

    found = overlaps({item["key"]: tokens(item["text"]) for item in items})

    across = [
        pair
        for pair in (*found.near, *found.contained)
        if (split_of[pair[0]] == "test") != (split_of[pair[1]] == "test")
    ]
    assert across == []


def test_the_hinglish_items_are_the_ones_with_a_hinglish_style() -> None:
    items = _lines(VERSION)

    styled = {item["key"] for item in items if item.get("style") in STYLES}
    assert styled == {item["key"] for item in items if item["key"].startswith("wtsh-")}
    assert Counter(item["style"] for item in items if item["key"] in styled) == {
        "hinglish_roman": 62,
        "hinglish_devanagari": 18,
    }
    # `wts-calls` items were not given a style: only its varied-style calls carry a manner.
    manners = {
        item["style"] for item in items if item["key"].startswith("wtsc-") and "style" in item
    }
    assert manners == {"terse", "verbose", "code_mixed", "indirect"}


def test_the_manifest_names_its_sources_and_their_hashes() -> None:
    manifest = json.loads((VERSION / "manifest.json").read_text(encoding="utf-8"))
    composed = manifest["provenance"]["composed_from"]

    assert manifest["provisional"] is True and manifest["version"] == 0
    assert set(composed) == {"wts-calls", "wts-hinglish"}
    for name, folder in (("wts-calls", CALLS), ("wts-hinglish", HINGLISH)):
        assert (
            composed[name]["items_sha256"]
            == hashlib.sha256((folder / "items.jsonl").read_bytes()).hexdigest()
        )
        assert (
            composed[name]["manifest_sha256"]
            == hashlib.sha256((folder / "manifest.json").read_bytes()).hexdigest()
        )
        assert composed[name]["items"] == len(_lines(folder))


def test_the_build_script_rebuilds_the_version(tmp_path: Path) -> None:
    out = tmp_path / "v0"
    subprocess.run(  # noqa: S603 - a script of this repository, fixed arguments
        [
            sys.executable,
            "-I",
            str(FOLDER / "build_v0.py"),
            "--calls",
            str(CALLS),
            "--hinglish",
            str(HINGLISH),
            "--out",
            str(out),
        ],
        check=True,
        capture_output=True,
    )

    for name in PINNED:
        assert (out / name).read_bytes() == (VERSION / name).read_bytes(), name

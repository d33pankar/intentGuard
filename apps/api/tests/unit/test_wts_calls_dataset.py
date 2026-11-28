"""`wts-calls` version 0 (`experiments/datasets/wts-calls/`, slice 4.3): its bytes are
pinned, as the frozen benchmark's are, and it is held to the rules it was built by.

The version is provisional: model-written calls, kept where two blind model
labellers gave the written label (the folder's README). A changed byte fails here
before any number from it moves; a rule the calls were checked against in the build
session is checked again here, on the texts themselves (tests read the files; the
application reads texts only through `FileDataset.records`).
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

from intentguard.domain.near_duplicates import (
    contained,
    copies_a_line,
    near_duplicates,
    overlaps,
    tokens,
)
from intentguard.domain.signals import bare_response_detected, opt_out_detected
from intentguard.scoring.baseline import CLEAR_CORPUS, PROBE_CORPUS
from intentguard.scoring.dataset_files import FROZEN_LABEL_RULE, read_folder
from intentguard.scoring.pipeline import prepare

REPO = Path(__file__).resolve().parents[4]
FOLDER = REPO / "experiments" / "datasets" / "wts-calls"
VERSION = FOLDER / "v0"
LABELLING = FOLDER / "labelling"
FROZEN = REPO / "datasets" / "synthetic" / "wts_benchmark.jsonl"
PINNED = {
    "items.jsonl": "fc5bf2e4caa813969909cc01b5231fa35579436e2e9e07901b3c835862a957ee",
    "manifest.json": "587b8b2b17c99ea9e0b4f8b2fb5ba9a9ffa97ab43688cf1399ececf432fb8ec5",
}
CONTENT_SHA256 = "b154996a77be4a4d9260d5404879cdc02fb989562079b0f7d78376ee3e9051d3"
MANIFEST_SHA256 = "9b0788c54197dfe56cd1d0573abda8fda0d62fd87275e95a1acc28fe457c322d"
SCENARIOS = (
    "clear_interest",
    "contradictory",
    "explicit_rejection",
    "not_now",
    "opt_out",
    "polite_deflection",
    "thin_reply",
    "varied_style",
)


def _items() -> list[dict[str, str]]:
    lines = (VERSION / "items.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def test_the_files_keep_their_bytes() -> None:
    hashes = {name: hashlib.sha256((VERSION / name).read_bytes()).hexdigest() for name in PINNED}

    assert hashes == PINNED
    listed = sorted(path.name for path in VERSION.iterdir() if not path.name.startswith("."))
    assert listed == sorted(PINNED)


def test_the_reader_registers_a_provisional_version_zero() -> None:
    files = read_folder(VERSION)

    assert files.files == PINNED
    assert (files.layout, files.version, files.seed, files.task) == (
        "export",
        0,
        20261122,
        "intent",
    )
    assert files.provisional and files.label_rule == FROZEN_LABEL_RULE
    assert (files.content_sha256, files.manifest_sha256) == (CONTENT_SHA256, MANIFEST_SHA256)
    assert {split: files.split_size(split) for split in ("train", "val", "test")} == {
        "train": 96,
        "val": 48,
        "test": 96,
    }


def test_each_scenario_holds_thirty_calls_with_its_labels_in_every_split() -> None:
    items = _items()

    assert Counter(item["scenario"] for item in items) == dict.fromkeys(SCENARIOS, 30)
    assert Counter(item["label"] for item in items) == {
        "INTERESTED": 51,
        "UNCERTAIN": 116,
        "DISENGAGED": 73,
    }
    for scenario in SCENARIOS:
        splits = Counter(item["split"] for item in items if item["scenario"] == scenario)
        assert splits == {"test": 12, "train": 12, "val": 6}, scenario
    styles = Counter(
        (item["split"], item["style"]) for item in items if item["scenario"] == "varied_style"
    )
    # Every split holds every style.
    assert {split for split, _ in styles} == {"train", "val", "test"}
    assert all(
        styles[(split, style)] >= 1
        for split in ("train", "val", "test")
        for style in ("terse", "verbose", "code_mixed", "indirect")
    )


def test_the_guards_decide_exactly_the_calls_written_for_them() -> None:
    """The worker's opt-out rule fires on exactly the `opt_out` calls and its
    bare-reply rule on exactly the `thin_reply` calls, on the customer's turns as the
    worker prepares them."""
    for item in _items():
        scoped = prepare(item["text"]).scoped
        assert opt_out_detected(scoped) == (item["scenario"] == "opt_out"), item["key"]
        if item["scenario"] != "opt_out":
            assert bare_response_detected(scoped) == (item["scenario"] == "thin_reply"), item["key"]


def test_no_call_copies_the_frozen_benchmark_or_the_baselines_corpora() -> None:
    frozen = [
        tokens(json.loads(line)["text"])
        for line in FROZEN.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    clear = [tokens(text) for text, _ in CLEAR_CORPUS]
    probe = [tokens(text) for text in PROBE_CORPUS]
    for item in _items():
        words = tokens(item["text"])
        assert not any(
            near_duplicates(words, other) or contained(words, other) or contained(other, words)
            for other in frozen
        ), item["key"]
        assert not copies_a_line(words, clear) and not copies_a_line(words, probe), item["key"]


def test_no_near_duplicates_across_the_splits() -> None:
    items = _items()
    split_of = {item["key"]: item["split"] for item in items}

    found = overlaps({item["key"]: tokens(item["text"]) for item in items})

    assert [pair for pair in found.near if split_of[pair[0]] != split_of[pair[1]]] == []


def test_the_labelling_evidence_rebuilds_the_version(tmp_path: Path) -> None:
    """Both blind labellers' labels and the written labels agree on every kept call,
    and `build_v0.py` rebuilds the version byte for byte from the evidence."""
    out = tmp_path / "v0"
    subprocess.run(  # noqa: S603 - a script of this repository, fixed arguments
        [
            sys.executable,
            "-I",
            str(LABELLING / "build_v0.py"),
            str(LABELLING / "drafts.jsonl"),
            "--refs",
            str(LABELLING / "blind-refs.json"),
            "--labels-1",
            str(LABELLING / "labels-sonnet.jsonl"),
            "--labels-2",
            str(LABELLING / "labels-fable.jsonl"),
            "--out",
            str(out),
        ],
        check=True,
        capture_output=True,
    )

    for name in PINNED:
        assert (out / name).read_bytes() == (VERSION / name).read_bytes(), name

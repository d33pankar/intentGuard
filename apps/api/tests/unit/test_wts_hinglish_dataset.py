"""`wts-hinglish` version 0 (`experiments/datasets/wts-hinglish/`, slice 4.12): its bytes are
pinned, as the frozen benchmark's and `wts-calls`' are, and it is held to the rules it was
built by.

The version is provisional: model-written calls, kept where two blind model labellers gave
the written label (the folder's README), until a Hindi speaker annotates it. A changed byte
fails here before any number from it moves.

The hashes below were pinned when version 0 was built (2026-11-23): 104 calls written, 104
agreed by both labellers with the written label, 80 kept (10 per scenario).
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path
from types import ModuleType

from intentguard.domain.near_duplicates import (
    contained,
    copies_a_line,
    near_duplicates,
    overlaps,
    tokens,
)
from intentguard.domain.speakers import Speaker, split_turns
from intentguard.domain.text import normalize_text
from intentguard.scoring.baseline import CLEAR_CORPUS, PROBE_CORPUS
from intentguard.scoring.dataset_files import FROZEN_LABEL_RULE, read_folder

REPO = Path(__file__).resolve().parents[4]
FOLDER = REPO / "experiments" / "datasets" / "wts-hinglish"
VERSION = FOLDER / "v0"
LABELLING = FOLDER / "labelling"
FROZEN = REPO / "datasets" / "synthetic" / "wts_benchmark.jsonl"
OTHERS = (
    REPO / "experiments" / "datasets" / "wts-calls" / "v0" / "items.jsonl",
    REPO / "experiments" / "datasets" / "wts-multichannel" / "v0" / "items.jsonl",
)

PINNED = {
    "items.jsonl": "a104dac4e2da9cc2769a847fa0fa1a047c4a29c7fdc0bbe7b36664929d68b561",
    "manifest.json": "714265ad43b5df255b0b46e2f26942eaed9cd3c2bf1a96454eafb7c492c783ad",
}
CONTENT_SHA256 = "b4281994e669c4f115d99daa2f4bf75cbf6d0c16859ca2e640935876a8e529df"
MANIFEST_SHA256 = "479c4972383454f0f90bb8f9262cc0e12cff8c3b6c49940d52c7bae5319279ff"
SEED = 20261123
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
LABEL_COUNTS = {
    "clear_interest": {"INTERESTED": 10},
    "explicit_rejection": {"DISENGAGED": 10},
    "polite_deflection": {"UNCERTAIN": 10},
    "not_now": {"UNCERTAIN": 7, "INTERESTED": 3},
    "contradictory": {"UNCERTAIN": 8, "INTERESTED": 1, "DISENGAGED": 1},
    "varied_style": {"INTERESTED": 3, "UNCERTAIN": 4, "DISENGAGED": 3},
    "opt_out": {"DISENGAGED": 10},
    "thin_reply": {"UNCERTAIN": 10},
}
STYLES = ("hinglish_roman", "hinglish_devanagari")
DEVANAGARI = "ऀॿ"


def _checker() -> ModuleType:
    """The writers' checker, by path: it holds the word counting and the frozen English rule."""
    path = LABELLING / "check_drafts.py"
    spec = importlib.util.spec_from_file_location("check_drafts_wtsh", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _items() -> list[dict[str, str]]:
    lines = (VERSION / "items.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _turns(text: str, speaker: Speaker) -> str:
    return " ".join(t.text for t in split_turns(normalize_text(text)) if t.speaker == speaker)


def _has_devanagari(text: str) -> bool:
    return any(DEVANAGARI[0] <= char <= DEVANAGARI[1] for char in text)


def test_the_files_keep_their_bytes() -> None:
    hashes = {name: hashlib.sha256((VERSION / name).read_bytes()).hexdigest() for name in PINNED}

    assert hashes == PINNED, f"pin these: {hashes}"
    listed = sorted(path.name for path in VERSION.iterdir() if not path.name.startswith("."))
    assert listed == sorted(PINNED)


def test_the_reader_registers_a_provisional_version_zero() -> None:
    files = read_folder(VERSION)

    assert (files.layout, files.version, files.seed, files.task) == ("export", 0, SEED, "intent")
    assert files.provisional and files.label_rule == FROZEN_LABEL_RULE
    assert {split: files.split_size(split) for split in ("train", "val", "test")} == {
        "train": 32,
        "val": 16,
        "test": 32,
    }
    assert files.files == PINNED, f"pin these: {files.files}"
    assert (files.content_sha256, files.manifest_sha256) == (CONTENT_SHA256, MANIFEST_SHA256), (
        f"pin these: {files.content_sha256} {files.manifest_sha256}"
    )


def test_each_scenario_holds_ten_calls_with_its_labels_and_both_styles_in_every_split() -> None:
    items = _items()

    assert [item["key"] for item in items] == [f"wtsh-{n:03d}" for n in range(1, 81)]
    assert Counter(item["scenario"] for item in items) == dict.fromkeys(SCENARIOS, 10)
    for scenario, labels in LABEL_COUNTS.items():
        found = Counter(item["label"] for item in items if item["scenario"] == scenario)
        assert found == labels, scenario
        splits = Counter(item["split"] for item in items if item["scenario"] == scenario)
        assert splits == {"test": 4, "train": 4, "val": 2}, scenario
    assert Counter(item["split"] for item in items) == {"train": 32, "val": 16, "test": 32}
    assert {item["style"] for item in items} == set(STYLES)
    assert {item["channel"] for item in items} == {"call"}
    split_styles = Counter((item["split"], item["style"]) for item in items)
    assert all(
        split_styles[(split, style)] >= 1 for split in ("train", "val", "test") for style in STYLES
    )


def test_the_manifest_names_the_manner_of_every_varied_style_call() -> None:
    manifest = json.loads((VERSION / "manifest.json").read_text(encoding="utf-8"))
    manners = manifest["provenance"]["manner_of_varied_style_calls"]

    varied = {item["key"] for item in _items() if item["scenario"] == "varied_style"}
    assert set(manners) == varied
    assert set(manners.values()) <= {"terse", "verbose", "indirect"}
    assert len(set(manners.values())) == 3
    assert manifest["provisional"] is True


def test_the_customers_turns_are_in_the_script_their_style_names() -> None:
    for item in _items():
        customer = _turns(item["text"], Speaker.CUSTOMER)
        assert customer and not _has_devanagari(_turns(item["text"], Speaker.AGENT)), item["key"]
        assert _has_devanagari(customer) == (item["style"] == "hinglish_devanagari"), item["key"]


def test_the_bare_reply_rule_decides_exactly_the_thin_reply_calls() -> None:
    """Counted as Unicode letters and combining marks, the customer's words outside the bare
    list are fewer than three in exactly the `thin_reply` calls."""
    checker = _checker()
    for item in _items():
        thin = checker.substantive_count(item["text"]) < checker.MIN_SUBSTANTIVE
        assert thin == (item["scenario"] == "thin_reply"), item["key"]


def test_no_call_outside_opt_out_trips_the_english_opt_out_rule() -> None:
    """The version 1 English rule (frozen in the checker) on no call outside `opt_out`. An
    `opt_out` call is not required to trip any rule, and no guard of this repository is
    applied here: a Hindi do-not-contact request outside `opt_out` is the labellers' to
    catch, and the multilingual guards are measured on this set, never tuned on it."""
    checker = _checker()
    for item in _items():
        if item["scenario"] != "opt_out":
            assert not checker.v1_opt_out(item["text"]), item["key"]
        else:
            assert not checker.v1_opt_out(_turns(item["text"], Speaker.AGENT)), item["key"]


def test_no_call_copies_an_existing_dataset_or_the_baselines_corpora() -> None:
    existing = [
        tokens(json.loads(line)["text"])
        for line in FROZEN.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    for path in OTHERS:
        existing += [
            tokens(json.loads(line)["text"])
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    clear = [tokens(text) for text, _ in CLEAR_CORPUS]
    probe = [tokens(text) for text in PROBE_CORPUS]
    for item in _items():
        words = tokens(item["text"])
        assert not any(
            near_duplicates(words, other) or contained(words, other) or contained(other, words)
            for other in existing
        ), item["key"]
        assert not copies_a_line(words, clear) and not copies_a_line(words, probe), item["key"]


def test_no_near_duplicates_across_the_splits() -> None:
    items = _items()
    split_of = {item["key"]: item["split"] for item in items}

    found = overlaps({item["key"]: tokens(item["text"]) for item in items})

    assert [pair for pair in found.near if split_of[pair[0]] != split_of[pair[1]]] == []


def test_the_labelling_evidence_rebuilds_the_version(tmp_path: Path) -> None:
    """Both blind labellers' labels and the written labels agree on every kept call, and
    `build_v0.py` rebuilds the version byte for byte from the evidence."""
    drafts = sorted(LABELLING.glob("writer-*/drafts.jsonl"))
    labels = sorted(LABELLING.glob("labeller-*/labels.jsonl"))
    assert len(drafts) == 2 and len(labels) == 2
    out = tmp_path / "v0"
    subprocess.run(  # noqa: S603 - a script of this repository, fixed arguments
        [
            sys.executable,
            "-I",
            str(LABELLING / "build_v0.py"),
            *map(str, drafts),
            "--refs",
            str(LABELLING / "blind-refs.json"),
            "--labels-1",
            str(labels[0]),
            "--labels-2",
            str(labels[1]),
            "--out",
            str(out),
            "--section",
            str(tmp_path / "readme-counts.md"),
        ],
        check=True,
        capture_output=True,
    )

    for name in PINNED:
        assert (out / name).read_bytes() == (VERSION / name).read_bytes(), name
    assert (tmp_path / "readme-counts.md").read_bytes() == (
        LABELLING / "readme-counts.md"
    ).read_bytes()

"""`wts-multichannel` version 0 (`experiments/datasets/wts-multichannel/`, slice 4.9): its
bytes are pinned, as the frozen benchmark's are, and it is held to the rules it was built
by.

The version is provisional: model-written cases, kept where two blind model labellers gave
the written case label and all three text labels (the folder's README). A case is one
customer and campaign in one month: a call, an email and a form, in a time order. A changed
byte fails here before any number from it moves; a rule the cases were checked against in
the build session is checked again here, on the stored texts themselves, read through
`FileDataset.records` as the registry and the runs read them.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from pathlib import Path

import pytest

from intentguard.domain.email_reply import email_words
from intentguard.domain.near_duplicates import (
    contained,
    copies_a_line,
    near_duplicates,
    overlaps,
    tokens,
)
from intentguard.domain.research import SplitRefusedError
from intentguard.domain.signals import bare_response_detected, opt_out_detected
from intentguard.scoring.baseline import CLEAR_CORPUS, PROBE_CORPUS
from intentguard.scoring.benchmark import Record
from intentguard.scoring.dataset_files import FROZEN_LABEL_RULE, FileDataset, read_folder
from intentguard.scoring.pipeline import prepare

REPO = Path(__file__).resolve().parents[4]
FOLDER = REPO / "experiments" / "datasets" / "wts-multichannel"
VERSION = FOLDER / "v0"
LABELLING = FOLDER / "labelling"
FROZEN = REPO / "datasets" / "synthetic" / "wts_benchmark.jsonl"
WTS_CALLS = REPO / "experiments" / "datasets" / "wts-calls" / "v0" / "items.jsonl"
PINNED = {
    "items.jsonl": "c5c77410d45ff99f3c3296742ef598afe2074d0ebe08be097658431bca53faf8",
    "manifest.json": "487198ed925cc8f9b2faf2dfcd372676eea338a713d129ba197bfa18e5aede20",
}
# The registry's checksums of the folder, as the multichannel reader derives them.
CONTENT_SHA256 = "d475c799bff54be4481861b80725bcfc1a6fc4b0d5e2bb7005952143b20babc2"
MANIFEST_SHA256 = "a705f0f8bb1cc17db01a8fd436bd3cd2abd321c35e37fe7cf5870c7aef4eda75"
CASE_LABEL_RULE = "wts-case-rule-1"
INTERESTED, UNCERTAIN, DISENGAGED = "INTERESTED", "UNCERTAIN", "DISENGAGED"
CHANNELS = ("call", "email", "form")
# Each scenario's case label and its cases in the version.
SCENARIOS = {
    "all_warm": (INTERESTED, 10),
    "one_commits": (INTERESTED, 10),
    "all_closed": (DISENGAGED, 6),
    "polite_then_refusal": (DISENGAGED, 7),
    "opt_out_one_channel": (DISENGAGED, 7),
    "all_vague": (UNCERTAIN, 7),
    "commit_and_refuse": (UNCERTAIN, 7),
    "thin_mixed": (UNCERTAIN, 6),
}
SPLIT_CASE_LABEL = {
    "train": {DISENGAGED: 7, INTERESTED: 7, UNCERTAIN: 6},
    "val": {DISENGAGED: 5, INTERESTED: 5, UNCERTAIN: 6},
    "test": {DISENGAGED: 8, INTERESTED: 8, UNCERTAIN: 8},
}
# Where the bare-reply rule may fire, and how often in a thin_mixed case.
THIN_SCENARIOS = frozenset({"one_commits", "thin_mixed"})
THIN_MIXED_BARE = (1, 2)


def _files() -> FileDataset:
    return read_folder(VERSION)


def _records() -> dict[str, list[Record]]:
    """Every split's texts as a run reads them; the test split as a final run does."""
    files = _files()
    return {
        "train": files.records("train", purpose="selection"),
        "val": files.records("val", purpose="selection"),
        "test": files.records("test", purpose="final"),
    }


def _cases() -> dict[str, tuple[str, list[Record]]]:
    """Each case's split and its texts in time order, from the records."""
    split_of: dict[str, set[str]] = defaultdict(set)
    texts: dict[str, list[Record]] = defaultdict(list)
    for split, records in _records().items():
        for record in records:
            split_of[record.case].add(split)
            texts[record.case].append(record)
    assert all(len(splits) == 1 for splits in split_of.values()), "a case straddles splits"
    return {
        case: (next(iter(split_of[case])), sorted(texts[case], key=lambda r: r.order))
        for case in texts
    }


def _case_rule(labels: Sequence[str], opt_outs: Sequence[bool]) -> str:
    """`wts-case-rule-1`, as the README states it."""
    if any(opt_outs):
        return DISENGAGED
    if INTERESTED in labels and DISENGAGED in labels:
        return UNCERTAIN
    if INTERESTED in labels:
        return INTERESTED
    if DISENGAGED in labels:
        return DISENGAGED
    return UNCERTAIN


def _opt_out(record: Record) -> bool:
    return opt_out_detected(prepare(record.text).scoped)


def test_the_files_keep_their_bytes() -> None:
    hashes = {name: hashlib.sha256((VERSION / name).read_bytes()).hexdigest() for name in PINNED}

    assert hashes == PINNED
    listed = sorted(path.name for path in VERSION.iterdir() if not path.name.startswith("."))
    assert listed == sorted(PINNED)


def test_the_reader_registers_a_provisional_multichannel_version_zero() -> None:
    files = _files()

    assert files.files == PINNED
    assert (files.layout, files.version, files.seed, files.task) == (
        "export",
        0,
        20261123,
        "multichannel",
    )
    assert files.provisional and files.label_rule == FROZEN_LABEL_RULE
    assert files.case_label_rule == CASE_LABEL_RULE
    assert (files.content_sha256, files.manifest_sha256) == (CONTENT_SHA256, MANIFEST_SHA256)
    assert {split: files.split_size(split) for split in ("train", "val", "test")} == {
        "train": 60,
        "val": 48,
        "test": 72,
    }
    with pytest.raises(SplitRefusedError):
        files.records("test", purpose="selection")


def test_every_case_holds_one_text_per_channel_in_one_split() -> None:
    cases = _cases()

    assert len(cases) == 60
    for case, (_, texts) in cases.items():
        assert sorted(record.channel for record in texts) == list(CHANNELS), case
        assert [record.order for record in texts] == [1, 2, 3], case
        assert len({record.case_label for record in texts}) == 1, case
        assert len({record.scenario for record in texts}) == 1, case
        assert all(record.id == f"{case}-{record.channel}" for record in texts), case
    splits = Counter(split for split, _ in cases.values())
    assert splits == {"train": 20, "val": 16, "test": 24}


def test_each_scenario_holds_its_cases_spread_over_the_splits() -> None:
    cases = _cases()

    by_scenario = Counter(texts[0].scenario for _, texts in cases.values())
    assert by_scenario == {scenario: n for scenario, (_, n) in SCENARIOS.items()}
    for _, texts in cases.values():
        assert texts[0].case_label == SCENARIOS[texts[0].scenario][0], texts[0].case
    split_case_label: dict[str, Counter[str]] = defaultdict(Counter)
    for split, texts in cases.values():
        split_case_label[split][texts[0].case_label] += 1
    assert split_case_label == SPLIT_CASE_LABEL
    # Every scenario reaches every split.
    reached = {(texts[0].scenario, split) for split, texts in cases.values()}
    assert reached == {(scenario, split) for scenario in SCENARIOS for split in SPLIT_CASE_LABEL}


def test_every_case_label_is_the_case_rule_over_its_texts() -> None:
    """The case label follows from the three text labels and the worker's opt-out rule
    under `wts-case-rule-1`, and each scenario's texts are what it says they are."""
    for case, (_, texts) in _cases().items():
        labels = [record.expected for record in texts]
        opt_outs = [_opt_out(record) for record in texts]

        assert _case_rule(labels, opt_outs) == texts[0].case_label, case
        counts = Counter(labels)
        scenario = texts[0].scenario
        expected = {
            "all_warm": counts[INTERESTED] >= 2 and counts[DISENGAGED] == 0,
            "one_commits": counts[INTERESTED] == 1 and counts[UNCERTAIN] == 2,
            "all_closed": counts[DISENGAGED] >= 2 and counts[INTERESTED] == 0,
            "polite_then_refusal": counts[UNCERTAIN] >= 1
            and counts[DISENGAGED] >= 1
            and counts[INTERESTED] == 0,
            "opt_out_one_channel": True,
            "all_vague": counts[UNCERTAIN] == 3,
            "commit_and_refuse": counts[INTERESTED] >= 1 and counts[DISENGAGED] >= 1,
            "thin_mixed": counts[UNCERTAIN] == 3,
        }
        assert expected[scenario], case


def test_the_guards_decide_exactly_the_texts_the_scenarios_say() -> None:
    """On each stored text as the worker prepares it: the opt-out rule fires in exactly one
    text of each `opt_out_one_channel` case, labelled DISENGAGED, and nowhere else; the
    bare-reply rule fires only on UNCERTAIN texts of `one_commits` and `thin_mixed`, and on
    one or two texts of every `thin_mixed` case."""
    for case, (_, texts) in _cases().items():
        scenario = texts[0].scenario
        scoped = [prepare(record.text).scoped for record in texts]
        opt_outs = [opt_out_detected(text) for text in scoped]
        bare = [
            not opt_out and bare_response_detected(text)
            for text, opt_out in zip(scoped, opt_outs, strict=True)
        ]

        if scenario == "opt_out_one_channel":
            assert opt_outs.count(True) == 1, case
            assert texts[opt_outs.index(True)].expected == DISENGAGED, case
        else:
            assert not any(opt_outs), case
        for record, is_bare in zip(texts, bare, strict=True):
            if is_bare:
                assert scenario in THIN_SCENARIOS and record.expected == UNCERTAIN, record.id
        if scenario == "thin_mixed":
            low, high = THIN_MIXED_BARE
            assert low <= bare.count(True) <= high, case


def test_the_texts_are_stored_as_ingest_stores_them() -> None:
    """A call is turns, the agent first; an email is its sender's words alone, a fixed
    point of `email_words`; a form is its rendered turns, a question before each answer."""
    for records in _records().values():
        for record in records:
            lines = record.text.split("\n")
            if record.channel == "email":
                assert email_words(record.text) == record.text, record.id
                assert prepare(record.text).scope == "whole", record.id
                continue
            assert all(line.startswith(("Agent: ", "Customer: ")) for line in lines), record.id
            assert lines[0].startswith("Agent: "), record.id
            assert prepare(record.text).scope == "customer", record.id


def test_no_text_copies_the_frozen_benchmark_wts_calls_or_the_baselines_corpora() -> None:
    others = [
        tokens(json.loads(line)["text"])
        for path in (FROZEN, WTS_CALLS)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    clear = [tokens(text) for text, _ in CLEAR_CORPUS]
    probe = [tokens(text) for text in PROBE_CORPUS]
    for records in _records().values():
        for record in records:
            words = tokens(record.text)
            assert not any(
                near_duplicates(words, other) or contained(words, other) or contained(other, words)
                for other in others
            ), record.id
            assert not copies_a_line(words, clear) and not copies_a_line(words, probe), record.id


def test_no_near_duplicates_among_the_texts() -> None:
    texts = {
        record.id: tokens(record.text) for records in _records().values() for record in records
    }

    assert overlaps(texts).near == ()


def test_the_labelling_evidence_rebuilds_the_version(tmp_path: Path) -> None:
    """Both blind labellers gave every kept case its written labels, and `build_v0.py`
    rebuilds the version byte for byte from the evidence (`-B`: the script loads its
    checker beside it, and leaves no bytecode there)."""
    out = tmp_path / "v0"
    subprocess.run(  # noqa: S603 - a script of this repository, fixed arguments
        [
            sys.executable,
            "-I",
            "-B",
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

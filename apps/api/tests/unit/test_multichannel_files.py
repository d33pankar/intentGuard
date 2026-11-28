"""The multichannel layout of the file reader (slice 4.9): cases whose texts share a
split and a label, read from the manifest shape `wts-multichannel`'s build script
writes (`split_rule`), exported and read back to the same items and checksums, with the
intent task's hashes unchanged."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from intentguard.domain.research import SplitRefusedError
from intentguard.scoring.dataset_files import (
    DatasetFileError,
    FileItem,
    canonical_manifest,
    content_sha256,
    content_sha256_of,
    export_bytes,
    read_folder,
)

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "multichannel" / "v0"
FROZEN = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"


def _lines() -> list[dict[str, object]]:
    return [json.loads(line) for line in (FIXTURE / "items.jsonl").read_text().splitlines()]


def _manifest() -> dict[str, object]:
    manifest: dict[str, object] = json.loads((FIXTURE / "manifest.json").read_text())
    return manifest


def _folder(tmp_path: Path, items: list[dict[str, object]], manifest: dict[str, object]) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "items.jsonl").write_text("".join(json.dumps(i) + "\n" for i in items))
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    return tmp_path


def test_the_fixture_reads_as_cases_in_the_build_scripts_shape() -> None:
    files = read_folder(FIXTURE)

    assert (files.task, files.case_label_rule, files.label_rule) == (
        "multichannel",
        "wts-case-rule-1",
        "wts-label-rule-1",
    )
    assert files.rule.startswith("by case")  # the manifest's `split_rule`
    counts = files.manifest["counts"]
    assert isinstance(counts, dict)
    assert (counts["cases"], counts["split_cases"]) == (18, {"test": 5, "train": 8, "val": 5})
    assert counts["case_label"] == {"DISENGAGED": 8, "INTERESTED": 7, "UNCERTAIN": 3}
    item = next(i for i in files.items if i.key == "m-t02-email")
    assert (item.case_key, item.case_label, item.channel, item.order) == (
        "m-t02",
        "INTERESTED",
        "email",
        1,
    )
    (record,) = [r for r in files.records("train", purpose="selection") if r.id == item.key]
    assert (record.case, record.case_label, record.channel, record.order) == (
        "m-t02",
        "INTERESTED",
        "email",
        1,
    )
    with pytest.raises(SplitRefusedError):
        files.records("test", purpose="selection")


def test_an_export_reads_back_to_the_same_items_and_checksums(tmp_path: Path) -> None:
    files = read_folder(FIXTURE)
    texts = {r.id: r.text for s in ("train", "val") for r in files.records(s, purpose="selection")}
    texts |= {r.id: r.text for r in files.records("test", purpose="final")}

    items, manifest = export_bytes(
        [(item, texts[item.key]) for item in files.items],
        version=0,
        rule=files.rule,
        seed=files.seed,
        label_rule=files.label_rule,
        provisional=True,
        provenance=files.provenance,
        leakage_report={},
        task="multichannel",
        case_label_rule=files.case_label_rule,
    )
    folder = tmp_path / "v0"
    folder.mkdir()
    (folder / "items.jsonl").write_bytes(items)
    (folder / "manifest.json").write_bytes(manifest)
    again = read_folder(folder)

    assert sorted(again.items, key=lambda i: i.key) == sorted(files.items, key=lambda i: i.key)
    assert (again.content_sha256, again.manifest_sha256, again.manifest) == (
        files.content_sha256,
        files.manifest_sha256,
        files.manifest,
    )
    first = json.loads(items.decode().splitlines()[0])
    assert list(first) == [
        "key",
        "case",
        "split",
        "label",
        "case_label",
        "channel",
        "order",
        "scenario",
        "text",
    ]
    written = json.loads(manifest)
    assert (written["task"], written["case_label_rule"]) == ("multichannel", "wts-case-rule-1")
    assert written["content_sha256"] == files.content_sha256


def test_the_content_hash_covers_the_cases_and_their_labels(tmp_path: Path) -> None:
    lines = _lines()
    relabelled = [
        {**line, "case_label": "UNCERTAIN"} if line["case"] == "m-t01" else line for line in lines
    ]
    moved = [{**line, "channel": "chat"} if line["key"] == "m-t01-form" else line for line in lines]

    base = read_folder(FIXTURE)
    other = read_folder(_folder(tmp_path / "a", relabelled, _manifest()))
    rechanneled = read_folder(_folder(tmp_path / "b", moved, _manifest()))

    assert len({base.content_sha256, other.content_sha256, rechanneled.content_sha256}) == 3
    assert base.content_sha256 == content_sha256_of(base.items, task="multichannel")
    assert base.manifest == canonical_manifest(
        rule=base.rule, seed=base.seed, items=base.items, task="multichannel"
    )


def test_the_intent_tasks_hashes_are_what_they_were() -> None:
    files = read_folder(FROZEN)

    assert files.task == "intent" and "task" not in files.manifest
    assert files.content_sha256 == content_sha256(
        (i.key, i.text_sha256, i.label, i.split) for i in files.items
    )
    assert files.content_sha256 == content_sha256_of(files.items)


def test_a_text_label_may_be_blank_but_a_case_label_may_not(tmp_path: Path) -> None:
    lines = _lines()
    blank = [{**line, "label": ""} if line["case"] == "m-t01" else line for line in lines]

    files = read_folder(_folder(tmp_path / "a", blank, _manifest()))

    assert next(i for i in files.items if i.key == "m-t01-call").label == ""
    # A text-level read needs every text's own label; a fusion run reads the cases.
    with pytest.raises(DatasetFileError, match="no label of its own"):
        files.records("train", purpose="selection")
    assert len(files.records("train", purpose="selection", cases=True)) == 24
    assert files.records("val", purpose="selection")  # its labels are all there
    no_case_label = [{**lines[0], "case_label": ""}, *lines[1:]]
    with pytest.raises(DatasetFileError, match="case_label is empty"):
        read_folder(_folder(tmp_path / "b", no_case_label, _manifest()))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            lambda line: {**line, "split": "val"} if line["key"] == "m-t01-call" else line,
            "case m-t01 straddles",
        ),
        (
            lambda line: (
                {**line, "case_label": "DISENGAGED"} if line["key"] == "m-t01-call" else line
            ),
            "case m-t01: its texts name two case labels",
        ),
        (
            lambda line: {**line, "order": 1} if line["case"] == "m-t01" else line,
            "case m-t01: two texts have order 1",
        ),
        (
            lambda line: {**line, "channel": "sms"} if line["key"] == "m-t01-call" else line,
            "channel is not one of",
        ),
        (lambda line: {**line, "order": True}, "order is not a whole number"),
        (lambda line: {k: v for k, v in line.items() if k != "case"}, r"missing field\(s\) case"),
        (lambda line: {**line, "style": "terse"}, r"unknown field\(s\) style"),
    ],
)
def test_cases_that_do_not_hold_together_are_refused(
    tmp_path: Path, change: object, message: str
) -> None:
    changed = [change(line) for line in _lines()]  # type: ignore[operator]

    with pytest.raises(DatasetFileError, match=message):
        read_folder(_folder(tmp_path, changed, _manifest()))


def test_a_split_rule_is_a_multichannel_manifests_alone(tmp_path: Path) -> None:
    both = {**_manifest(), "rule": "by case"}
    with pytest.raises(DatasetFileError, match="not both"):
        read_folder(_folder(tmp_path / "a", _lines(), both))
    items: list[dict[str, object]] = [
        {"key": "c-1", "split": "train", "label": "INTERESTED", "text": "Customer: yes"},
    ]
    with pytest.raises(DatasetFileError, match="unknown field"):
        read_folder(_folder(tmp_path / "c", items, {"version": 0, "split_rule": "by hand"}))


def test_an_export_refuses_cases_that_do_not_hold_together() -> None:
    item = FileItem(
        key="k",
        split="val",
        label="",
        text_sha256="0" * 64,
        channel="call",
        case_key="c",
        case_label="",
        order=1,
    )
    with pytest.raises(DatasetFileError):
        export_bytes(
            [(item, "")],
            version=0,
            rule="",
            seed=None,
            label_rule="",
            provisional=True,
            provenance={},
            leakage_report={},
            task="multichannel",
        )

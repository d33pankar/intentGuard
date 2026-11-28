"""The file dataset reader (ADR-0028): both layouts, the checks between items and
manifest, the content hash, the reader's guard on the test split, and errors that
name a key or a field but never quote a text."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from intentguard.domain.research import SplitRefusedError, text_sha256
from intentguard.scoring.dataset_files import DatasetFileError, read_folder

FROZEN = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"
SECRET = "Customer: my canary sentence must never appear in an error"
ITEMS: list[dict[str, object]] = [
    {
        "key": "c-1",
        "split": "train",
        "label": "INTERESTED",
        "text": "Customer: Yes, sign me up today.",
        "scenario": "clear_interest",
        "style": "terse",
        "channel": "call",
    },
    {
        "key": "c-2",
        "split": "val",
        "label": "DISENGAGED",
        "text": "Customer: No. Stop calling me.",
        "channel": "email",
    },
    {
        "key": "c-3",
        "split": "test",
        "label": "UNCERTAIN",
        "text": "Customer: Shayad next month, abhi busy hoon.",
        "style": "hinglish_roman",
    },
]
MANIFEST: dict[str, object] = {
    "version": 0,
    "rule": "written by hand",
    "seed": 7,
    "label_rule": "wts-label-rule-1",
}


def _export(folder: Path, items: list[dict[str, object]], manifest: dict[str, object]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "items.jsonl").write_text("".join(json.dumps(item) + "\n" for item in items))
    (folder / "manifest.json").write_text(json.dumps(manifest))
    return folder


def _frozen_copy(tmp_path: Path) -> Path:
    folder = tmp_path / "synthetic"
    shutil.copytree(FROZEN, folder)
    return folder


def _edit_manifest(folder: Path, **changes: object) -> None:
    manifest = json.loads((folder / "manifest.json").read_text())
    (folder / "manifest.json").write_text(json.dumps({**manifest, **changes}))


def test_the_frozen_layout_takes_its_splits_from_the_manifest() -> None:
    files = read_folder(FROZEN)
    manifest = json.loads((FROZEN / "manifest.json").read_text())

    for split in ("train", "val", "test"):
        keys = [item.key for item in files.items if item.split == split]
        assert sorted(keys) == sorted(manifest["splits"][split])
    item = files.items[0]
    assert (item.key, item.style, item.channel, item.case_key, item.group_key) == (
        "wts-001",
        "",
        "",
        "",
        "",
    )
    assert files.task == "intent"
    # An item holds its text's hash; the text itself comes only through `records`.
    val = {record.id: record.text for record in files.records("val", purpose="selection")}
    for each in files.items:
        if each.split == "val":
            assert each.text_sha256 == text_sha256(val[each.key])
    assert not hasattr(item, "text")


def test_the_test_split_goes_only_to_a_final_or_a_reproduction_run() -> None:
    files = read_folder(FROZEN)

    with pytest.raises(SplitRefusedError, match="not by a selection run"):
        files.records("test", purpose="selection")
    assert len(files.records("test", purpose="final")) == 23
    assert len(files.records("test", purpose="reproduction")) == 23
    val = files.records("val", purpose="selection")
    assert [r.id for r in val] == [i.key for i in files.items if i.split == "val"]
    with pytest.raises(ValueError, match="Unknown split"):
        files.records("all", purpose="final")


def test_the_export_layout_reads_styles_channels_and_counts(tmp_path: Path) -> None:
    files = read_folder(_export(tmp_path / "v0", ITEMS, MANIFEST))

    assert (files.layout, files.version, files.seed, files.rule) == (
        "export",
        0,
        7,
        "written by hand",
    )
    assert sorted(files.files) == ["items.jsonl", "manifest.json"]
    counts = files.manifest["counts"]
    assert isinstance(counts, dict)
    assert counts["style"] == {"hinglish_roman": 1, "terse": 1}
    assert counts["channel"] == {"call": 1, "email": 1}
    assert counts["split_label"] == {
        "test": {"UNCERTAIN": 1},
        "train": {"INTERESTED": 1},
        "val": {"DISENGAGED": 1},
    }
    assert [r.style for r in files.records("test", purpose="final")] == ["hinglish_roman"]
    assert files.task == "intent" and files.label_rule == "wts-label-rule-1"


def test_a_multichannel_dataset_is_one_its_manifest_declares(tmp_path: Path) -> None:
    """Items that name a case in the intent layout stay one text, one label: a
    multichannel version declares its task and carries its cases' labels (slice 4.9,
    `tests/unit/test_multichannel_files.py`)."""
    cased = [{**item, "case_key": "case-1", "group_key": "case-1"} for item in ITEMS]

    assert read_folder(_export(tmp_path / "v0", cased, MANIFEST)).task == "intent"
    with pytest.raises(DatasetFileError, match="task is not one of"):
        read_folder(_export(tmp_path / "v1", ITEMS, {**MANIFEST, "task": "cases"}))


def test_declared_counts_and_checksum_must_be_what_the_items_give(tmp_path: Path) -> None:
    honest = read_folder(_export(tmp_path / "a", ITEMS, MANIFEST))
    declared = {
        **MANIFEST,
        "counts": honest.manifest["counts"],
        "content_sha256": honest.content_sha256,
    }
    assert read_folder(_export(tmp_path / "b", ITEMS, declared)).content_sha256 == (
        honest.content_sha256
    )

    with pytest.raises(DatasetFileError, match="counts differ"):
        read_folder(_export(tmp_path / "c", ITEMS, {**declared, "counts": {"items": 4}}))
    with pytest.raises(DatasetFileError, match="content_sha256 differs"):
        read_folder(_export(tmp_path / "d", ITEMS, {**declared, "content_sha256": "0" * 64}))


def test_the_content_hash_follows_the_items_not_their_order(tmp_path: Path) -> None:
    first = read_folder(_export(tmp_path / "a", ITEMS, MANIFEST))
    reordered = read_folder(_export(tmp_path / "b", list(reversed(ITEMS)), MANIFEST))
    relabelled = read_folder(
        _export(tmp_path / "c", [{**ITEMS[0], "label": "UNCERTAIN"}, *ITEMS[1:]], MANIFEST)
    )

    assert reordered.content_sha256 == first.content_sha256
    assert reordered.files["items.jsonl"] != first.files["items.jsonl"]
    assert relabelled.content_sha256 != first.content_sha256


@pytest.mark.parametrize(
    ("item", "message"),
    [
        ({"label": "MAYBE"}, "item c-9: label is not one of"),
        ({"split": "holdout"}, "item c-9: split is not one of"),
        ({"mood": "sunny"}, "unknown field(s) mood"),
        ({"style": "x" * 40}, "item c-9: style is longer than 32"),
        ({"scenario": 3}, "item c-9: scenario is not a string"),
    ],
)
def test_a_bad_item_is_named_by_its_key_never_by_its_text(
    tmp_path: Path, item: dict[str, object], message: str
) -> None:
    bad = {"key": "c-9", "split": "val", "label": "UNCERTAIN", "text": SECRET, **item}

    with pytest.raises(DatasetFileError) as refused:
        read_folder(_export(tmp_path / "v0", [*ITEMS, bad], MANIFEST))

    assert message in str(refused.value)
    assert "canary" not in str(refused.value)


def test_unreadable_lines_and_repeated_keys_are_refused(tmp_path: Path) -> None:
    folder = _export(tmp_path / "v0", ITEMS, MANIFEST)
    (folder / "items.jsonl").write_text(json.dumps(ITEMS[0]) + "\n{" + SECRET + "\n")
    with pytest.raises(DatasetFileError, match=r"items\.jsonl line 2 is not JSON") as refused:
        read_folder(folder)
    assert "canary" not in str(refused.value)

    with pytest.raises(DatasetFileError, match="repeated key"):
        read_folder(_export(tmp_path / "v1", [*ITEMS, ITEMS[0]], MANIFEST))
    with pytest.raises(DatasetFileError, match="version is not a whole number"):
        read_folder(_export(tmp_path / "v2", ITEMS, {**MANIFEST, "version": "one"}))
    with pytest.raises(DatasetFileError, match="unknown field"):
        read_folder(_export(tmp_path / "v3", ITEMS, {**MANIFEST, "splits": {}}))


def test_a_frozen_manifest_must_partition_the_items(tmp_path: Path) -> None:
    folder = _frozen_copy(tmp_path)
    manifest = json.loads((folder / "manifest.json").read_text())
    splits = manifest["splits"]

    _edit_manifest(folder, splits={**splits, "train": [*splits["train"], "wts-999"]})
    with pytest.raises(DatasetFileError, match="does not hold: wts-999"):
        read_folder(folder)
    _edit_manifest(folder, splits={**splits, "val": [*splits["val"], splits["test"][0]]})
    with pytest.raises(DatasetFileError, match="in two splits"):
        read_folder(folder)
    _edit_manifest(folder, splits={**splits, "train": splits["train"][1:]})
    with pytest.raises(DatasetFileError, match=f"item {splits['train'][0]} is in no split"):
        read_folder(folder)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"seed": "seven"}, "seed is not a whole number"),
        ({"seed": True}, "seed is not a whole number"),
        ({"version": -1}, "version is not a whole number"),
        ({"provisional": "yes"}, "provisional is not true or false"),
        ({"provenance": ["a"]}, "provenance is not an object"),
        ({"label_rule": 3}, "label_rule is not a string"),
    ],
)
def test_an_export_manifest_with_a_bad_field_is_refused(
    tmp_path: Path, change: dict[str, object], message: str
) -> None:
    with pytest.raises(DatasetFileError, match=message):
        read_folder(_export(tmp_path / "v0", ITEMS, {**MANIFEST, **change}))


def test_files_that_are_not_text_or_objects_are_refused(tmp_path: Path) -> None:
    folder = _export(tmp_path / "v0", ITEMS, MANIFEST)
    items, manifest = folder / "items.jsonl", folder / "manifest.json"

    for text, message in (("[1, 2]", "is not a JSON object"), ("{", "is not JSON")):
        manifest.write_text(text)
        with pytest.raises(DatasetFileError, match=re.escape(f"manifest.json {message}")):
            read_folder(folder)
    manifest.write_text(json.dumps(MANIFEST))
    for data, message in (
        (b"\xff\xfe", "is not UTF-8"),
        (b"[1]\n", "line 1 is not a JSON object"),
        (b"\n\n", "holds no item"),
    ):
        items.write_bytes(data)
        with pytest.raises(DatasetFileError, match=re.escape(f"items.jsonl {message}")):
            read_folder(folder)


def test_a_frozen_manifest_must_list_its_splits(tmp_path: Path) -> None:
    folder = _frozen_copy(tmp_path)

    _edit_manifest(folder, splits=["wts-001"])
    with pytest.raises(DatasetFileError, match="splits must map"):
        read_folder(folder)
    _edit_manifest(folder, splits={"train": "wts-001"})
    with pytest.raises(DatasetFileError, match=r"splits\.train is not a list of ids"):
        read_folder(folder)
    _edit_manifest(folder, owner="someone")
    with pytest.raises(DatasetFileError, match="unknown field"):
        read_folder(folder)


def test_a_folder_without_a_dataset_is_refused(tmp_path: Path) -> None:
    with pytest.raises(DatasetFileError, match=r"no wts_benchmark\.jsonl or items\.jsonl"):
        read_folder(tmp_path)
    (tmp_path / "items.jsonl").write_text(json.dumps(ITEMS[0]) + "\n")
    with pytest.raises(DatasetFileError, match=r"manifest\.json is missing"):
        read_folder(tmp_path)


def test_a_text_never_reaches_a_repr() -> None:
    files = read_folder(FROZEN)
    records = files.records("val", purpose="selection") + files.records("test", purpose="final")

    assert records[0].text not in repr(records[0])
    assert not any(record.text in repr(files) for record in records)

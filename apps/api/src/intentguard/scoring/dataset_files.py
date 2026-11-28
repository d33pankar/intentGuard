"""File datasets (ADR-0028): a folder in the repository holding labelled items and a
manifest. The registry stores what this module reads; research scripts use it too, and
`manage.py dataset_export` writes the export layout through `export_bytes` (ADR-0029).

Two layouts are read:
- the frozen benchmark's: `wts_benchmark.jsonl` (`id`, `scenario`, `expected`,
  `text`) with `manifest.json` (`version`, `seed`, `rule`, `label_rule` and the ids
  of each split). The folder `datasets/` is never written;
- the export layout of slice 4.1: `items.jsonl` (`key`, `split`, `label`, `text`,
  and optionally `scenario`, `style`, `channel`, `case_key`, `group_key`) with
  `manifest.json` (`version`, the split `rule` and `seed`, `label_rule`,
  `provisional`, `provenance`, `leakage_report`, and optionally `counts` and
  `content_sha256`, which must then equal what the items give).

A manifest that declares `task` `multichannel` (slice 4.9) holds cases: one line per
text with exactly `key`, `case`, `split`, `label`, `case_label`, `channel`, `order`,
`scenario` (optional) and `text`, and the manifest may add `case_label_rule` and name its
split rule `split_rule` (read as its `rule`; `wts-multichannel`'s build script does). A case is
one customer and campaign in one window; its texts share its split (a case never
straddles two splits) and its label, and their `order` (1 and up, each once) is their
time order. A text's own `label` may be blank: a version cut from annotations has none
where no communication-scoped example exists. The texts are as ingest stores them, so
`pipeline.prepare` scopes them as it does a live communication. A multichannel version's
counts add its cases, and its content hash covers each text's case, case label, channel
and order (`content_sha256_of`); the intent task's hashes are what they always were.

The reader hashes the bytes of every file it reads, checks that items and manifest
agree, and derives the canonical manifest and the content hash. Texts are read
through `FileDataset.records` alone, which keeps the test split for final and
reproduction runs: an item (`FileDataset.items`) carries its text's hash, never the
text, and `tests/unit/test_text_readers.py` holds every other module to that. An
error names a file, an item's key or a field, never a text (ADR-0015).
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from intentguard.domain.fusion import CHANNELS
from intentguard.domain.labels import Label
from intentguard.domain.research import (
    SPLITS,
    canonical_json,
    check_read,
    sha256_hex,
    text_sha256,
)
from intentguard.scoring.benchmark import Record
from intentguard.scoring.case_files import (
    CASE_FIELDS,
    CASE_REQUIRED,
    ORDER_MAX,
    SPLIT_RULE,
    case_content_sha256,
    case_counts,
    case_line,
    check_cases,
)
from intentguard.scoring.dataset_errors import DatasetFileError

FROZEN_ITEMS = "wts_benchmark.jsonl"
EXPORT_ITEMS = "items.jsonl"
MANIFEST = "manifest.json"
FROZEN_LAYOUT = "frozen"
EXPORT_LAYOUT = "export"
# The frozen benchmark's name in the registry, and its annotation contract: the label
# rule in datasets/README.md.
FROZEN_NAME = "wts-synthetic"
FROZEN_LABEL_RULE = "wts-label-rule-1"
FROZEN_PROVENANCE: dict[str, object] = {
    "source": "datasets/README.md",
    "texts": "hand-written call transcripts",
    "labels": "gold labels written with the texts, by the label rule",
}
KEY_MAX_LENGTH = 100
TAG_MAX_LENGTH = 32  # a scenario or a style
CHANNEL_MAX_LENGTH = 16
RULE_MAX_LENGTH = 64  # a label rule's name
LABELS = frozenset(label.value for label in Label)
INTENT = "intent"
MULTICHANNEL = "multichannel"
TASKS = (INTENT, MULTICHANNEL)
FROZEN_FIELDS = frozenset({"id", "scenario", "expected", "text"})
FROZEN_MANIFEST_FIELDS = frozenset({"version", "seed", "rule", "label_rule", "splits"})
EXPORT_REQUIRED = frozenset({"key", "split", "label", "text"})
EXPORT_FIELDS = EXPORT_REQUIRED | {"scenario", "style", "channel", "case_key", "group_key"}
EXPORT_MANIFEST_FIELDS = frozenset(
    {
        "version",
        "rule",
        "seed",
        "label_rule",
        "provisional",
        "provenance",
        "leakage_report",
        "counts",
        "content_sha256",
        "task",
        "case_label_rule",
    }
)


class Counted(Protocol):
    """What the manifest counts: a file item, or a registered item."""

    @property
    def split(self) -> str: ...
    @property
    def label(self) -> str: ...
    @property
    def scenario(self) -> str: ...
    @property
    def style(self) -> str: ...
    @property
    def channel(self) -> str: ...


class Hashed(Protocol):
    """What the content hash reads of an item: a file item, or a registered item."""

    @property
    def key(self) -> str: ...
    @property
    def text_sha256(self) -> str: ...
    @property
    def label(self) -> str: ...
    @property
    def split(self) -> str: ...
    @property
    def channel(self) -> str: ...
    @property
    def case_key(self) -> str: ...


@dataclass(frozen=True, slots=True)
class FileItem:
    """An item as the registry stores it: its key, split, label and text hash. A
    multichannel text adds its case (`case_key`, the file's `case`), the case's label and
    its place in the case's time order (`order`, 1 and up); its own `label` may be
    blank."""

    key: str
    split: str
    label: str
    text_sha256: str
    scenario: str = ""
    style: str = ""
    channel: str = ""
    case_key: str = ""
    group_key: str = ""
    case_label: str = ""
    order: int = 0


@dataclass(frozen=True, slots=True)
class FileDataset:
    """A dataset folder as read: its items in file order, each file's SHA-256, the
    canonical manifest and both checksums."""

    layout: str
    version: int
    files: Mapping[str, str]
    items: tuple[FileItem, ...]
    rule: str
    seed: int | None
    label_rule: str
    provisional: bool
    provenance: Mapping[str, object]
    leakage_report: Mapping[str, object]
    manifest: Mapping[str, object]
    manifest_sha256: str
    content_sha256: str
    # `intent` (one text, one label) or `multichannel` (texts grouped into cases), as the
    # manifest declares it; and the rule the cases were labelled by.
    task: str = INTENT
    case_label_rule: str = ""
    # Each item's text by key, read through `records` only: never in a repr either.
    _texts: Mapping[str, str] = field(repr=False, default_factory=dict)

    def records(self, split: str, *, purpose: str, cases: bool = False) -> list[Record]:
        """The items of `split` to score, in file order. The test split goes only to a
        final or a reproduction run (`domain.research.SplitRefusedError`). A multichannel
        text's record carries its case, the case's label, its channel and its order.
        A text-level read (one text, one label: `cases` false) of an item with no label
        is refused: only a fusion run (`cases`) reads a case's texts, whose own labels a
        version cut from annotations may leave blank."""
        if split not in SPLITS:
            msg = f"Unknown split {split!r}; one of {', '.join(SPLITS)}"
            raise ValueError(msg)
        check_read(split, purpose)
        if not cases and (blank := [i.key for i in self.items if i.split == split and not i.label]):
            msg = (
                f"item {blank[0]} has no label of its own: a text-level read needs one "
                "(a multichannel version is read by a fusion config alone)"
            )
            raise DatasetFileError(msg)
        return [
            Record(
                id=item.key,
                scenario=item.scenario,
                expected=item.label,
                text=self._texts[item.key],
                style=item.style,
                case=item.case_key,
                case_label=item.case_label,
                channel=item.channel,
                order=item.order,
            )
            for item in self.items
            if item.split == split
        ]

    def split_size(self, split: str) -> int:
        return sum(1 for item in self.items if item.split == split)

    def split_sha256(self, split: str) -> str:
        return split_sha256(
            (item.text_sha256, item.label) for item in self.items if item.split == split
        )


def content_sha256(entries: Iterable[tuple[str, str, str, str]]) -> str:
    """The hash over every item's `(key, text_sha256, label, split)`, in key order."""
    return sha256_hex(canonical_json(sorted(list(entry) for entry in entries)))


def content_sha256_of(items: Iterable[Hashed], *, task: str = INTENT) -> str:
    """A version's content hash over its items: for `intent`, `content_sha256` of each
    item's `(key, text_sha256, label, split)`, as it always was; for `multichannel`, each
    text's `(key, text_sha256, label, split, case, case_label, channel, order)`, so two
    versions that differ only in a case's label or a text's case, channel or place in
    the case's time order hash apart."""
    if task == INTENT:
        return content_sha256((i.key, i.text_sha256, i.label, i.split) for i in items)
    _check_task(task)
    return case_content_sha256(items)


def _check_task(task: str) -> None:
    if task not in TASKS:
        msg = f"Unknown task {task!r}; one of {', '.join(TASKS)}"
        raise DatasetFileError(msg)


def split_sha256(entries: Iterable[tuple[str, str]]) -> str:
    """The hash over the `(text_sha256, label)` of a split's items, sorted: the same
    texts with the same labels hash the same under any key, dataset or version, so a
    copy of a test split is known for one (ADR-0028)."""
    return sha256_hex(canonical_json(sorted(list(entry) for entry in entries)))


def _count(values: Iterable[str]) -> dict[str, int]:
    return dict(sorted(Counter(value for value in values if value).items()))


def canonical_manifest(
    *, rule: str, seed: int | None, items: Sequence[Counted], task: str = INTENT
) -> dict[str, object]:
    """The split rule, the seed and the counts by split, label, split and label,
    scenario, style and channel. Blank scenarios, styles, channels and labels are not
    counted. A `multichannel` version also names its task and counts its cases: in all,
    by case label, by split, and by split and case label (an intent version's manifest
    is what it always was)."""
    split_label: dict[str, Counter[str]] = {}
    for item in items:
        if item.label:
            split_label.setdefault(item.split, Counter())[item.label] += 1
    counts: dict[str, object] = {
        "items": len(items),
        "split": _count(item.split for item in items),
        "label": _count(item.label for item in items),
        "split_label": {
            split: dict(sorted(labels.items())) for split, labels in sorted(split_label.items())
        },
        "scenario": _count(item.scenario for item in items),
        "style": _count(item.style for item in items),
        "channel": _count(item.channel for item in items),
    }
    if task == INTENT:
        return {"rule": rule, "seed": seed, "counts": counts}
    _check_task(task)
    return {"rule": rule, "seed": seed, "task": task, "counts": {**counts, **case_counts(items)}}


def manifest_sha256(manifest: Mapping[str, object]) -> str:
    return sha256_hex(canonical_json(dict(manifest)))


def read_folder(folder: Path) -> FileDataset:
    """Read a dataset folder in either layout."""
    if (folder / FROZEN_ITEMS).is_file():
        return _read_frozen(folder)
    if (folder / EXPORT_ITEMS).is_file():
        return _read_export(folder)
    msg = f"{folder}: no {FROZEN_ITEMS} or {EXPORT_ITEMS} with a {MANIFEST}"
    raise DatasetFileError(msg)


# ---- reading files ---------------------------------------------------------------------


def _read(folder: Path, name: str) -> tuple[bytes, str]:
    path = folder / name
    if not path.is_file():
        msg = f"{folder}: {name} is missing"
        raise DatasetFileError(msg)
    data = path.read_bytes()
    return data, sha256_hex(data)


def _decoded(data: bytes, name: str) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        msg = f"{name} is not UTF-8"
        raise DatasetFileError(msg) from None


def _json_object(data: bytes, name: str) -> dict[str, object]:
    try:
        value = json.loads(_decoded(data, name))
    except json.JSONDecodeError:
        msg = f"{name} is not JSON"
        raise DatasetFileError(msg) from None
    if not isinstance(value, dict):
        msg = f"{name} is not a JSON object"
        raise DatasetFileError(msg)
    return value


def _json_lines(data: bytes, name: str) -> list[tuple[int, dict[str, object]]]:
    lines: list[tuple[int, dict[str, object]]] = []
    for number, line in enumerate(_decoded(data, name).splitlines(), start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            msg = f"{name} line {number} is not JSON"
            raise DatasetFileError(msg) from None
        if not isinstance(value, dict):
            msg = f"{name} line {number} is not a JSON object"
            raise DatasetFileError(msg)
        lines.append((number, value))
    if not lines:
        msg = f"{name} holds no item"
        raise DatasetFileError(msg)
    return lines


def _check_fields(
    value: Mapping[str, object], where: str, *, allowed: frozenset[str], required: frozenset[str]
) -> None:
    if unknown := sorted(set(value) - allowed):
        msg = f"{where}: unknown field(s) {', '.join(unknown)}"
        raise DatasetFileError(msg)
    if missing := sorted(required - set(value)):
        msg = f"{where}: missing field(s) {', '.join(missing)}"
        raise DatasetFileError(msg)


def _string(
    value: Mapping[str, object], name: str, where: str, *, required: bool, limit: int | None = None
) -> str:
    raw = value.get(name, "")
    if not isinstance(raw, str):
        msg = f"{where}: {name} is not a string"
        raise DatasetFileError(msg)
    if required and not raw.strip():
        msg = f"{where}: {name} is empty"
        raise DatasetFileError(msg)
    if limit is not None and len(raw) > limit:
        msg = f"{where}: {name} is longer than {limit} characters"
        raise DatasetFileError(msg)
    return raw


def _label(value: Mapping[str, object], name: str, where: str, *, blank: bool = False) -> str:
    label = _string(value, name, where, required=not blank)
    if blank and label == "":
        return label
    if label not in LABELS:
        msg = f"{where}: {name} is not one of {', '.join(sorted(LABELS))}"
        raise DatasetFileError(msg)
    return label


def _version(manifest: Mapping[str, object]) -> int:
    version = manifest.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 0:
        msg = f"{MANIFEST}: version is not a whole number of 0 or more"
        raise DatasetFileError(msg)
    return version


def _seed(manifest: Mapping[str, object]) -> int | None:
    seed = manifest.get("seed")
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
        msg = f"{MANIFEST}: seed is not a whole number"
        raise DatasetFileError(msg)
    return seed


def _mapping(manifest: Mapping[str, object], name: str) -> dict[str, object]:
    value = manifest.get(name, {})
    if not isinstance(value, dict):
        msg = f"{MANIFEST}: {name} is not an object"
        raise DatasetFileError(msg)
    return value


def _no_repeated_keys(items: Sequence[FileItem], name: str) -> None:
    repeated = sorted(key for key, n in Counter(item.key for item in items).items() if n > 1)
    if repeated:
        msg = f"{name}: repeated key(s) {', '.join(repeated[:5])}"
        raise DatasetFileError(msg)


def _dataset(
    layout: str,
    files: Mapping[str, str],
    read: Sequence[tuple[FileItem, str]],
    manifest: Mapping[str, object],
    *,
    label_rule: str,
    provisional: bool,
    provenance: Mapping[str, object],
    leakage_report: Mapping[str, object],
    task: str = INTENT,
    case_label_rule: str = "",
) -> FileDataset:
    items = [item for item, _ in read]
    rule = _string(manifest, "rule", MANIFEST, required=False)
    seed = _seed(manifest)
    canonical = canonical_manifest(rule=rule, seed=seed, items=items, task=task)
    return FileDataset(
        layout=layout,
        version=_version(manifest),
        files=dict(sorted(files.items())),
        items=tuple(items),
        rule=rule,
        seed=seed,
        label_rule=label_rule,
        provisional=provisional,
        provenance=dict(provenance),
        leakage_report=dict(leakage_report),
        manifest=canonical,
        manifest_sha256=manifest_sha256(canonical),
        content_sha256=content_sha256_of(items, task=task),
        task=task,
        case_label_rule=case_label_rule,
        _texts={item.key: text for item, text in read},
    )


# ---- the frozen layout -------------------------------------------------------------------


def _frozen_splits(manifest: Mapping[str, object]) -> dict[str, str]:
    """Each item's split, from the manifest's lists of ids."""
    splits = manifest.get("splits")
    if not isinstance(splits, dict) or not set(splits) <= set(SPLITS):
        msg = f"{MANIFEST}: splits must map {', '.join(SPLITS)} to lists of ids"
        raise DatasetFileError(msg)
    split_of: dict[str, str] = {}
    for split, keys in splits.items():
        if not isinstance(keys, list) or not all(isinstance(key, str) for key in keys):
            msg = f"{MANIFEST}: splits.{split} is not a list of ids"
            raise DatasetFileError(msg)
        for key in keys:
            if key in split_of:
                msg = f"{MANIFEST}: item {key} is in two splits"
                raise DatasetFileError(msg)
            split_of[key] = split
    return split_of


def _read_frozen(folder: Path) -> FileDataset:
    items_data, items_hash = _read(folder, FROZEN_ITEMS)
    manifest_data, manifest_hash = _read(folder, MANIFEST)
    manifest = _json_object(manifest_data, MANIFEST)
    _check_fields(
        manifest, MANIFEST, allowed=FROZEN_MANIFEST_FIELDS, required=FROZEN_MANIFEST_FIELDS
    )
    split_of = _frozen_splits(manifest)
    read: list[tuple[FileItem, str]] = []
    for number, value in _json_lines(items_data, FROZEN_ITEMS):
        where = f"{FROZEN_ITEMS} line {number}"
        _check_fields(value, where, allowed=FROZEN_FIELDS, required=FROZEN_FIELDS)
        key = _string(value, "id", where, required=True, limit=KEY_MAX_LENGTH)
        where = f"item {key}"
        if key not in split_of:
            msg = f"{where} is in no split of {MANIFEST}"
            raise DatasetFileError(msg)
        text = _string(value, "text", where, required=True)
        item = FileItem(
            key=key,
            split=split_of[key],
            label=_label(value, "expected", where),
            text_sha256=text_sha256(text),
            scenario=_string(value, "scenario", where, required=False, limit=TAG_MAX_LENGTH),
        )
        read.append((item, text))
    _no_repeated_keys([item for item, _ in read], FROZEN_ITEMS)
    if unlisted := sorted(set(split_of) - {item.key for item, _ in read}):
        msg = f"{MANIFEST} names item(s) {FROZEN_ITEMS} does not hold: {', '.join(unlisted[:5])}"
        raise DatasetFileError(msg)
    return _dataset(
        FROZEN_LAYOUT,
        {FROZEN_ITEMS: items_hash, MANIFEST: manifest_hash},
        read,
        manifest,
        label_rule=FROZEN_LABEL_RULE,
        provisional=False,
        provenance=FROZEN_PROVENANCE,
        leakage_report={},
    )


# ---- the export layout (slice 4.1) -------------------------------------------------------


def _export_item(value: Mapping[str, object], where: str) -> tuple[FileItem, str]:
    _check_fields(value, where, allowed=EXPORT_FIELDS, required=EXPORT_REQUIRED)
    key = _string(value, "key", where, required=True, limit=KEY_MAX_LENGTH)
    where = f"item {key}"
    split = _string(value, "split", where, required=True)
    if split not in SPLITS:
        msg = f"{where}: split is not one of {', '.join(SPLITS)}"
        raise DatasetFileError(msg)
    text = _string(value, "text", where, required=True)
    item = FileItem(
        key=key,
        split=split,
        label=_label(value, "label", where),
        text_sha256=text_sha256(text),
        scenario=_string(value, "scenario", where, required=False, limit=TAG_MAX_LENGTH),
        style=_string(value, "style", where, required=False, limit=TAG_MAX_LENGTH),
        channel=_string(value, "channel", where, required=False, limit=CHANNEL_MAX_LENGTH),
        case_key=_string(value, "case_key", where, required=False, limit=KEY_MAX_LENGTH),
        group_key=_string(value, "group_key", where, required=False, limit=KEY_MAX_LENGTH),
    )
    return item, text


def _case_item(value: Mapping[str, object], where: str) -> tuple[FileItem, str]:
    """One text of a multichannel case (`CASE_FIELDS`)."""
    _check_fields(value, where, allowed=frozenset(CASE_FIELDS), required=CASE_REQUIRED)
    key = _string(value, "key", where, required=True, limit=KEY_MAX_LENGTH)
    where = f"item {key}"
    split = _string(value, "split", where, required=True)
    if split not in SPLITS:
        msg = f"{where}: split is not one of {', '.join(SPLITS)}"
        raise DatasetFileError(msg)
    channel = _string(value, "channel", where, required=True, limit=CHANNEL_MAX_LENGTH)
    if channel not in CHANNELS:
        msg = f"{where}: channel is not one of {', '.join(CHANNELS)}"
        raise DatasetFileError(msg)
    order = value.get("order")
    if isinstance(order, bool) or not isinstance(order, int) or not 1 <= order <= ORDER_MAX:
        msg = f"{where}: order is not a whole number from 1 to {ORDER_MAX}"
        raise DatasetFileError(msg)
    text = _string(value, "text", where, required=True)
    item = FileItem(
        key=key,
        split=split,
        label=_label(value, "label", where, blank=True),
        text_sha256=text_sha256(text),
        scenario=_string(value, "scenario", where, required=False, limit=TAG_MAX_LENGTH),
        channel=channel,
        case_key=_string(value, "case", where, required=True, limit=KEY_MAX_LENGTH),
        case_label=_label(value, "case_label", where),
        order=order,
    )
    return item, text


def _task(manifest: Mapping[str, object]) -> str:
    task = manifest.get("task", INTENT)
    if not isinstance(task, str) or task not in TASKS:
        msg = f"{MANIFEST}: task is not one of {', '.join(TASKS)}"
        raise DatasetFileError(msg)
    return task


def _read_export(folder: Path) -> FileDataset:
    items_data, items_hash = _read(folder, EXPORT_ITEMS)
    manifest_data, manifest_hash = _read(folder, MANIFEST)
    manifest = _json_object(manifest_data, MANIFEST)
    task = _task(manifest)
    allowed = EXPORT_MANIFEST_FIELDS | ({SPLIT_RULE} if task == MULTICHANNEL else set())
    _check_fields(manifest, MANIFEST, allowed=allowed, required=frozenset({"version"}))
    if SPLIT_RULE in manifest:
        if "rule" in manifest:
            msg = f"{MANIFEST}: the split rule is rule or {SPLIT_RULE}, not both"
            raise DatasetFileError(msg)
        manifest = {**manifest, "rule": manifest[SPLIT_RULE]}
    reader = _case_item if task == MULTICHANNEL else _export_item
    read = [
        reader(value, f"{EXPORT_ITEMS} line {number}")
        for number, value in _json_lines(items_data, EXPORT_ITEMS)
    ]
    _no_repeated_keys([item for item, _ in read], EXPORT_ITEMS)
    if task == MULTICHANNEL:
        check_cases([item for item, _ in read])
    provisional = manifest.get("provisional", False)
    if not isinstance(provisional, bool):
        msg = f"{MANIFEST}: provisional is not true or false"
        raise DatasetFileError(msg)
    dataset = _dataset(
        EXPORT_LAYOUT,
        {EXPORT_ITEMS: items_hash, MANIFEST: manifest_hash},
        read,
        manifest,
        label_rule=_string(manifest, "label_rule", MANIFEST, required=False, limit=RULE_MAX_LENGTH),
        provisional=provisional,
        provenance=_mapping(manifest, "provenance"),
        leakage_report=_mapping(manifest, "leakage_report"),
        task=task,
        case_label_rule=_string(
            manifest, "case_label_rule", MANIFEST, required=False, limit=RULE_MAX_LENGTH
        ),
    )
    _check_declared(manifest, dataset)
    return dataset


# Line breaks `str.splitlines` honours inside a line, which `json.dumps` leaves raw with
# `ensure_ascii=False`: escaped, so that a text holding one stays on its own line.
_RAW_LINE_BREAKS = {"\x85": "\\u0085", "\u2028": "\\u2028", "\u2029": "\\u2029"}


def _json_line(value: Mapping[str, object]) -> str:
    line = json.dumps(value, ensure_ascii=False, allow_nan=False)
    for raw, escaped in _RAW_LINE_BREAKS.items():
        line = line.replace(raw, escaped)
    return line


def _line_of(item: FileItem, text: str, task: str) -> dict[str, object]:
    """An item's line, its fields in a fixed order: the intent layout's (key, split,
    label, scenario, style, channel, text), or a multichannel text's (`CASE_FIELDS`)."""
    if task == MULTICHANNEL:
        return case_line(item, text)
    return {
        "key": item.key,
        "split": item.split,
        "label": item.label,
        "scenario": item.scenario,
        "style": item.style,
        "channel": item.channel,
        "text": text,
    }


def export_bytes(
    entries: Sequence[tuple[FileItem, str]],
    *,
    version: int,
    rule: str,
    seed: int | None,
    label_rule: str,
    provisional: bool,
    provenance: Mapping[str, object],
    leakage_report: Mapping[str, object],
    task: str = INTENT,
    case_label_rule: str = "",
) -> tuple[bytes, bytes]:
    """`items.jsonl` and `manifest.json` of the export layout (slice 4.1), byte-stable:
    the items in key order, each one line of JSON with its fields in a fixed order
    (`_line_of`); the manifest with sorted keys, indented, its counts and content hash
    declared, and for a `multichannel` version its task and case label rule. Each
    entry's text must hash to its item's `text_sha256`, and a multichannel version's
    cases must hold together (`check_cases`). `read_folder` reads the two files back to
    the same items, manifest and checksums."""
    _check_task(task)
    ordered = sorted(entries, key=lambda entry: entry[0].key)
    items = [item for item, _ in ordered]
    for item, text in ordered:
        if text_sha256(text) != item.text_sha256:
            msg = f"item {item.key}: the text does not hash to the item's text_sha256"
            raise DatasetFileError(msg)
    if task == MULTICHANNEL:
        check_cases(items)
    lines = [_json_line(_line_of(item, text, task)) for item, text in ordered]
    canonical = canonical_manifest(rule=rule, seed=seed, items=items, task=task)
    manifest: dict[str, object] = {
        "version": version,
        "rule": rule,
        "seed": seed,
        "label_rule": label_rule,
        "provisional": provisional,
        "provenance": dict(provenance),
        "leakage_report": dict(leakage_report),
        "counts": canonical["counts"],
        "content_sha256": content_sha256_of(items, task=task),
    }
    if task == MULTICHANNEL:
        manifest |= {"task": task, "case_label_rule": case_label_rule}
    manifest_text = json.dumps(
        manifest, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True
    )
    return ("\n".join(lines) + "\n").encode("utf-8"), (manifest_text + "\n").encode("utf-8")


def _check_declared(manifest: Mapping[str, object], dataset: FileDataset) -> None:
    """The counts and the checksum a manifest declares must be what its items give."""
    if "counts" in manifest and manifest["counts"] != dataset.manifest["counts"]:
        msg = f"{MANIFEST}: counts differ from what {EXPORT_ITEMS} holds"
        raise DatasetFileError(msg)
    if "content_sha256" in manifest and manifest["content_sha256"] != dataset.content_sha256:
        msg = f"{MANIFEST}: content_sha256 differs from what {EXPORT_ITEMS} holds"
        raise DatasetFileError(msg)


# The names callers import from here, the multichannel ones `scoring.case_files`'s.
__all__ = [
    "CASE_FIELDS",
    "CASE_REQUIRED",
    "CHANNEL_MAX_LENGTH",
    "EXPORT_FIELDS",
    "EXPORT_ITEMS",
    "EXPORT_LAYOUT",
    "EXPORT_MANIFEST_FIELDS",
    "EXPORT_REQUIRED",
    "FROZEN_FIELDS",
    "FROZEN_ITEMS",
    "FROZEN_LABEL_RULE",
    "FROZEN_LAYOUT",
    "FROZEN_MANIFEST_FIELDS",
    "FROZEN_NAME",
    "FROZEN_PROVENANCE",
    "INTENT",
    "KEY_MAX_LENGTH",
    "LABELS",
    "MANIFEST",
    "MULTICHANNEL",
    "ORDER_MAX",
    "RULE_MAX_LENGTH",
    "SPLIT_RULE",
    "TAG_MAX_LENGTH",
    "TASKS",
    "Counted",
    "DatasetFileError",
    "FileDataset",
    "FileItem",
    "Hashed",
    "canonical_manifest",
    "check_cases",
    "content_sha256",
    "content_sha256_of",
    "export_bytes",
    "manifest_sha256",
    "read_folder",
    "split_sha256",
]

"""A dataset version written as files (ADR-0029): `items.jsonl` and `manifest.json` in
the export layout, for `manage.py dataset_export`.

A `multichannel` version (4.9) writes the multichannel layout: one line per text with
its case, the case's label, its channel and its order, and a manifest naming the task
and the dataset's case label rule (`scoring.dataset_files.export_bytes`).

Only a version cut from annotations is exported, and only when every item's
communication is stamped synthetic (its origin at ingest, never the organization's
flag, which can be flipped later): a real customer's text never reaches the
repository. Every text must still be stored and hash to its item's `text_sha256`, so
the files register (`manage.py dataset_register`) with the version's own
`content_sha256`.
"""

from __future__ import annotations

from dataclasses import dataclass

from intentguard.core.errors import InvalidInputError
from intentguard.datasets import selectors
from intentguard.datasets.models import DatasetVersion, VersionSource
from intentguard.domain.research import text_sha256
from intentguard.scoring.dataset_files import FileItem, export_bytes

SYNTHETIC = "synthetic"
KEYS_NAMED = 10


class ExportRefusedError(InvalidInputError):
    code = "export_refused"
    title = "The version cannot be written to the repository"


@dataclass(frozen=True, slots=True)
class ExportFiles:
    items: bytes  # items.jsonl
    manifest: bytes  # manifest.json
    item_count: int


def _named(keys: list[str]) -> str:
    more = f" and {len(keys) - KEYS_NAMED} more" if len(keys) > KEYS_NAMED else ""
    return ", ".join(keys[:KEYS_NAMED]) + more


def export_files(version: DatasetVersion) -> ExportFiles:
    """The version's two files; refused for a version read from files, for any item
    whose example is not synthetic, and for any text that is gone or changed."""
    if version.source != VersionSource.ANNOTATION:
        msg = f"{version} was registered from {version.source_path}: its folder is its files"
        raise ExportRefusedError(msg)
    rows = selectors.export_rows(version)
    if real := [row.item.key for row in rows if row.origin != SYNTHETIC]:
        msg = f"Only synthetic items are exported; these are not: {_named(real)}"
        raise ExportRefusedError(msg)
    if gone := [
        row.item.key
        for row in rows
        if row.text is None or text_sha256(row.text) != row.item.text_sha256
    ]:
        msg = f"These items' texts are purged or changed: {_named(gone)}"
        raise ExportRefusedError(msg)
    items, manifest = export_bytes(
        [
            (
                FileItem(
                    key=row.item.key,
                    split=row.item.split,
                    label=row.item.label,
                    text_sha256=row.item.text_sha256,
                    scenario=row.item.scenario,
                    style=row.item.style,
                    channel=row.item.channel,
                    case_key=row.item.case_key,
                    case_label=row.item.case_label,
                    order=row.item.order,
                ),
                row.text or "",
            )
            for row in rows
        ],
        version=version.version,
        rule=str(version.manifest.get("rule", "")),
        seed=_seed(version.manifest.get("seed")),
        label_rule=version.dataset.label_rule,
        provisional=version.provisional,
        provenance=version.provenance,
        leakage_report=version.leakage_report,
        task=version.dataset.task,
        case_label_rule=version.dataset.case_label_rule,
    )
    return ExportFiles(items=items, manifest=manifest, item_count=len(rows))


def _seed(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None

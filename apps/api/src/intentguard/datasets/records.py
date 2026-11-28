"""A dataset version's registry record (ADR-0028): the dataset, the manifest, the
checksums and every item's hashes, as a run's export carries it. Never a text.

`datasets.selectors.version_record` builds one from the database, and
`datasets.services.restore_version` writes one back, after checking its hashes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SHA256 = r"^[0-9a-f]{64}$"


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _blank(value: object) -> bool:
    return value == ""


def _zero(value: object) -> bool:
    return value == 0


class DatasetRecord(_Frozen):
    id: uuid.UUID
    name: str = Field(max_length=64)
    task: Literal["intent", "multichannel"]
    label_rule: str = Field(max_length=64)
    # A multichannel dataset's case label rule (4.9); left out of an export while blank,
    # so an intent dataset's record is what it always was.
    case_label_rule: str = Field(default="", max_length=64, exclude_if=_blank)
    description: str
    created_at: datetime


class ItemRecord(_Frozen):
    id: uuid.UUID
    key: str = Field(min_length=1, max_length=100)
    split: Literal["train", "val", "test"]
    # A multichannel text's own label may be blank (4.9); an intent item's never is.
    label: Literal["", "INTERESTED", "UNCERTAIN", "DISENGAGED"]
    scenario: str = Field(default="", max_length=32)
    style: str = Field(default="", max_length=32)
    channel: str = Field(default="", max_length=16)
    case_key: str = Field(default="", max_length=100)
    group_key: str = Field(default="", max_length=100)
    # A multichannel text's case label and order (4.9); left out while unset, so an
    # intent item's record is what it always was.
    case_label: Literal["", "INTERESTED", "UNCERTAIN", "DISENGAGED"] = Field(
        default="", exclude_if=_blank
    )
    order: int = Field(default=0, ge=0, le=32767, exclude_if=_zero)
    text_sha256: str = Field(pattern=SHA256)


class VersionRecord(_Frozen):
    id: uuid.UUID
    created_at: datetime
    dataset: DatasetRecord
    version: int = Field(ge=0)
    source: Literal["files", "annotation"]
    source_path: str = Field(max_length=255)
    file_checksums: dict[str, str]
    manifest: dict[str, Any]
    manifest_sha256: str = Field(pattern=SHA256)
    content_sha256: str = Field(pattern=SHA256)
    item_count: int = Field(ge=0)
    provisional: bool
    provenance: dict[str, Any]
    leakage_report: dict[str, Any]
    note: str
    items: tuple[ItemRecord, ...]

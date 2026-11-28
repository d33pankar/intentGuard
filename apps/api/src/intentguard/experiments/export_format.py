"""The JSON export of a run (ADR-0028), the durable record committed under
`experiments/`: `just reset` loses the database, never the exports.

An export holds the run with its id and timestamps, and the registry record of its
dataset version (manifest, checksums and every item's hashes), so `manage.py
import_runs` gives a fresh database both back. It holds no text, and no organization:
only the project's runs are exported. The bytes are stable (sorted keys, two-space
indents, a final newline), so writing an export again changes nothing.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from intentguard.datasets.records import VersionRecord
from intentguard.scoring.benchmark import Row

EXPORT_FORMAT: Final = "intentguard.experiment-run/1"
OPTIONAL_SHA256 = r"^([0-9a-f]{64})?$"


class ExportError(ValueError):
    """A file that claims to be a run export and does not validate."""


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ModelRecord(_Frozen):
    name: str = Field(max_length=64)
    version: str = Field(max_length=100)


Label = Literal["INTERESTED", "UNCERTAIN", "DISENGAGED"]


class RowRecord(_Frozen):
    """One scored item: its key, labels and score, never its text."""

    id: str = Field(min_length=1, max_length=100)
    scenario: str = Field(max_length=32)
    expected: Label
    predicted: Label
    score: float = Field(ge=0.0, le=1.0)
    guard: str | None
    style: str = Field(default="", max_length=32)  # rows written before 4.0 have none

    def as_row(self) -> Row:
        return Row(**self.model_dump())


class RunRecord(_Frozen):
    id: uuid.UUID
    created_at: datetime
    name: str = Field(max_length=120)
    kind: Literal["eval", "train", "calibrate", "threshold", "fusion"]
    purpose: Literal["selection", "final", "reproduction"]
    split: Literal["train", "val", "test"]
    model_name: str = Field(max_length=64)
    model_version: str = Field(max_length=100)
    prompt_style: str = Field(max_length=32)
    registered_model: ModelRecord | None
    dataset: str = Field(max_length=64)
    dataset_version: str = Field(max_length=32)
    data_sha256: str = Field(pattern=OPTIONAL_SHA256)
    params: dict[str, Any]
    metrics: dict[str, Any]
    rows: list[RowRecord]
    config_path: str = Field(max_length=255)
    config_sha256: str = Field(pattern=OPTIONAL_SHA256)
    config: dict[str, Any]
    config_key: str = Field(pattern=OPTIONAL_SHA256)
    method_key: str = Field(pattern=OPTIONAL_SHA256)
    split_sha256: str = Field(pattern=OPTIONAL_SHA256)
    commit: str = Field(max_length=40)
    dirty: bool | None
    selected_by_id: uuid.UUID | None
    seed: int | None
    environment: dict[str, Any]
    duration_ms: int | None = Field(ge=0)
    artifacts: dict[str, Any]
    reproduced: bool | None


class RunExport(_Frozen):
    format: Literal["intentguard.experiment-run/1"]
    run: RunRecord
    data_version: VersionRecord | None


def dump(export: RunExport) -> bytes:
    document = export.model_dump(mode="json")
    return (json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode()


def load(data: bytes, *, source: str) -> RunExport | None:
    """The export in `data`; None when the JSON is not a run export at all (another
    file in a results folder), an error when it claims to be one and does not validate."""
    try:
        document = json.loads(data.decode("utf-8"))
    except UnicodeDecodeError, json.JSONDecodeError:
        return None
    if not isinstance(document, dict) or document.get("format") != EXPORT_FORMAT:
        return None
    try:
        return RunExport.model_validate(document)
    except ValidationError as exc:
        msg = f"{source} is not a valid run export ({exc.error_count()} problem(s))"
        raise ExportError(msg) from None

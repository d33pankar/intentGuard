"""The one write an export makes: its `export.downloaded` audit row (ADR-0023)."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from django.db import transaction
from django.utils import timezone

from intentguard.audit.services import record
from intentguard.core.tabular import write_csv, write_jsonl
from intentguard.domain.audit import AuditAction
from intentguard.domain.auth import Permission
from intentguard.exports.selectors import Export, rfc3339
from intentguard.orgs.context import Actor, audit_actor
from intentguard.orgs.services import require

type Format = Literal["csv", "jsonl"]
CONTENT_TYPES: Final[Mapping[str, str]] = {
    "csv": "text/csv; charset=utf-8",
    "jsonl": "application/jsonl",
}


@dataclass(frozen=True, slots=True)
class ExportFile:
    filename: str
    content_type: str
    payload: bytes


def download(
    *,
    actor: Actor,
    fmt: Format,
    build: Callable[[], Export],
    filters: Mapping[str, object],
) -> ExportFile:
    """The export `build` produces, rendered as `fmt`, for a `data.export` holder.

    The `export.downloaded` event (kind, format, the filters given and the row count,
    never a row's content) commits in its own transaction before the file is returned,
    so a download that fails to send still shows in the trail."""
    require(actor, Permission.DATA_EXPORT)
    export = build()
    payload = (
        write_csv(export.columns, export.rows)
        if fmt == "csv"
        else write_jsonl(export.columns, export.rows)
    )
    with transaction.atomic():
        record(
            org=actor.org,
            actor=audit_actor(actor),
            action=AuditAction.EXPORT_DOWNLOADED,
            subject_type="export",
            subject_id=None,
            subject_label=export.kind,
            context={
                "kind": export.kind,
                "format": fmt,
                "filters": {k: _json(v) for k, v in filters.items() if v is not None},
                "rows": len(export.rows),
            },
        )
    stamp = timezone.now().strftime("%Y%m%dT%H%M%SZ")
    return ExportFile(
        filename=f"intentguard-{export.kind}-{actor.org.slug}-{stamp}.{fmt}",
        content_type=CONTENT_TYPES[fmt],
        payload=payload,
    )


def _json(value: object) -> object:
    """A filter value as the audit row stores it."""
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return rfc3339(value)
    return value

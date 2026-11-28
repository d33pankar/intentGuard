"""Contact attempt rows in import format v1, and the ways a batch is submitted: a CSV
or JSONL file, a JSON request body, or the service as the JSON endpoint calls it."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from intentguard.contacts.services import (
    COLUMNS,
    ImportReport,
    SubmittedRecord,
    read_submissions,
    record_attempts,
)
from intentguard.core.tabular import write_csv
from intentguard.domain.contacts import ContactRecord
from intentguard.orgs.context import Actor

BASE_TIME = datetime(2026, 10, 30, 9, 0, tzinfo=UTC)
OPTIONAL = ("mid", "phone", "email", "product_code", "campaign_id", "duration_seconds")


def at(hours: float) -> str:
    """An RFC 3339 instant `hours` after the base time, with its offset."""
    return (BASE_TIME + timedelta(hours=hours)).isoformat()


def row(event_id: str, **overrides: object) -> dict[str, Any]:
    """A complete row, every column present (`''` for none), for the gold card."""
    base: dict[str, Any] = dict.fromkeys(COLUMNS, "")
    base.update(
        event_id=event_id,
        occurred_at=at(0),
        channel="call",
        outcome="no_answer",
        product_code="gold-card",
    )
    base.update(overrides)
    return base


def as_csv(rows: Sequence[dict[str, Any]]) -> bytes:
    return write_csv(COLUMNS, rows)


def as_jsonl(rows: Sequence[dict[str, Any]]) -> bytes:
    return "".join(json.dumps(r) + "\n" for r in rows).encode("utf-8")


def as_json_body(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """The rows as `POST /contact-attempts` takes them."""
    attempts = []
    for r in rows:
        attempt = {
            "event_id": r["event_id"],
            "occurred_at": r["occurred_at"],
            "channel": r["channel"],
            "outcome": r["outcome"],
            "customer": {key: (r.get(key) or None) for key in ("mid", "phone", "email")}
            | {"full_name": r.get("full_name") or ""},
            "product_code": r.get("product_code") or None,
            "campaign_id": r.get("campaign_id") or None,
            "duration_seconds": _int_or_none(r.get("duration_seconds")),
            "agent_ref": r.get("agent_ref") or "",
        }
        attempts.append(attempt)
    return {"attempts": attempts}


def _int_or_none(value: object) -> int | None:
    return None if value in (None, "") else int(str(value))


def to_record(r: dict[str, Any]) -> ContactRecord:
    """A row as the JSON endpoint hands it to the service."""
    return ContactRecord(
        event_id=r["event_id"],
        occurred_at=r["occurred_at"],
        channel=r["channel"],
        outcome=r["outcome"],
        mid=r.get("mid") or None,
        phone=r.get("phone") or None,
        email=r.get("email") or None,
        full_name=r.get("full_name") or "",
        product_code=r.get("product_code") or None,
        campaign_id=r.get("campaign_id") or None,
        duration_seconds=_int_or_none(r.get("duration_seconds")),
        agent_ref=r.get("agent_ref") or "",
    )


def import_file(actor: Actor, rows: Sequence[dict[str, Any]], *, fmt: str = "csv") -> ImportReport:
    """The rows written as a file of the format and imported, as the import endpoint does."""
    data = as_csv(rows) if fmt == "csv" else as_jsonl(rows)
    submissions = read_submissions(filename=f"attempts.{fmt}", data=data)
    return record_attempts(actor=actor, submissions=submissions, source="import")


def submit(actor: Actor, rows: Sequence[dict[str, Any]]) -> ImportReport:
    """The rows recorded as the JSON endpoint records them: every row in the report."""
    submissions = [SubmittedRecord(row=i, record=to_record(r)) for i, r in enumerate(rows, start=1)]
    return record_attempts(actor=actor, submissions=submissions, source="api", list_every_row=True)


def statuses(report: ImportReport) -> list[str]:
    return [result.status for result in report.results]

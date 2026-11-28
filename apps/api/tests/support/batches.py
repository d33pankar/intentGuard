"""Batches in tests: synthetic records, files of them, and the worker's work run in
process (`drain`), so a batch completes without the queue."""

from __future__ import annotations

import io
import json
import uuid
import zipfile
from collections.abc import Iterable, Mapping, Sequence

from intentguard.communications import selectors
from intentguard.communications.models import Batch, BatchRecord, Communication, RecordOutcome
from intentguard.communications.services import (
    finish_after_scoring,
    ingest_record,
)
from intentguard.core.tabular import write_csv
from intentguard.decisions.services import process_communication
from intentguard.domain.batch_files import COLUMNS

INTERESTED = "Agent: Hello, calling about the card. Customer: Yes, I'm very interested, sign me up."
NOT_INTERESTED = "Agent: Hello, calling about the card. Customer: No thanks, I'm not interested."


def record(n: int, **overrides: object) -> dict[str, object]:
    """Record n of a synthetic batch: its own customer and transcript."""
    text = (INTERESTED if n % 2 else NOT_INTERESTED) + f" Reference {n}."
    values: dict[str, object] = {
        "text": text,
        "product_code": "gold-card",
        "phone": f"+91 98765 {n:05d}",
        "interaction_ref": f"call-{n}",
    }
    values.update(overrides)
    return values


def jsonl(records: Iterable[Mapping[str, object]]) -> bytes:
    return "".join(json.dumps(dict(r), ensure_ascii=False) + "\n" for r in records).encode()


def csv_bytes(records: Sequence[Mapping[str, object]], columns: Sequence[str] = COLUMNS) -> bytes:
    return write_csv(columns, records)


def zip_bytes(members: Mapping[str, str | bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def drain(batch: Batch | uuid.UUID, *, rounds: int = 5) -> None:
    """What workers would do for the batch: ingest every pending record, then score every
    pending communication it created, until nothing is pending."""
    batch_id = batch.pk if isinstance(batch, Batch) else batch
    for _ in range(rounds):
        records = list(
            BatchRecord.objects.filter(batch_id=batch_id, outcome=RecordOutcome.PENDING)
            .order_by("position")
            .values_list("pk", flat=True)
        )
        for record_id in records:
            ingest_record(record_id)
        communications = list(
            Communication.objects.filter(batch_id=batch_id, status="pending").values_list(
                "pk", flat=True
            )
        )
        for communication_id in communications:
            process_communication(communication_id)
            finish_after_scoring(communication_id)
        if not records and not communications:
            return
    raise AssertionError("the batch still has pending work")


def outcomes(batch: Batch) -> dict[str, int]:
    return selectors.progress_of([batch.pk])[batch.pk].record_counts()

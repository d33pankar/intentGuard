"""A batch's transcripts, phones, emails, names and file names never reach the logs, a
record's errors or the audit rows (ADR-0015, ADR-0016, ADR-0025): the upload, every
record's job as the worker runs it (a created, a rejected, a conflicting and a failing
record), and the batch's completion."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.test import Client

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.communications.models import Batch, BatchRecord
from intentguard.communications.services import ingestion
from intentguard.customers.services import resolve_customer
from intentguard.orgs.models import Membership
from intentguard.worker import tasks
from support.batches import jsonl

if TYPE_CHECKING:
    from conftest import RenderedLogs

pytestmark = pytest.mark.django_db

WORD = "quokka" + "zephyr"  # in the transcripts and the file name; never on a source line
NAME = "Zelda Canarywood"
PHONE = "+91 98765 48888"
PHONE_DIGITS = "9876548888"
EMAIL = "zelda.canary@example.com"
OTHER_EMAIL = "canary.batch@example.com"


def _context(attempts: int) -> Any:
    """What the worker hands a task: the job's id and how many runs it had."""
    return SimpleNamespace(job=SimpleNamespace(id=41, attempts=attempts, queue="batches"))


def test_canaries_never_reach_logs_errors_or_audit_rows(
    owner: Membership,
    owner_client: Client,
    product: Product,
    rendered_logs: RenderedLogs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resolve_customer(actor=owner, email=OTHER_EMAIL)  # so that the third record conflicts
    text = f"Agent: Calling about {WORD}. Customer: Yes, {NAME} here, send it to {EMAIL}."
    records = [
        {"text": text, "product_code": "gold-card", "phone": PHONE, "full_name": NAME},
        {"text": text, "product_code": f"card-{PHONE_DIGITS}", "email": EMAIL},
        {"text": text, "product_code": "gold-card", "phone": PHONE, "email": OTHER_EMAIL},
        {"text": text + " Again.", "product_code": "gold-card", "email": "fail@example.com"},
    ]
    upload = SimpleUploadedFile(f"{WORD}-{PHONE_DIGITS}.jsonl", jsonl(records))
    response = owner_client.post("/api/v1/batches/upload", {"file": upload})
    assert response.status_code == 202, response.content
    batch = Batch.objects.get()
    created, rejected, conflict, failing = BatchRecord.objects.filter(batch=batch).order_by(
        "position"
    )

    for record in (created, rejected, conflict):
        tasks.ingest_batch_record(_context(0), str(record.pk))

    def violate(*args: object, **kwargs: object) -> None:
        # A unique violation's message repeats the row (Postgres' DETAIL line).
        raise IntegrityError(f"duplicate key: Key (value)=({EMAIL}, {WORD}) already exists")

    monkeypatch.setattr(ingestion, "enqueue_scoring", violate)
    for attempt in range(4):  # the last run settles the record as failed
        with pytest.raises(IntegrityError):
            tasks.ingest_batch_record(_context(attempt), str(failing.pk))
    monkeypatch.undo()

    outcomes = [r.outcome for r in BatchRecord.objects.filter(batch=batch).order_by("position")]
    assert outcomes == ["created", "rejected", "identity_conflict", "failed"]
    stored = list(BatchRecord.objects.filter(batch=batch).values("error", "errors", "member"))
    events = list(AuditEvent.objects.for_org(owner.org).order_by("created_at", "id"))
    assert {"batch.created", "batch.finalized", "communication.ingested"} <= {
        e.action for e in events
    }
    rendered_events = json.dumps(
        [[e.subject_label, e.actor_display, e.changes, e.context] for e in events]
    )
    detail = owner_client.get(f"/api/v1/batches/{batch.pk}/records").json()["data"]
    lines = rendered_logs.text
    # The lines this test reads were captured: the request and every record's job.
    assert "/api/v1/batches/upload" in lines and "batch_record_done" in lines
    assert "batch_record_failed" in lines
    for canary in (WORD, NAME, "Canarywood", PHONE, PHONE_DIGITS, EMAIL, OTHER_EMAIL):
        assert canary not in lines, canary
        assert canary not in rendered_events, canary
    # A record's error repeats only what its caller sent as a product code (as the contact
    # import's report does), and goes back to that caller alone.
    for shown in (json.dumps(stored, default=str), json.dumps(detail["items"])):
        for canary in (WORD, NAME, "Canarywood", PHONE, EMAIL, OTHER_EMAIL):
            assert canary not in shown, canary
        assert PHONE_DIGITS not in shown.replace(f"card-{PHONE_DIGITS}", "")

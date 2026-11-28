"""EC2a of Phase 3: a batch of 1,000 synthetic records completes with a correct summary
(10-phase-3-plan.md). Duplicates, rejections and identity conflicts are mixed in by
construction, so every count of the summary is known in advance."""

from __future__ import annotations

import pytest

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.communications.models import Assessment, BatchStatus, Communication
from intentguard.communications.services import BatchDefaults, upload_batch
from intentguard.customers.services import resolve_customer
from intentguard.decisions.models import Decision, DecisionInput
from intentguard.orgs.models import Membership
from support.batches import drain, jsonl, outcomes, record

pytestmark = pytest.mark.django_db

SIZE = 1_000


def _synthetic(n: int) -> dict[str, object]:
    if n % 10 == 0:
        return record(n - 1)  # the previous call again: a duplicate
    if n % 25 == 3:
        return record(n, phone=None)  # no identifier: rejected
    if n % 100 == 47:
        # The phone of one customer and the email of another: an identity conflict.
        return record(n, phone="+91 99999 00001", email="other@example.com")
    return record(n)


def test_a_thousand_records_complete_with_a_correct_summary(
    owner: Membership, product: Product
) -> None:
    resolve_customer(actor=owner, phone="+91 99999 00001")
    resolve_customer(actor=owner, email="other@example.com")
    data = jsonl(_synthetic(n) for n in range(1, SIZE + 1))
    batch = upload_batch(
        actor=owner, filename="thousand.jsonl", data=data, defaults=BatchDefaults()
    )
    assert batch.record_count == SIZE

    drain(batch)

    batch.refresh_from_db()
    assert batch.status == BatchStatus.COMPLETED
    expected = {
        "pending": 0,
        "created": 850,
        "duplicate": 100,
        "rejected": 40,
        "identity_conflict": 10,
        "failed": 0,
        "cancelled": 0,
    }
    assert outcomes(batch) == expected
    created = Communication.objects.filter(batch=batch)
    assert created.count() == 850
    assert created.filter(status="scored").count() == 850
    # One assessment, one decision version and one input per created communication.
    assert Assessment.objects.filter(communication__batch=batch).count() == 850
    assert DecisionInput.objects.filter(assessment__communication__batch=batch).count() == 850
    assert Decision.objects.count() == 850
    [completed] = AuditEvent.objects.filter(action="batch.completed", subject_id=batch.pk)
    assert completed.context["records"] == expected
    assert completed.context["scoring"] == {
        "pending": 0,
        "scored": 850,
        "failed": 0,
        "skipped": 0,
    }
    assert AuditEvent.objects.filter(action="communication.ingested").count() == 850

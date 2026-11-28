"""EC1 of Phase 3 for a file: the same input ingested again creates no duplicate
communications, assessments or decisions (10-phase-3-plan.md). The directory form
of the criterion is `test_discovery.py` (3.3)."""

from __future__ import annotations

import pytest

from intentguard.catalog.models import Product
from intentguard.communications.models import BatchRecord, BatchStatus
from intentguard.communications.services import BatchDefaults, upload_batch
from intentguard.orgs.models import Membership
from support.batches import csv_bytes, drain, jsonl, outcomes, record, zip_bytes
from support.db import db_fingerprint

pytestmark = pytest.mark.django_db

HISTORY = (
    "communications_communication",
    "communications_assessment",
    "decisions_decision",
    "decisions_decisioninput",
    "customers_customer",
    "customers_customeridentifier",
)
HEADER = "Customer Phone: +91 98765 3{n:04d}\nProduct ID: gold-card\n\n"


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        ("calls.jsonl", jsonl(record(n) for n in range(1, 21))),
        ("calls.csv", csv_bytes([record(n) for n in range(1, 21)])),
        # No interaction refs and no keys: a zip's records dedupe on their content.
        (
            "calls.zip",
            zip_bytes(
                {
                    f"call-{n}.txt": HEADER.format(n=n) + record(n)["text"]  # type: ignore[operator]
                    for n in range(1, 21)
                }
            ),
        ),
    ],
)
def test_ingesting_the_same_file_again_changes_nothing(
    owner: Membership, product: Product, filename: str, data: bytes
) -> None:
    first = upload_batch(actor=owner, filename=filename, data=data, defaults=BatchDefaults())
    drain(first)
    assert outcomes(first)["created"] == 20
    before = db_fingerprint(*HISTORY)

    again = upload_batch(actor=owner, filename=filename, data=data, defaults=BatchDefaults())
    drain(again)

    again.refresh_from_db()
    assert again.status == BatchStatus.COMPLETED
    assert outcomes(again)["duplicate"] == 20 and outcomes(again)["created"] == 0
    assert db_fingerprint(*HISTORY) == before
    # Each duplicate names the communication the first batch created.
    originals = dict(
        BatchRecord.objects.filter(batch=first).values_list("position", "communication_id")
    )
    repeats = dict(
        BatchRecord.objects.filter(batch=again).values_list("position", "communication_id")
    )
    assert repeats == originals

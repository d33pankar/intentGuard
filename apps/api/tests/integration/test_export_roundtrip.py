"""EC4c, and EC1 again (ADR-0023): the contact-attempt export re-imports through
`record_attempts` with zero changes, in both formats; its rows parse back to the stored
events field by field; a merged customer exports under its survivor's MID and still
re-imports as a duplicate. The only rows a round trip adds are the download's own audit
event."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import pytest
from django.utils import timezone

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.catalog.services import create_campaign
from intentguard.contacts.models import ContactAttempt
from intentguard.contacts.services import COLUMNS, read_submissions, record_attempts
from intentguard.core.tabular import read_table
from intentguard.customers.models import Customer
from intentguard.customers.services import resolve_customer
from intentguard.domain.cells import unguard
from intentguard.exports import selectors, services
from intentguard.exports.services import ExportFile, Format
from intentguard.orgs.models import Membership
from support.contacts import at, row, submit
from support.db import db_fingerprint

pytestmark = pytest.mark.django_db

TABLES = (
    "contacts_contactattempt",
    "customers_customer",
    "customers_customeridentifier",
    "customers_identityconflict",
)
PHONES = ("+91 98765 41000", "+91 98765 41001", "+91 98765 41002")
EMAIL = "dev@example.com"
EVENTS = ("rt-1", "rt-2", "rt-3", "rt-4", "rt-5")


@pytest.fixture
def history(owner: Membership, product: Product) -> dict[str, Any]:
    """Events referenced by phone, by MID and by email across two campaigns, every
    optional column exercised (one agent reference holding a Unicode line separator,
    which a JSONL line must keep inside its cell), one customer later merged into
    another (the redirection set directly: `merge_customers` has its own tests)."""
    winback = create_campaign(actor=owner, product=product, name="Winback")
    survivor = resolve_customer(actor=owner, phone=PHONES[0], full_name="Asha Rao").customer
    merged = resolve_customer(actor=owner, phone=PHONES[1], full_name="A. Rao").customer
    report = submit(
        owner,
        [
            row(
                "rt-1",
                phone=PHONES[2],
                outcome="connected",
                duration_seconds="90",
                agent_ref="Ana\u2028K",
            ),
            row(
                "rt-2",
                phone=PHONES[2],
                occurred_at=at(1),
                channel="sms",
                campaign_id=str(winback.pk),
            ),
            row("rt-3", mid=survivor.mid, occurred_at=at(2.5), outcome="busy"),
            row(
                "rt-4",
                mid=merged.mid,
                occurred_at=at(3),
                outcome="connected",
                duration_seconds="30",
            ),
            row("rt-5", email=EMAIL, full_name="Dev", occurred_at=at(4)),
        ],
    )
    assert (report.created, report.rejected, report.identity_conflicts) == (5, 0, 0), report
    Customer.objects.filter(pk=merged.pk).update(merged_into=survivor, merged_at=timezone.now())
    return {"survivor": survivor, "merged": merged, "winback": winback}


def _other_events() -> list[tuple[object, ...]]:
    return list(
        AuditEvent.objects.exclude(action="export.downloaded")
        .order_by("created_at", "id")
        .values_list("pk", "action", "subject_id", "context")
    )


def _parsed(file: ExportFile, fmt: Format) -> list[dict[str, Any]]:
    if fmt == "jsonl":
        return [json.loads(line) for line in file.payload.decode("utf-8").split("\n") if line]
    read = read_table(filename=file.filename, data=file.payload, columns=COLUMNS)
    return [{k: unguard(v) for k, v in r.values.items()} for r in read]


def _int_or_none(value: object) -> int | None:
    return None if value in ("", None) else int(str(value))


@pytest.mark.parametrize("fmt", ["csv", "jsonl"])
def test_contact_export_reimports_unchanged(
    owner: Membership, history: dict[str, Any], fmt: Format
) -> None:
    before = db_fingerprint(*TABLES)
    events_before = _other_events()

    file = services.download(
        actor=owner, fmt=fmt, build=lambda: selectors.contact_attempts(owner.org), filters={}
    )
    submissions = read_submissions(filename=file.filename, data=file.payload)
    report = record_attempts(actor=owner, submissions=submissions, source="import")

    assert (report.total, report.created, report.duplicates) == (5, 0, 5), report
    assert (report.event_conflicts, report.identity_conflicts, report.rejected) == (0, 0, 0)
    assert db_fingerprint(*TABLES) == before
    assert _other_events() == events_before
    [download] = AuditEvent.objects.filter(action="export.downloaded")
    assert download.context == {
        "kind": "contact-attempts",
        "format": fmt,
        "filters": {},
        "rows": 5,
    }


@pytest.mark.parametrize("fmt", ["csv", "jsonl"])
def test_the_exported_rows_are_the_stored_events(
    owner: Membership, history: dict[str, Any], fmt: Format
) -> None:
    file = services.download(
        actor=owner, fmt=fmt, build=lambda: selectors.contact_attempts(owner.org), filters={}
    )

    rows = _parsed(file, fmt)

    assert [list(r) for r in rows] == [list(COLUMNS)] * 5
    assert [r["event_id"] for r in rows] == list(EVENTS)  # oldest first
    stored = {
        a.event_id: a
        for a in ContactAttempt.objects.filter(org=owner.org).select_related(
            "customer__merged_into", "campaign__product"
        )
    }
    for r in rows:
        attempt = stored[r["event_id"]]
        effective = attempt.customer.merged_into or attempt.customer
        assert r["mid"] == effective.mid
        assert (r["phone"], r["email"], r["full_name"]) == ("", "", "")
        assert (r["channel"], r["outcome"]) == (attempt.channel, attempt.outcome)
        assert datetime.fromisoformat(r["occurred_at"]) == attempt.occurred_at
        assert r["occurred_at"].endswith("Z")
        assert r["product_code"] == attempt.campaign.product.code
        assert r["campaign_id"] == str(attempt.campaign_id)
        assert _int_or_none(r["duration_seconds"]) == attempt.duration_seconds
        assert r["agent_ref"] == attempt.agent_ref
    by_event = {r["event_id"]: r for r in rows}
    assert by_event["rt-4"]["mid"] == history["survivor"].mid != history["merged"].mid
    assert by_event["rt-2"]["campaign_id"] == str(history["winback"].pk)
    assert (by_event["rt-1"]["agent_ref"], _int_or_none(by_event["rt-1"]["duration_seconds"])) == (
        "Ana\u2028K",
        90,
    )
    text = file.payload.decode("utf-8")
    for secret in (*PHONES, "9876541", EMAIL, "Asha", "Dev"):
        assert secret not in text, secret

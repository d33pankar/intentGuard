"""Canary phones, emails and names in valid and invalid contact rows never appear in
logs, in the report's problems or in audit rows (ADR-0015, ADR-0016)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.customers.services import resolve_customer
from intentguard.orgs.models import Membership
from support.contacts import as_csv, row

if TYPE_CHECKING:
    from conftest import RenderedLogs

pytestmark = pytest.mark.django_db

NAME = "Zelda Canarywood"
PHONE = "+91 98765 47777"
PHONE_DIGITS = "9876547777"
EMAIL = "zelda.canary@example.com"
OTHER_EMAIL = "canary.second@example.com"
CANARIES = (NAME, "Canarywood", PHONE, PHONE_DIGITS, EMAIL, OTHER_EMAIL, "zelda.canary")


def test_canaries_never_reach_logs_problems_or_audit_rows(
    owner: Membership, owner_client: Client, product: Product, rendered_logs: RenderedLogs
) -> None:
    resolve_customer(actor=owner, email=OTHER_EMAIL)  # so that the fourth row conflicts
    rows = [
        row("leak-1", phone=PHONE, email=EMAIL, full_name=NAME, outcome="connected"),
        row("leak-2", phone=PHONE, full_name=NAME, outcome="maybe"),
        row("leak-3", phone="12", full_name=NAME),  # too short to be a number
        row("leak-4", phone=PHONE, email=OTHER_EMAIL, full_name=NAME),
        row("leak-5", email=EMAIL, product_code=f"card-{PHONE_DIGITS}"),
        row(f"leak-{PHONE_DIGITS}", email="nope@@example", full_name=NAME),
    ]
    upload = SimpleUploadedFile("attempts.csv", as_csv(rows), content_type="text/csv")

    response = owner_client.post("/api/v1/contact-attempts/import", {"file": upload})

    assert response.status_code == 200, response.content
    report = response.json()["data"]
    counts = (report["created"], report["rejected"], report["identity_conflicts"])
    assert counts == (1, 4, 1), report["results"]
    problems = json.dumps([r["problems"] for r in report["results"]])
    events = list(AuditEvent.objects.for_org(owner.org).order_by("created_at", "id"))
    assert {"customer.created", "identity_conflict.recorded", "contact_attempts.recorded"} <= {
        e.action for e in events
    }
    rendered_events = json.dumps(
        [[e.subject_label, e.actor_display, e.changes, e.context] for e in events]
    )
    assert "/api/v1/contact-attempts/import" in rendered_logs.text  # the request was logged
    for canary in (NAME, "Canarywood", PHONE, EMAIL, OTHER_EMAIL, "zelda.canary"):
        assert canary not in problems, canary
        assert canary not in rendered_events, canary
        assert canary not in rendered_logs.text, canary
    # The digits of the phone appear only where the caller put them: an event id and a
    # product code, which the report repeats to the caller and nothing else.
    assert PHONE_DIGITS not in rendered_events and PHONE_DIGITS not in rendered_logs.text

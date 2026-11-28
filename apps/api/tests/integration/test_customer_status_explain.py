"""An opt-in look at the plan of `customer_campaign_status` under volume: 100,000
synthetic attempts for one organization, then EXPLAIN (ANALYZE) of the list query
filtered by organization and campaign. Set `IG_TEST_EXPLAIN=1` to run it; the plan
is printed with `-s`, and the slice records its summary in the plan's as-built block.
Everything happens inside the test's transaction, so nothing persists."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from django.db import connection

from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import create_campaign
from intentguard.contacts.models import ContactAttempt
from intentguard.customers.models import Customer
from intentguard.dashboard import selectors
from intentguard.orgs.models import Membership

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(not os.environ.get("IG_TEST_EXPLAIN"), reason="set IG_TEST_EXPLAIN=1"),
]

CUSTOMERS = 10_000
ATTEMPTS = 100_000
CAMPAIGNS = 10
BASE = datetime(2026, 1, 1, tzinfo=UTC)


def test_the_status_list_plan_under_volume(owner: Membership, product: Product) -> None:
    org = owner.org
    campaigns = [Campaign.objects.get(product=product, is_default=True)] + [
        create_campaign(actor=owner, product=product, name=f"Campaign {i}")
        for i in range(1, CAMPAIGNS)
    ]
    customers = Customer.objects.bulk_create(
        [Customer(org=org, mid=f"MID-{i:06d}") for i in range(1, CUSTOMERS + 1)], batch_size=2_000
    )
    outcomes = ["no_answer", "busy", "connected", "declined", "voicemail"]
    ContactAttempt.objects.bulk_create(
        (
            ContactAttempt(
                id=uuid.uuid7(),
                org=org,
                event_id=f"load-{i}",
                customer=customers[i % CUSTOMERS],
                campaign=campaigns[(i // CUSTOMERS) % CAMPAIGNS],
                channel="call",
                outcome=outcomes[i % len(outcomes)],
                occurred_at=BASE + timedelta(minutes=i),
                source="import",
                import_id=uuid.uuid7(),
            )
            for i in range(ATTEMPTS)
        ),
        batch_size=5_000,
    )
    assert ContactAttempt.objects.for_org(org).count() == ATTEMPTS
    # Rows written inside this transaction have no statistics yet; without them the
    # planner takes every table for empty and nests loops over 10,000 rows.
    with connection.cursor() as cursor:
        for table in (
            "contacts_contactattempt",
            "customers_customer",
            "catalog_campaign",
            "communications_communication",
            "decisions_decision",
        ):
            cursor.execute(f"ANALYZE {table}")

    cases = {
        "one campaign": selectors.customer_status_of(org, campaign_id=campaigns[3].pk),
        "whole organization": selectors.customer_status_of(org),
        "one customer": selectors.customer_status_of(org, customer_mid="MID-000042"),
    }
    for name, queryset in cases.items():
        page = queryset.order_by("-updated_at", "-id")[:50]
        sql, params = page.query.sql_with_params()
        with connection.cursor() as cursor:
            cursor.execute(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT) {sql}", params)
            plan = "\n".join(line for (line,) in cursor.fetchall())
        print(f"\n==== {name} ====\n{plan}")  # noqa: T201  (the test's output, read with -s)
        assert "Execution Time" in plan
    assert len(list(cases["one campaign"][:50])) == 50
    assert [r.customer.mid for r in cases["one customer"]] == ["MID-000042"] * CAMPAIGNS

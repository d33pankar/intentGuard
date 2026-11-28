"""The planner's row estimate under the pilot policy (ADR-0039, `communications/0019`).

A policy's expression is part of every query on its table, so the planner estimates it too.
`communications/0018` wrote the system arm as `(SELECT intentguard_scope()) = 'system'`, which
the planner takes for an equality with an unknown value (0.005): with many organizations the
policy's `OR` came to about `1 / organizations + 0.005`, and that factor multiplied the
estimate of every scan, so a tenant's thousands of rows were planned for a few dozen and the
plans above the scan were chosen for the wrong size. `0019` puts the comparison inside the
subquery, which the planner estimates at one half.

The table here has many organizations with one communication each and one with thousands,
analyzed inside the test's transaction. The estimate for the large organization's rows, in its
own scope, is held within 5x of the count; with `0018`'s expression put back (the migration's
own reverse statement) the same query is shown to be off by more than that."""

from __future__ import annotations

import importlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from django.db import connection

from intentguard.catalog.models import Campaign, Product
from intentguard.communications.models import Communication
from intentguard.core import tenancy
from intentguard.customers.models import Customer
from intentguard.orgs.models import Organization

pytestmark = pytest.mark.django_db

TABLE = "communications_communication"
MIGRATION: Any = importlib.import_module(
    "intentguard.communications.migrations.0019_rls_pilot_estimate"
)
SMALL_ORGANIZATIONS = 40
LARGE = 3000
WITHIN = 5


def _organization(n: int, rows: int) -> Organization:
    """An organization with `rows` communications of one customer and campaign."""
    org = Organization.objects.create(slug=f"estimate-{n}", name=f"Estimate {n}")
    product = Product.objects.create(org=org, code="card", name="Card")
    campaign = Campaign.objects.create(org=org, product=product, name="Default", is_default=True)
    customer = Customer.objects.create(org=org, mid="MID-000001")
    Communication.objects.bulk_create(
        Communication(
            org=org,
            customer=customer,
            campaign=campaign,
            idempotency_key=f"estimate-{i}",
            event_time=datetime(2026, 11, 1, tzinfo=UTC),
            text="Customer: Yes, send it.",
            text_sha256="0" * 64,
        )
        for i in range(rows)
    )
    return org


@pytest.fixture
def large() -> Organization:
    """Many organizations and one large one, with the table's statistics fresh."""
    for n in range(SMALL_ORGANIZATIONS):
        _organization(n, 1)
    org = _organization(SMALL_ORGANIZATIONS, LARGE)
    with connection.cursor() as cursor:
        cursor.execute(f"ANALYZE {TABLE}")
    return org


def _scan_rows(node: dict[str, Any]) -> float:
    """The planner's row estimate at the node that reads the table."""
    if node.get("Relation Name") == TABLE:
        return float(node["Plan Rows"])
    found = [_scan_rows(child) for child in node.get("Plans", [])]
    return max(found, default=0.0)


def _estimated(org_id: uuid.UUID) -> float:
    """Rows the planner expects of the organization's communications, in its own scope, for
    a query that carries its own filter as every selector's does."""
    with connection.cursor() as cursor, tenancy.org_scope(org_id):
        cursor.execute(
            f"EXPLAIN (FORMAT JSON) SELECT count(*) FROM {TABLE} WHERE org_id = %s",  # noqa: S608
            [org_id],
        )
        (plan,) = cursor.fetchone()
    document = json.loads(plan) if isinstance(plan, str) else plan
    return _scan_rows(document[0]["Plan"])


def test_an_organizations_rows_are_estimated_within_5x(large: Organization) -> None:
    estimate = _estimated(large.pk)
    assert LARGE / WITHIN <= estimate <= LARGE * WITHIN, estimate


def test_the_expression_0018_wrote_fails_the_same_bound(large: Organization) -> None:
    """The proof that the bound means something: with the policy as `0018` left it (the
    reverse statement of `0019`, inside this test's transaction) the estimate for the same
    rows is short by far more than 5x, and `0019`'s statement brings it back."""
    with connection.cursor() as cursor:
        cursor.execute(MIGRATION.AS_0018_WROTE_IT)
        before = _estimated(large.pk)
        cursor.execute(MIGRATION.ESTIMABLE)
    after = _estimated(large.pk)
    assert before < LARGE / WITHIN, before
    assert before * WITHIN < after, (before, after)
    assert LARGE / WITHIN <= after <= LARGE * WITHIN, after


def test_the_policy_reads_as_0019_wrote_it() -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT qual, with_check FROM pg_policies"
            " WHERE tablename = %s AND policyname = 'tenant'",
            [TABLE],
        )
        using, check = cursor.fetchone()
    assert using == check
    # The comparison is inside the subquery: a boolean the planner can estimate.
    assert "intentguard_scope() = 'system'" in using
    assert "intentguard_scope() AS intentguard_scope) = 'system'" not in using

"""Contact metrics (ADR-0020, EC2): failed attempts count, only connected attempts
move first and last contacted, transcripts move nothing, and the selector always
equals `summarize()` over the history."""

from __future__ import annotations

import itertools
from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from intentguard.catalog.models import Product
from intentguard.catalog.services import create_campaign
from intentguard.communications.services import IngestRequest, ingest
from intentguard.contacts import selectors
from intentguard.customers.models import Customer
from intentguard.customers.services import resolve_customer
from intentguard.domain.contacts import AttemptEvent, ContactOutcome, summarize
from intentguard.orgs.models import Membership
from support.contacts import BASE_TIME, at, row, submit

pytestmark = pytest.mark.django_db

SEQUENCE = ["no_answer", "declined", "connected", "busy", "connected", "voicemail"]
_ids = itertools.count()


def _metrics(owner: Membership, customer: Customer) -> dict[str, tuple[object, ...]]:
    return {
        m.campaign.name: (
            m.attempts_total,
            m.attempts_successful,
            m.attempts_failed,
            m.first_contacted_at,
            m.last_contacted_at,
            m.last_attempt_at,
            m.last_outcome,
        )
        for m in selectors.metrics_of(owner.org, customer=customer)
    }


def test_only_connected_attempts_move_first_and_last_contacted(
    owner: Membership, product: Product, owner_client: Client
) -> None:
    rows = [
        row(f"seq-{i}", phone="+91 98765 40001", outcome=outcome, occurred_at=at(i))
        for i, outcome in enumerate(SEQUENCE, start=1)
    ]
    failed_only = [
        row(f"fail-{i}", phone="+91 98765 40002", outcome=outcome, occurred_at=at(i))
        for i, outcome in enumerate(["no_answer", "busy", "declined"], start=1)
    ]
    report = submit(owner, rows + failed_only)
    assert report.created == 9
    reached = Customer.objects.get(identifiers__value_normalized="+919876540001")
    missed = Customer.objects.get(identifiers__value_normalized="+919876540002")
    t = {i: BASE_TIME + timedelta(hours=i) for i in range(1, 7)}

    assert _metrics(owner, reached) == {"Default": (6, 2, 4, t[3], t[5], t[6], "voicemail")}
    assert _metrics(owner, missed) == {"Default": (3, 0, 3, None, None, t[3], "declined")}
    # A transcript for the pair changes no metric: contact is what attempts record.
    ingest(
        actor=owner,
        request=IngestRequest(
            text="Customer: Yes, send me the details.", product_code="gold-card", mid=missed.mid
        ),
    )
    assert _metrics(owner, missed) == {"Default": (3, 0, 3, None, None, t[3], "declined")}
    # The summary endpoint says the same, per campaign, over the merge group.
    data = owner_client.get(f"/api/v1/contact-attempts/summary?customer={reached.mid}").json()[
        "data"
    ]
    assert data["customer_mid"] == reached.mid
    [campaign] = data["campaigns"]
    assert campaign["campaign"]["product_name"] == "Gold Card"
    assert (campaign["attempts_failed"], campaign["last_outcome"]) == (4, "voicemail")
    assert campaign["first_contacted_at"] == "2026-10-30T12:00:00Z"
    assert (
        owner_client.get("/api/v1/contact-attempts/summary?customer=MID-999999").status_code == 404
    )


def test_metrics_cover_the_merge_group_per_campaign(owner: Membership, product: Product) -> None:
    survivor = resolve_customer(actor=owner, phone="+91 90000 00001").customer
    merged = resolve_customer(actor=owner, phone="+91 90000 00002").customer
    other = create_campaign(actor=owner, product=product, name="Winback")
    submit(
        owner,
        [
            row("m-1", mid=survivor.mid, outcome="connected", occurred_at=at(1)),
            row("m-2", mid=merged.mid, outcome="no_answer", occurred_at=at(2)),
            row(
                "m-3", mid=merged.mid, outcome="busy", occurred_at=at(3), campaign_id=str(other.pk)
            ),
        ],
    )
    Customer.objects.filter(pk=merged.pk).update(merged_into=survivor, merged_at=timezone.now())

    survivor.refresh_from_db()
    assert _metrics(owner, survivor) == {
        "Default": (
            2,
            1,
            1,
            BASE_TIME + timedelta(hours=1),
            BASE_TIME + timedelta(hours=1),
            BASE_TIME + timedelta(hours=2),
            "no_answer",
        ),
        "Winback": (1, 0, 1, None, None, BASE_TIME + timedelta(hours=3), "busy"),
    }
    only_other = selectors.metrics_of(owner.org, customer=survivor, campaign_id=other.pk)
    assert [m.campaign.name for m in only_other] == ["Winback"]


@settings(
    max_examples=12, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(
    outcomes=st.lists(st.sampled_from(sorted(ContactOutcome)), min_size=0, max_size=8),
    hours=st.lists(st.integers(min_value=0, max_value=48), min_size=8, max_size=8),
)
def test_metrics_rebuild_from_history(
    owner: Membership, product: Product, outcomes: list[str], hours: list[int]
) -> None:
    """The selector equals `summarize()` over the attempts, whatever their order and
    outcomes; every example gets its own customer and event ids."""
    n = next(_ids)
    phone = f"+91 97000 {n:05d}"
    events = [
        AttemptEvent(f"h{n}-{i}", outcome, BASE_TIME + timedelta(hours=hours[i]))
        for i, outcome in enumerate(outcomes)
    ]
    submit(
        owner,
        [
            row(e.event_id, phone=phone, outcome=e.outcome, occurred_at=e.occurred_at.isoformat())
            for e in events
        ],
    )
    customer = Customer.objects.filter(identifiers__value_normalized=phone.replace(" ", "")).first()

    if customer is None:
        assert not events
        return
    [metrics] = selectors.metrics_of(owner.org, customer=customer)
    expected = summarize(events)
    assert (metrics.attempts_total, metrics.attempts_successful, metrics.attempts_failed) == (
        expected.attempts_total,
        expected.attempts_successful,
        expected.attempts_failed,
    )
    assert (metrics.first_contacted_at, metrics.last_contacted_at) == (
        expected.first_contacted_at,
        expected.last_contacted_at,
    )
    assert (metrics.last_attempt_at, metrics.last_outcome) == (
        expected.last_attempt_at,
        expected.last_outcome,
    )

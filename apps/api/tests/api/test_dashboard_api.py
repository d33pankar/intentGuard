from datetime import UTC, timedelta

import pytest
from django.test import Client
from django.utils import timezone

from intentguard.accounts.models import User
from intentguard.catalog.models import Product
from intentguard.catalog.services import create_product
from intentguard.communications.services import IngestRequest, ingest
from intentguard.decisions.services import process_communication
from intentguard.orgs.models import Membership
from intentguard.orgs.services import create_organization

pytestmark = pytest.mark.django_db


def _score(owner: Membership, text: str, phone: str) -> None:
    comm = ingest(
        actor=owner, request=IngestRequest(text=text, product_code="gold-card", phone=phone)
    ).communication
    process_communication(comm.pk)


def test_dashboard_reads_current_decisions_and_activity(
    owner_client: Client, owner: Membership, product: Product
) -> None:
    _score(owner, "Customer: Yes, I'm very interested! Please sign me up today.", "9000000001")
    _score(owner, "Customer: Please put me on your do not call list.", "9000000002")
    _score(owner, "Agent: can you hear me? Customer: Yes.", "9000000003")
    # the first customer calls again and changes their mind: only the latest version counts
    _score(owner, "Customer: No thanks, I'm not interested. Stop calling me.", "9000000001")
    pending = ingest(
        actor=owner,
        request=IngestRequest(
            text="Customer: still queued", product_code="gold-card", phone="9000000004"
        ),
    )

    data = owner_client.get("/api/v1/dashboard/summary").json()["data"]
    assert data["customers_decided"] == 3
    assert (data["interested"], data["not_interested"], data["needs_review"]) == (0, 2, 1)
    # "do not call list" and "stop calling me" are both explicit opt-outs
    assert data["opt_outs"] == 2 and data["average_score"] is not None
    assert (data["communications_total"], data["communications_scored"]) == (5, 4)
    assert data["communications_pending"] == 1 and pending.created

    activity = owner_client.get("/api/v1/dashboard/activity?days=3").json()["data"]
    assert len(activity) == 3 and activity[-1]["communications"] == 5
    assert activity[-1]["average_score"] is not None and activity[0]["communications"] == 0

    buckets = owner_client.get("/api/v1/dashboard/score-distribution").json()["data"]
    assert [b["low"] for b in buckets] == [0.0, 0.2, 0.4, 0.6, 0.8]
    assert sum(b["count"] for b in buckets) == 4

    results = owner_client.get("/api/v1/dashboard/results").json()["data"]
    rows = {r["customer"]["mid"]: r for r in results["items"]}
    assert set(rows) == {"MID-000001", "MID-000002", "MID-000003"}
    assert rows["MID-000001"]["version"] == 2 and rows["MID-000001"]["to_stop"] is True
    latest = rows["MID-000001"]
    assert latest["source"] == "engine" and latest["author_display"] == "Engine"
    # Version 2 names version 1: from 4.7 every engine version names the one it
    # supersedes (ADR-0035).
    assert latest["supersedes_id"] is not None and latest["policy_version"] == 1
    assert latest["window_start"] is None and latest["window_end"] is None
    assert rows["MID-000003"]["status"] == "REQUIRES_REVIEW"
    assert rows["MID-000002"]["communication_id"] is not None
    # every product has a "Default" campaign, so a row names its product too
    assert rows["MID-000001"]["campaign"]["name"] == "Default"
    assert rows["MID-000001"]["campaign"]["product_name"] == product.name

    campaign_id = results["items"][0]["campaign_id"]
    scoped = owner_client.get(f"/api/v1/dashboard/summary?campaign_id={campaign_id}").json()["data"]
    assert scoped["customers_decided"] == 3
    other_product = create_product(actor=owner, code="silver", name="Silver")
    other_campaign = other_product.campaigns.get(is_default=True)
    empty = owner_client.get(f"/api/v1/dashboard/summary?campaign_id={other_campaign.pk}").json()
    assert empty["data"]["customers_decided"] == 0


def test_activity_counts_calls_on_their_date_of_call(
    owner_client: Client, owner: Membership, product: Product
) -> None:
    today = timezone.now().astimezone(UTC).date()
    two_days_ago = today - timedelta(days=2)
    # Received today, but the call happened two days ago: it belongs to that day.
    late = ingest(
        actor=owner,
        request=IngestRequest(
            text="Customer: Yes, sign me up.",
            product_code="gold-card",
            phone="9000000011",
            date_of_call=two_days_ago.isoformat(),
        ),
    ).communication
    process_communication(late.pk)
    _score(owner, "Customer: Not now, maybe later.", "9000000012")

    activity = owner_client.get("/api/v1/dashboard/activity?days=3").json()["data"]
    by_day = {d["day"]: d for d in activity}
    assert by_day[two_days_ago.isoformat()]["communications"] == 1
    assert by_day[two_days_ago.isoformat()]["average_score"] is not None
    assert by_day[today.isoformat()]["communications"] == 1


def test_dashboard_is_scoped_to_the_organization(
    owner_client: Client, owner: Membership, product: Product
) -> None:
    _score(owner, "Customer: Yes, send me the details", "9000000005")
    outsider = User.objects.create_user(email="other@example.com", password="x" * 12)
    create_organization(name="Other", slug="other", owner=outsider)
    client = Client()
    client.force_login(outsider)
    data = client.get("/api/v1/dashboard/summary").json()["data"]
    assert data["customers_decided"] == 0 and data["communications_total"] == 0
    assert client.get("/api/v1/dashboard/results").json()["data"]["items"] == []
    assert owner_client.get("/api/v1/dashboard/summary").json()["data"]["customers_decided"] == 1

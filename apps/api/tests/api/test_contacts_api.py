"""The contact attempt endpoints (ADR-0020): the report, the lists, the refusals, who
may write, the rate limit, and the conflict link."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from django.core.cache import caches
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings

from intentguard.accounts.models import User
from intentguard.catalog.models import Product
from intentguard.contacts.models import ContactAttempt
from intentguard.core.tabular import MAX_BYTES, MAX_ROWS
from intentguard.customers.services import resolve_customer
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import issue_api_key
from support.contacts import as_csv, as_json_body, at, row

pytestmark = pytest.mark.django_db

JSON = "application/json"
URL = "/api/v1/contact-attempts"


def _post(client: Client, rows: list[dict[str, object]]) -> Any:
    return client.post(URL, as_json_body(rows), JSON)


def _upload(client: Client, data: bytes, filename: str = "attempts.csv") -> Any:
    return client.post(f"{URL}/import", {"file": SimpleUploadedFile(filename, data)})


def _client_for(org: Organization, email: str, role: str) -> Client:
    user = User.objects.create_user(email=email, password="correct-horse-battery-staple")
    Membership.objects.create(org=org, user=user, role=role)
    client = Client()
    client.force_login(user)
    return client


def test_the_report_the_list_the_detail_and_the_filters(
    owner_client: Client, owner: Membership, product: Product
) -> None:
    known = resolve_customer(actor=owner, phone="+91 98765 40000", full_name="Asha").customer
    rows = [
        row("api-1", phone="+91 98765 40001", outcome="connected", duration_seconds="75"),
        row("api-2", mid=known.mid, occurred_at=at(1), channel="SMS", agent_ref="agent-7"),
        row("api-3", phone="+91 98765 40001", outcome="busy", occurred_at=at(2)),
    ]

    res = _post(owner_client, rows)

    assert res.status_code == 200, res.json()
    report = res.json()["data"]
    assert (report["total"], report["created"], report["results_truncated"]) == (3, 3, False)
    assert [r["row"] for r in report["results"]] == [1, 2, 3]
    assert {r["status"] for r in report["results"]} == {"created"}
    assert report["results"][1]["customer_mid"] == known.mid
    first_id = report["results"][0]["attempt_id"]
    assert uuid.UUID(first_id) and uuid.UUID(report["import_id"])

    listed = owner_client.get(URL).json()["data"]
    assert [a["event_id"] for a in listed["items"]] == ["api-3", "api-2", "api-1"]  # newest first
    newest = listed["items"][0]
    assert newest["customer"]["mid"] == report["results"][0]["customer_mid"]
    assert newest["campaign"]["product_name"] == "Gold Card" and newest["successful"] is False
    assert listed["next_cursor"] is None
    by_customer = owner_client.get(URL, {"customer": known.mid}).json()["data"]["items"]
    assert [a["event_id"] for a in by_customer] == ["api-2"]
    assert by_customer[0]["channel"] == "sms" and by_customer[0]["agent_ref"] == "agent-7"
    connected = owner_client.get(URL, {"outcome": "connected"}).json()["data"]["items"]
    assert [a["event_id"] for a in connected] == ["api-1"]
    assert connected[0]["successful"] is True and connected[0]["duration_seconds"] == 75
    detail = owner_client.get(f"{URL}/{first_id}").json()["data"]
    assert (detail["event_id"], detail["source"], detail["import_id"]) == (
        "api-1",
        "api",
        report["import_id"],
    )
    assert owner_client.get(f"{URL}/{uuid.uuid4()}").status_code == 404
    page = owner_client.get(URL, {"limit": 2}).json()["data"]
    rest = owner_client.get(URL, {"limit": 2, "cursor": page["next_cursor"]}).json()["data"]
    assert [a["event_id"] for a in rest["items"]] == ["api-1"]


def test_a_file_import_reports_the_rows_that_need_attention(
    owner_client: Client, product: Product
) -> None:
    rows = [
        row("f-1", phone="+91 98765 40001"),
        row("f-2", phone="+91 98765 40002", outcome="maybe"),
        row("f-3", phone="+91 98765 40003", product_code="none"),
    ]

    res = _upload(owner_client, as_csv(rows))

    assert res.status_code == 200, res.json()
    report = res.json()["data"]
    assert (report["created"], report["rejected"], report["duplicates"]) == (1, 2, 0)
    assert [(r["row"], r["status"]) for r in report["results"]] == [
        (3, "rejected"),
        (4, "rejected"),
    ]
    assert report["results"][0]["problems"] == [{"field": "outcome", "message": _OUTCOME_RULE}]
    assert ContactAttempt.objects.get().source == "import"
    again = _upload(owner_client, as_csv(rows[:1]), "attempts.jsonl")  # a CSV named .jsonl
    assert again.status_code == 422


_OUTCOME_RULE = (
    "must be one of connected, no_answer, busy, declined, voicemail, unreachable, wrong_number"
)


@pytest.mark.parametrize(
    ("filename", "data", "message"),
    [
        ("attempts.txt", b"event_id\n", "Upload a .csv or .jsonl file"),
        ("attempts.csv", b"event_id,phone\n", "Missing column(s): "),
        ("attempts.csv", b"x" * (MAX_BYTES + 1), "exceeds 10 MiB"),
    ],
)
def test_a_file_that_cannot_be_read_is_refused(
    owner_client: Client, product: Product, filename: str, data: bytes, message: str
) -> None:
    res = _upload(owner_client, data, filename)

    assert res.status_code == 422, res.content
    assert message in res.json()["error"]["detail"]
    assert not ContactAttempt.objects.exists()


def test_too_many_rows_or_records_are_refused(owner_client: Client, product: Product) -> None:
    too_many_rows = as_csv([row(f"r-{i}", phone="+91 98765 40001") for i in range(MAX_ROWS + 1)])
    assert _upload(owner_client, too_many_rows).status_code == 422
    too_many_records = _post(
        owner_client, [row(f"j-{i}", phone="+91 98765 40001") for i in range(1001)]
    )
    assert too_many_records.status_code == 422
    nothing = owner_client.post(URL, {"attempts": []}, JSON)
    assert nothing.status_code == 422
    wrong_type = owner_client.post(URL, {"attempts": [{"event_id": 5}]}, JSON)
    assert wrong_type.status_code == 422
    assert not ContactAttempt.objects.exists()


@pytest.mark.parametrize(
    ("role", "status"),
    [("owner", 200), ("admin", 200), ("analyst", 200), ("reviewer", 403), ("researcher", 403)],
)
def test_who_may_record_attempts(
    owner: Membership, org: Organization, product: Product, role: str, status: int
) -> None:
    client = Client()
    if role == "owner":
        client.force_login(owner.user)
    else:
        client = _client_for(org, f"{role}@example.com", role)

    assert _post(client, [row("p-1", phone="+91 98765 40001")]).status_code == status
    assert _upload(client, as_csv([row("p-2", phone="+91 98765 40001")])).status_code == status
    assert client.get(URL).status_code == 200  # any member reads


def test_keys_record_attempts_within_their_scopes(org: Organization, product: Product) -> None:
    ingest_key = issue_api_key(org=org, name="dialer", scopes=[], created_by=None).secret
    view_key = issue_api_key(org=org, name="bi", scopes=["org.view"], created_by=None).secret
    dialer = Client(HTTP_AUTHORIZATION=f"Bearer {ingest_key}")
    viewer = Client(HTTP_AUTHORIZATION=f"Bearer {view_key}")

    recorded = _post(dialer, [row("k-1", phone="+91 98765 40001")])

    assert recorded.status_code == 200, recorded.json()
    assert ContactAttempt.objects.get().source == "api"
    assert _post(viewer, [row("k-2", phone="+91 98765 40002")]).status_code == 403
    assert viewer.get(URL).status_code == 200
    assert dialer.get(f"{URL}/summary", {"customer": "MID-000001"}).status_code == 200


@override_settings(THROTTLE_RATES={"read": "2/min", "write": "2/min", "export": "2/min"})
def test_a_caller_over_the_write_rate_gets_429(owner_client: Client, product: Product) -> None:
    caches["throttle"].clear()
    try:
        assert _post(owner_client, [row("t-1", phone="+91 98765 40001")]).status_code == 200
        assert _post(owner_client, [row("t-2", phone="+91 98765 40001")]).status_code == 200

        refused = _post(owner_client, [row("t-3", phone="+91 98765 40001")])
    finally:
        caches["throttle"].clear()

    assert refused.status_code == 429
    assert refused.json()["error"]["code"] == "rate_limited"
    assert int(refused["Retry-After"]) >= 1
    assert ContactAttempt.objects.count() == 2


def test_an_identity_conflict_in_a_batch_links_to_the_conflict(
    owner_client: Client, owner: Membership, product: Product
) -> None:
    resolve_customer(actor=owner, phone="+91 98765 40000")
    resolve_customer(actor=owner, email="b@example.com")

    res = _post(owner_client, [row("c-1", phone="+91 98765 40000", email="b@example.com")])

    [result] = res.json()["data"]["results"]
    assert result["status"] == "identity_conflict" and result["attempt_id"] is None
    conflict = owner_client.get(f"/api/v1/identity-conflicts/{result['conflict_id']}").json()[
        "data"
    ]
    assert conflict["source"] == "contact_attempt" and conflict["status"] == "open"
    # The customer form meets the same conflict: the 409 points at it.
    refused = owner_client.post(
        "/api/v1/customers", {"phone": "+91 98765 40000", "email": "b@example.com"}, JSON
    )
    assert refused.status_code == 409
    assert (
        refused.json()["error"]["instance"] == f"/api/v1/identity-conflicts/{result['conflict_id']}"
    )


def test_a_caller_without_the_permission_is_refused_before_the_file_is_read(
    org: Organization, product: Product
) -> None:
    reviewer = _client_for(org, "reviewer@example.com", "reviewer")

    refused = _upload(reviewer, b"not,a,header\n", "attempts.csv")

    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "forbidden"


def test_json_times_are_text_and_ranges_are_rejected_per_record(
    owner_client: Client, product: Product
) -> None:
    """A number is not an instant (an epoch guess would invent dates), and a duration
    out of range rejects its record, not the request."""
    body = as_json_body([row("j-1", phone="+91 98765 40071"), row("j-2", phone="+91 98765 40071")])
    body["attempts"][0]["occurred_at"] = 1700000000
    assert owner_client.post(URL, body, JSON).status_code == 422
    body["attempts"][0]["occurred_at"] = "1700000000"
    body["attempts"][1]["duration_seconds"] = 90_000

    res = owner_client.post(URL, body, JSON)

    assert res.status_code == 200, res.json()
    results = res.json()["data"]["results"]
    assert [r["status"] for r in results] == ["rejected", "rejected"]
    assert results[0]["problems"][0]["field"] == "occurred_at"
    assert results[1]["problems"][0]["field"] == "duration_seconds"

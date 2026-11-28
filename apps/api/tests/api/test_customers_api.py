import json
import re
import uuid
from typing import TYPE_CHECKING

import pytest
from django.test import Client

from intentguard.accounts.models import User
from intentguard.customers import selectors as customer_selectors
from intentguard.customers.models import Customer, CustomerIdentifier
from intentguard.domain.identity import phone_digits
from intentguard.orgs.models import Membership, Organization, Role

if TYPE_CHECKING:
    from conftest import RenderedLogs

pytestmark = pytest.mark.django_db
JSON = "application/json"


def test_resolve_create_get_search_and_update(owner_client: Client) -> None:
    res = owner_client.post(
        "/api/v1/customers",
        {"phone": "+91 98765 43210", "email": "a@example.com", "full_name": "Asha"},
        content_type=JSON,
    )
    assert res.status_code == 201, res.json()
    body = res.json()["data"]
    assert body["status"] == "new" and body["customer"]["mid"] == "MID-000001"
    assert {i["kind"] for i in body["customer"]["identifiers"]} == {"phone", "email"}

    # Matching is exact on the normalized digits, so the same number in another layout matches.
    res = owner_client.post("/api/v1/customers", {"phone": "+91-98765-43210"}, content_type=JSON)
    assert res.status_code == 200 and res.json()["data"]["status"] == "matched"

    detail = owner_client.get("/api/v1/customers/MID-000001").json()["data"]
    assert detail["full_name"] == "Asha" and detail["merged_into_mid"] is None
    assert owner_client.get("/api/v1/customers/MID-999999").status_code == 404

    for q in ("asha", "MID-0000", "98765", "a@example.com"):
        items = owner_client.get(f"/api/v1/customers?q={q}").json()["data"]["items"]
        assert [c["mid"] for c in items] == ["MID-000001"], q
    assert owner_client.get("/api/v1/customers?q=zzz").json()["data"]["items"] == []

    res = owner_client.patch(
        "/api/v1/customers/MID-000001", {"address": "Patna, Bihar"}, content_type=JSON
    )
    assert res.json()["data"]["address"] == "Patna, Bihar"
    res = owner_client.post(
        "/api/v1/customers/MID-000001/identifiers",
        {"kind": "email", "value": "b@example.com"},
        content_type=JSON,
    )
    assert res.status_code == 201 and len(res.json()["data"]["identifiers"]) == 3
    assert (
        owner_client.post(
            "/api/v1/customers/MID-000001/identifiers",
            {"kind": "fax", "value": "1"},
            content_type=JSON,
        ).status_code
        == 422
    )


@pytest.mark.parametrize(
    ("kind", "value"),
    [("phone", "+91 98765 43210 77777 88"), ("email", "asha.canary@@example.org")],
    ids=["phone", "email"],
)
def test_an_invalid_identifier_is_refused_without_echoing_it(
    owner_client: Client, kind: str, value: str
) -> None:
    owner_client.post("/api/v1/customers", {"phone": "+91 91234 56789"}, content_type=JSON)
    res = owner_client.post(
        "/api/v1/customers/MID-000001/identifiers",
        {"kind": kind, "value": value},
        content_type=JSON,
    )
    assert res.status_code == 422, res.json()
    body = res.json()
    body["meta"].pop("request_id", None)  # random hex, unrelated to what was submitted
    rendered = json.dumps(body)
    parts = {value, phone_digits(value), *re.findall(r"[^\W_]{4,}", value)} - {""}
    assert [part for part in sorted(parts) if part in rendered] == []
    problem = body["error"]
    assert problem["code"] == "invalid_input" and kind in problem["detail"]
    assert [f["field"] for f in problem["fields"]] == ["value"]


def test_an_identifier_stored_after_the_lookup_is_the_same_409_not_a_500(
    owner_client: Client, monkeypatch: pytest.MonkeyPatch, rendered_logs: RenderedLogs
) -> None:
    owner_client.post("/api/v1/customers", {"phone": "+91 91234 56789"}, content_type=JSON)
    owner_client.post("/api/v1/customers", {"email": "b@example.com"}, content_type=JSON)
    path = "/api/v1/customers/MID-000002/identifiers"
    body = {"kind": "phone", "value": "9123456789"}  # MID-000001's phone
    held = owner_client.post(path, body, content_type=JSON)
    real = customer_selectors.owner_of_identifier
    looked: list[str] = []

    def stale_once(org: Organization, kind: str, value_normalized: str) -> Customer | None:
        """Misses once, like a lookup made just before another request stored the phone."""
        looked.append(kind)
        return None if len(looked) == 1 else real(org, kind, value_normalized)

    monkeypatch.setattr(customer_selectors, "owner_of_identifier", stale_once)
    raced_id = "req-identifier-race"
    raced = owner_client.post(path, body, content_type=JSON, headers={"X-Request-ID": raced_id})

    assert (held.status_code, raced.status_code) == (409, 409), raced.json()
    assert raced.json()["error"] == held.json()["error"]
    assert raced.json()["error"]["detail"] == "That phone already belongs to MID-000001"
    assert "9123456789" not in json.dumps(raced.json())
    # The raced request's own line was captured, so the logs searched next are its logs.
    finished = [
        (event["request"], event["code"])
        for event in rendered_logs.named("request_finished")
        if event.get("request_id") == raced_id
    ]
    assert finished == [(f"POST {path}", 409)]
    assert "9123456789" not in rendered_logs.text  # the violation's DETAIL quotes it
    assert len(looked) == 2


def test_an_identifier_added_after_a_removed_one_takes_its_position(
    owner_client: Client,
) -> None:
    """Staff once removed identifiers in the admin, leaving gaps: the next phone takes
    the lowest free position, not one still taken (a 500 on the position constraint)."""
    path = "/api/v1/customers/MID-000001/identifiers"
    owner_client.post("/api/v1/customers", {"phone": "+91 90000 00001"}, content_type=JSON)
    for phone in ("+91 90000 00002", "+91 90000 00003"):
        res = owner_client.post(path, {"kind": "phone", "value": phone}, content_type=JSON)
        assert res.status_code == 201, res.json()
    CustomerIdentifier.objects.filter(customer__mid="MID-000001", position=2).delete()

    res = owner_client.post(path, {"kind": "phone", "value": "+91 90000 00009"}, content_type=JSON)

    assert res.status_code == 201, res.json()
    phones = [(i["position"], i["normalized"]) for i in res.json()["data"]["identifiers"]]
    assert phones == [(1, "+919000000001"), (2, "+919000000009"), (3, "+919000000003")]


def test_conflict_returns_409_and_is_listed(owner_client: Client) -> None:
    owner_client.post("/api/v1/customers", {"phone": "1111111111"}, content_type=JSON)
    owner_client.post("/api/v1/customers", {"email": "b@example.com"}, content_type=JSON)
    res = owner_client.post(
        "/api/v1/customers", {"phone": "1111111111", "email": "b@example.com"}, content_type=JSON
    )
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "identity_conflict"
    conflicts = owner_client.get("/api/v1/identity-conflicts").json()["data"]
    assert len(conflicts) == 1 and sorted(conflicts[0]["candidate_mids"]) == [
        "MID-000001",
        "MID-000002",
    ]
    # The 409 points at the conflict it recorded (RFC 9457 `instance`), which has a page.
    instance = res.json()["error"]["instance"]
    assert instance == f"/api/v1/identity-conflicts/{conflicts[0]['id']}"
    detail = owner_client.get(instance).json()["data"]
    assert detail["id"] == conflicts[0]["id"] and detail["source"] == "customer_form"
    assert detail["status"] == "open" and sorted(detail["candidate_mids"]) == [
        "MID-000001",
        "MID-000002",
    ]
    assert owner_client.get(f"/api/v1/identity-conflicts/{uuid.uuid4()}").status_code == 404


def test_pagination_cursor(owner_client: Client) -> None:
    for n in range(5):
        owner_client.post("/api/v1/customers", {"phone": f"30000000{n:02d}"}, content_type=JSON)
    first = owner_client.get("/api/v1/customers?limit=2").json()["data"]
    assert len(first["items"]) == 2 and first["next_cursor"]
    second = owner_client.get(f"/api/v1/customers?limit=2&cursor={first['next_cursor']}").json()[
        "data"
    ]
    assert len(second["items"]) == 2 and {c["mid"] for c in second["items"]}.isdisjoint(
        {c["mid"] for c in first["items"]}
    )
    assert owner_client.get("/api/v1/customers?cursor=garbage").status_code == 422


def test_reviewer_cannot_create_customers(client: Client, org: Organization) -> None:

    reviewer = User.objects.create_user(email="rev@example.com", password="x" * 12)
    Membership.objects.create(org=org, user=reviewer, role=Role.REVIEWER)
    client.force_login(reviewer)
    assert client.get("/api/v1/customers").status_code == 200
    assert (
        client.post("/api/v1/customers", {"phone": "4000000000"}, content_type=JSON).status_code
        == 403
    )

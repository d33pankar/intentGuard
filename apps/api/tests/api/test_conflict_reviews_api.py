"""The conflict queue, conflict verdicts and the merge through the API (ADR-0022):
shapes, refusals, who may do what, and that keys never merge."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from django.test import Client

from intentguard.accounts.models import User
from intentguard.catalog.models import Product
from intentguard.customers.models import IdentityConflict
from intentguard.customers.services import IdentityConflictError, resolve_customer
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import issue_api_key

pytestmark = pytest.mark.django_db

JSON = "application/json"
PHONE_A, EMAIL_A = "+91 90000 00001", "a@example.com"
PHONE_B, EMAIL_B = "+91 90000 00002", "b@example.com"


def _pair(owner: Membership) -> tuple[str, str, IdentityConflict]:
    a = resolve_customer(actor=owner, phone=PHONE_A, email=EMAIL_A, full_name="Asha").customer
    b = resolve_customer(actor=owner, phone=PHONE_B, email=EMAIL_B, full_name="Asha V").customer
    with pytest.raises(IdentityConflictError) as refused:
        resolve_customer(actor=owner, phone=PHONE_A, email=EMAIL_B)
    return a.mid, b.mid, refused.value.conflict


def _client_for(org: Organization, email: str, role: str) -> Client:
    user = User.objects.create_user(email=email, password="correct-horse-battery-staple")
    Membership.objects.create(org=org, user=user, role=role)
    client = Client()
    client.force_login(user)
    return client


def _resolve(client: Client, conflict_id: uuid.UUID, **body: Any) -> Any:
    return client.post(
        "/api/v1/reviews", {"kind": "conflict", "conflict_id": str(conflict_id), **body}, JSON
    )


def _merge(client: Client, survivor: str, merged: str, conflict_id: uuid.UUID) -> Any:
    return client.post(
        f"/api/v1/customers/{survivor}/merge",
        {"merged_mid": merged, "conflict_id": str(conflict_id), "note": "Same person"},
        JSON,
    )


def test_the_conflict_journey_through_the_api(
    owner_client: Client, owner: Membership, product: Product
) -> None:
    a_mid, b_mid, conflict = _pair(owner)

    queue = owner_client.get("/api/v1/reviews/queue/conflicts").json()["data"]
    [item] = queue["items"]
    assert item["conflict"]["id"] == str(conflict.pk) and item["assignment"] is None
    assert sorted(item["conflict"]["candidate_mids"]) == [a_mid, b_mid]
    candidates = {c["mid"]: c for c in item["conflict"]["candidates"]}
    assert {(i["kind"], i["normalized"]) for i in candidates[a_mid]["identifiers"]} == {
        ("phone", "+919000000001"),
        ("email", EMAIL_A),
    }
    assert candidates[b_mid]["full_name"] == "Asha V" and item["overdue"] is False
    summary = owner_client.get("/api/v1/reviews/summary").json()["data"]
    assert (summary["conflicts_open"], summary["conflicts_unassigned"]) == (1, 1)

    assigned = owner_client.put(
        "/api/v1/reviews/assignments",
        {"subject_kind": "conflict", "conflict_id": str(conflict.pk)},
        JSON,
    )
    assert assigned.status_code == 200 and assigned.json()["data"]["conflict_id"] == str(
        conflict.pk
    )
    assert owner_client.get("/api/v1/reviews/summary").json()["data"]["conflicts_mine"] == 1
    mine = owner_client.get("/api/v1/reviews/queue/conflicts?assignee=me").json()["data"]
    assert [i["conflict"]["id"] for i in mine["items"]] == [str(conflict.pk)]
    assert owner_client.get("/api/v1/reviews/queue/conflicts?q=Asha V").json()["data"]["items"]

    resolved = _resolve(owner_client, conflict.pk, verdict="same_customer", survivor_mid=a_mid)
    assert resolved.status_code == 201, resolved.json()
    review = resolved.json()["data"]
    assert (review["kind"], review["verdict"], review["survivor_mid"], review["decision_id"]) == (
        "conflict",
        "same_customer",
        a_mid,
        None,
    )
    assert owner_client.get("/api/v1/reviews/queue/conflicts").json()["data"]["items"] == []
    detail = owner_client.get(f"/api/v1/identity-conflicts/{conflict.pk}").json()["data"]
    assert (detail["status"], detail["verdict"], detail["survivor_mid"]) == (
        "resolved",
        "same_customer",
        a_mid,
    )
    assert detail["resolved_at"] is not None
    again = _resolve(owner_client, conflict.pk, verdict="not_actionable")
    assert (again.status_code, again.json()["error"]["code"]) == (409, "conflict_already_resolved")
    listed = owner_client.get("/api/v1/reviews?kind=conflict").json()["data"]["items"]
    assert [r["id"] for r in listed] == [review["id"]]

    merged = _merge(owner_client, a_mid, b_mid, conflict.pk)
    assert merged.status_code == 200, merged.json()
    survivor = merged.json()["data"]
    assert survivor["mid"] == a_mid and survivor["merged_mids"] == [b_mid]
    gone = owner_client.get(f"/api/v1/customers/{b_mid}").json()["data"]
    assert gone["merged_into_mid"] == a_mid and gone["merged_mids"] == []
    assert [c["mid"] for c in owner_client.get("/api/v1/customers").json()["data"]["items"]] == [
        a_mid
    ]
    twice = _merge(owner_client, a_mid, b_mid, conflict.pk)
    assert (twice.status_code, twice.json()["error"]["code"]) == (409, "already_merged")


def test_incomplete_requests_are_refused(owner_client: Client, owner: Membership) -> None:
    a_mid, b_mid, conflict = _pair(owner)

    no_conflict = owner_client.post(
        "/api/v1/reviews", {"kind": "conflict", "verdict": "not_actionable"}, JSON
    )
    no_survivor = _resolve(owner_client, conflict.pk, verdict="same_customer")
    stranger = _resolve(
        owner_client, conflict.pk, verdict="same_customer", survivor_mid="MID-000099"
    )
    named = _resolve(owner_client, conflict.pk, verdict="different_customers", survivor_mid=a_mid)
    no_decision = owner_client.post(
        "/api/v1/reviews", {"kind": "decide", "verdict": "interested", "label": "INTERESTED"}, JSON
    )
    assign_nothing = owner_client.put(
        "/api/v1/reviews/assignments", {"subject_kind": "conflict"}, JSON
    )
    unresolved = _merge(owner_client, a_mid, b_mid, conflict.pk)

    for response in (no_conflict, no_survivor, stranger, named, no_decision, assign_nothing):
        assert response.status_code == 422, response.json()
    assert [f["field"] for f in no_survivor.json()["error"]["fields"]] == ["survivor_mid"]
    assert (unresolved.status_code, unresolved.json()["error"]["code"]) == (
        409,
        "conflict_not_resolved",
    )
    assert IdentityConflict.objects.get().status == "open"


@pytest.mark.parametrize(
    ("role", "resolve_status", "merge_status"),
    [
        ("owner", 201, 200),
        ("admin", 201, 200),
        ("reviewer", 201, 403),
        ("analyst", 403, 403),
        ("researcher", 403, 403),
    ],
)
def test_who_may_resolve_and_who_may_merge(
    owner: Membership,
    org: Organization,
    product: Product,
    *,
    role: str,
    resolve_status: int,
    merge_status: int,
) -> None:
    a_mid, b_mid, conflict = _pair(owner)
    if role == "owner":
        client = Client()
        client.force_login(owner.user)
    else:
        client = _client_for(org, f"{role}@example.com", role)

    resolved = _resolve(client, conflict.pk, verdict="same_customer", survivor_mid=a_mid)
    assert resolved.status_code == resolve_status, resolved.json()
    if resolve_status != 201:  # let an owner resolve, so the merge rule is what refuses
        owner_client = Client()
        owner_client.force_login(owner.user)
        assert (
            _resolve(
                owner_client, conflict.pk, verdict="same_customer", survivor_mid=a_mid
            ).status_code
            == 201
        )

    merged = _merge(client, a_mid, b_mid, conflict.pk)

    assert merged.status_code == merge_status, merged.json()
    assert client.get("/api/v1/reviews/queue/conflicts").status_code == 200  # any member reads


def test_api_keys_never_merge_or_resolve(owner: Membership, product: Product) -> None:
    a_mid, b_mid, conflict = _pair(owner)
    secret = issue_api_key(org=owner.org, name="crm", scopes=[], created_by=None).secret
    key_client = Client(HTTP_AUTHORIZATION=f"Bearer {secret}")

    assert _resolve(key_client, conflict.pk, verdict="not_actionable").status_code == 401
    assert _merge(key_client, a_mid, b_mid, conflict.pk).status_code == 401
    assert key_client.get("/api/v1/reviews/queue/conflicts").status_code == 401
    assert key_client.get(f"/api/v1/identity-conflicts/{conflict.pk}").status_code == 200


def test_conflict_assignments_are_removed_and_the_queue_pages_and_filters(
    owner_client: Client, owner: Membership, product: Product
) -> None:
    _, _, first = _pair(owner)
    resolve_customer(actor=owner, phone="+91 90000 00003", email="c@example.com")
    with pytest.raises(IdentityConflictError) as refused:
        resolve_customer(actor=owner, phone=PHONE_B, email="c@example.com")
    second = refused.value.conflict
    assigned = owner_client.put(
        "/api/v1/reviews/assignments",
        {"subject_kind": "conflict", "conflict_id": str(first.pk)},
        JSON,
    ).json()["data"]

    gone = owner_client.delete(f"/api/v1/reviews/assignments/{assigned['id']}")
    page = owner_client.get("/api/v1/reviews/queue/conflicts", {"limit": 1}).json()["data"]
    rest = owner_client.get(
        "/api/v1/reviews/queue/conflicts", {"limit": 1, "cursor": page["next_cursor"]}
    ).json()["data"]
    none_overdue = owner_client.get("/api/v1/reviews/queue/conflicts", {"overdue": "true"})
    all_fresh = owner_client.get("/api/v1/reviews/queue/conflicts", {"overdue": "false"})

    assert gone.status_code == 204
    assert owner_client.get("/api/v1/reviews/summary").json()["data"]["conflicts_unassigned"] == 2
    assert [i["conflict"]["id"] for i in page["items"] + rest["items"]] == [
        str(first.pk),
        str(second.pk),
    ]  # oldest first
    assert rest["next_cursor"] is None
    assert none_overdue.json()["data"]["items"] == []
    assert len(all_fresh.json()["data"]["items"]) == 2

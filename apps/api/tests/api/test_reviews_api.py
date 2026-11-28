"""The review endpoints (ADR-0019): the queue and its summary, assignments, verdicts,
the review history, labelled examples; who may call them; and the invariant that
every review and override has exactly one audit row, over random sequences."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from django.db import connection, transaction
from django.test import Client
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from intentguard.accounts.models import User
from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.communications.models import Communication
from intentguard.communications.services import IngestRequest, ingest
from intentguard.customers.services import IdentityConflictError, resolve_customer
from intentguard.datasets.models import LabeledExample
from intentguard.decisions.models import Decision
from intentguard.decisions.services import process_communication
from intentguard.orgs.models import Membership, Organization, Role
from intentguard.orgs.services import create_api_key
from intentguard.reviews.models import Review, ReviewAssignment

pytestmark = pytest.mark.django_db

JSON = "application/json"
BARE = "Agent: Can you hear me? Customer: Yes."
INTERESTED = "Customer: Yes, I'm very interested! Please sign me up today."
REASON = "The customer called back and asked us to stop."
DECIDE = {"kind": "decide", "verdict": "not_interested", "label": "DISENGAGED", "note": "bare"}
HUMAN_ACTIONS = (
    "review.recorded",
    "decision.overridden",
    "identity_conflict.resolved",
    "conflict",
)


def _score(owner: Membership, text: str, phone: str) -> tuple[Communication, Decision]:
    communication = ingest(
        actor=owner, request=IngestRequest(text=text, product_code="gold-card", phone=phone)
    ).communication
    outcome = process_communication(communication.pk)
    assert outcome.decision is not None
    return communication, outcome.decision


def _client_for(org: Organization, email: str, role: str) -> Client:
    user = User.objects.create_user(email=email, password="correct-horse-battery-staple")
    Membership.objects.create(org=org, user=user, role=role)
    client = Client()
    client.force_login(user)
    return client


def _review(client: Client, decision_id: uuid.UUID, **body: Any) -> Any:
    return client.post("/api/v1/reviews", {"decision_id": str(decision_id), **body}, JSON)


def test_the_reviewer_journey_through_the_api(
    owner_client: Client, owner: Membership, org: Organization, product: Product
) -> None:
    communication, reviewed = _score(owner, BARE, "9000000001")
    reviewer_client = _client_for(org, "reviewer@example.com", Role.REVIEWER)

    queue = reviewer_client.get("/api/v1/reviews/queue/decisions").json()["data"]
    (item,) = queue["items"]
    assert item["decision"]["id"] == str(reviewed.pk) and item["decision"]["version"] == 1
    assert item["decision"]["customer"]["mid"] == reviewed.customer.mid
    assert item["campaign"]["product_name"] == product.name
    assert item["communication_id"] == str(communication.pk)
    assert item["assessment"]["guard"] == "bare_reply" and item["assignment"] is None
    assert item["overdue"] is False and item["due_at"] > item["entered_at"]
    summary = reviewer_client.get("/api/v1/reviews/summary").json()["data"]
    assert summary == {
        "open": 1,
        "unassigned": 1,
        "mine": 0,
        "overdue": 0,
        "conflicts_open": 0,
        "conflicts_unassigned": 0,
        "conflicts_mine": 0,
        "conflicts_overdue": 0,
    }

    assigned = reviewer_client.put(
        "/api/v1/reviews/assignments", {"decision_id": str(reviewed.pk)}, JSON
    )
    assert assigned.status_code == 200, assigned.json()
    assignment = assigned.json()["data"]
    assert assignment["assignee_display"] == "reviewer@example.com"
    mine = reviewer_client.get("/api/v1/reviews/queue/decisions?assignee=me").json()["data"]
    assert [i["decision"]["id"] for i in mine["items"]] == [str(reviewed.pk)]
    assert mine["items"][0]["assignment"]["id"] == assignment["id"]
    assert reviewer_client.get("/api/v1/reviews/summary").json()["data"]["mine"] == 1
    unassigned = reviewer_client.delete(f"/api/v1/reviews/assignments/{assignment['id']}")
    assert unassigned.status_code == 204
    assert reviewer_client.get("/api/v1/reviews/summary").json()["data"]["unassigned"] == 1

    decided = _review(reviewer_client, reviewed.pk, **DECIDE)
    assert decided.status_code == 201, decided.json()
    review = decided.json()["data"]
    assert (review["kind"], review["verdict"], review["label"], review["note"]) == (
        "decide",
        "not_interested",
        "DISENGAGED",
        "bare",
    )
    assert review["reviewer_display"] == "reviewer@example.com" and review["reviewer_role"] == (
        "reviewer"
    )
    resulting = review["resulting_decision"]
    assert (resulting["version"], resulting["source"], resulting["supersedes_id"]) == (
        2,
        "review",
        str(reviewed.pk),
    )
    assert resulting["author_display"] == "reviewer@example.com"
    assert review["labeled_example_id"] is not None
    assert reviewer_client.get("/api/v1/reviews/queue/decisions").json()["data"]["items"] == []
    assert reviewer_client.get("/api/v1/reviews/summary").json()["data"]["open"] == 0

    listed = reviewer_client.get(f"/api/v1/reviews?decision_id={reviewed.pk}").json()["data"]
    assert [r["id"] for r in listed["items"]] == [review["id"]]
    by_communication = reviewer_client.get(
        f"/api/v1/reviews?communication_id={communication.pk}"
    ).json()["data"]
    assert [r["id"] for r in by_communication["items"]] == [review["id"]]
    assert reviewer_client.get(f"/api/v1/reviews/{review['id']}").status_code == 200
    assert reviewer_client.get(f"/api/v1/reviews/{uuid.uuid4()}").status_code == 404
    got = owner_client.get(f"/api/v1/decisions/{resulting['id']}").json()["data"]
    assert got["source"] == "review" and got["author_display"] == "reviewer@example.com"

    # Deciding it again: superseded. Overriding the human version: fine.
    again = _review(reviewer_client, reviewed.pk, **DECIDE)
    assert again.status_code == 409 and again.json()["error"]["code"] == "decision_superseded"
    overridden = _review(
        owner_client,
        uuid.UUID(resulting["id"]),
        kind="override",
        verdict="interested",
        note=REASON,
    )
    assert overridden.status_code == 201, overridden.json()
    assert overridden.json()["data"]["resulting_decision"]["version"] == 3


def test_refusals_carry_their_codes(
    owner_client: Client, owner: Membership, product: Product
) -> None:
    _, reviewed = _score(owner, BARE, "9000000001")
    _, decided = _score(owner, INTERESTED, "9000000002")
    _, opted_out = _score(
        owner, "Agent: Hi! Customer: Please put me on your do not call list.", "9000000003"
    )

    def code(response: Any) -> tuple[int, str | None]:
        body = response.json()
        return response.status_code, (body["error"] or {}).get("code")

    assert code(_review(owner_client, reviewed.pk, kind="decide", verdict="interested")) == (
        422,
        "invalid_input",
    )
    assert code(
        _review(owner_client, decided.pk, kind="override", verdict="interested", note="short")
    ) == (422, "invalid_input")
    assert code(_review(owner_client, decided.pk, **DECIDE)) == (409, "not_in_review")
    assert code(
        _review(owner_client, decided.pk, kind="override", verdict="interested", note=REASON)
    ) == (409, "no_change")
    assert code(
        _review(owner_client, opted_out.pk, kind="override", verdict="interested", note=REASON)
    ) == (409, "opt_out_locked")
    assert code(_review(owner_client, uuid.uuid4(), **DECIDE)) == (404, "not_found")
    assigned_to_nobody = owner_client.put(
        "/api/v1/reviews/assignments",
        {"decision_id": str(reviewed.pk), "assignee_membership_id": str(uuid.uuid4())},
        JSON,
    )
    assert code(assigned_to_nobody) == (422, "invalid_input")
    assert Review.objects.count() == 0


@pytest.mark.parametrize(
    ("role", "status"),
    [("owner", 201), ("admin", 201), ("reviewer", 201), ("analyst", 403), ("researcher", 403)],
)
def test_who_may_review(
    owner: Membership, org: Organization, product: Product, role: str, status: int
) -> None:
    _, reviewed = _score(owner, BARE, "9000000001")
    if role == "owner":
        client = Client()
        client.force_login(owner.user)
    else:
        client = _client_for(org, f"{role}@example.com", role)

    assert _review(client, reviewed.pk, **DECIDE).status_code == status
    assert client.get("/api/v1/reviews/queue/decisions").status_code == 200  # any member reads


def test_api_keys_may_not_review(owner: Membership, product: Product) -> None:
    _, reviewed = _score(owner, BARE, "9000000001")
    secret = create_api_key(actor=owner, name="crm", scopes=[]).secret
    key_client = Client(HTTP_AUTHORIZATION=f"Bearer {secret}")

    assert _review(key_client, reviewed.pk, **DECIDE).status_code == 401
    assert key_client.get("/api/v1/reviews/queue/decisions").status_code == 401
    assert key_client.get("/api/v1/reviews/summary").status_code == 401
    assert key_client.get("/api/v1/reviews").status_code == 401
    assert key_client.get(f"/api/v1/reviews/{uuid.uuid4()}").status_code == 401
    assert (
        key_client.put(
            "/api/v1/reviews/assignments", {"decision_id": str(reviewed.pk)}, JSON
        ).status_code
        == 401
    )
    assert key_client.delete(f"/api/v1/reviews/assignments/{uuid.uuid4()}").status_code == 401
    assert key_client.get("/api/v1/labeled-examples").status_code == 401


def test_assignments_follow_the_same_permissions(
    owner_client: Client, owner: Membership, org: Organization, product: Product
) -> None:
    _, reviewed = _score(owner, BARE, "9000000001")
    analyst = _client_for(org, "analyst@example.com", Role.ANALYST)
    body = {"decision_id": str(reviewed.pk)}

    assert analyst.put("/api/v1/reviews/assignments", body, JSON).status_code == 403
    assigned = owner_client.put("/api/v1/reviews/assignments", body, JSON)
    assert assigned.status_code == 200, assigned.json()
    assignment_id = assigned.json()["data"]["id"]
    assert analyst.delete(f"/api/v1/reviews/assignments/{assignment_id}").status_code == 403
    assert owner_client.delete(f"/api/v1/reviews/assignments/{uuid.uuid4()}").status_code == 404
    assert owner_client.delete(f"/api/v1/reviews/assignments/{assignment_id}").status_code == 204


def test_the_queue_pages_oldest_first_and_filters(
    owner_client: Client, owner: Membership, product: Product
) -> None:
    decisions = [_score(owner, BARE, f"900000000{n}")[1] for n in (1, 2, 3)]
    ids = [str(d.pk) for d in decisions]

    def queue(query: str) -> Any:
        response = owner_client.get(f"/api/v1/reviews/queue/decisions?{query}")
        assert response.status_code == 200, response.json()
        return response.json()["data"]

    first = queue("limit=2")
    assert [i["decision"]["id"] for i in first["items"]] == ids[:2]
    assert first["next_cursor"]
    second = queue(f"limit=2&cursor={first['next_cursor']}")
    assert [i["decision"]["id"] for i in second["items"]] == ids[2:] and second[
        "next_cursor"
    ] is None
    # A cursor from another list (newest first) is refused, not misread.
    foreign = owner_client.get("/api/v1/decisions?limit=1").json()["data"]["next_cursor"]
    assert (
        foreign
        and owner_client.get(f"/api/v1/reviews/queue/decisions?cursor={foreign}").status_code == 422
    )

    assert [i["decision"]["id"] for i in queue(f"q={decisions[1].customer.mid}")["items"]] == [
        ids[1]
    ]
    assert queue("q=nobody")["items"] == []
    assert queue(f"campaign_id={uuid.uuid4()}")["items"] == []
    assert len(queue(f"campaign_id={decisions[0].campaign_id}")["items"]) == 3
    assert queue("overdue=true")["items"] == [] and len(queue("overdue=false")["items"]) == 3
    assert len(queue("assignee=unassigned")["items"]) == 3 and queue("assignee=me")["items"] == []
    owner_client.put("/api/v1/reviews/assignments", {"decision_id": ids[0]}, JSON)
    assert [i["decision"]["id"] for i in queue("assignee=me")["items"]] == [ids[0]]
    assert [i["decision"]["id"] for i in queue("assignee=unassigned")["items"]] == ids[1:]


def test_labeled_examples_need_research_manage(
    owner_client: Client, owner: Membership, org: Organization, product: Product
) -> None:
    _, reviewed = _score(owner, BARE, "9000000001")
    assert _review(owner_client, reviewed.pk, **DECIDE).status_code == 201

    examples = owner_client.get("/api/v1/labeled-examples").json()["data"]["items"]
    (example,) = examples
    assert (example["label"], example["source"], example["origin"], example["consent"]) == (
        "DISENGAGED",
        "review",
        "real",
        "not_granted",
    )
    assert example["annotator_display"] == owner.user.email and example["annotator_role"] == "owner"
    # The reviewer's label beside what the model said about the same call.
    assert example["model_version"]["name"] == "baseline" and example["model_label"] == "UNCERTAIN"
    assert "text" not in example and len(example["text_sha256"]) == 64
    assert (
        owner_client.get("/api/v1/labeled-examples?label=INTERESTED").json()["data"]["items"] == []
    )
    # A communication's example; a fused decision's would be `case`, with its key.
    assert (example["scope"], example["case_key"]) == ("communication", "")
    by_scope = {
        scope: owner_client.get(f"/api/v1/labeled-examples?scope={scope}").json()["data"]["items"]
        for scope in ("communication", "case")
    }
    assert ([e["id"] for e in by_scope["communication"]], by_scope["case"]) == ([example["id"]], [])
    assert owner_client.get("/api/v1/labeled-examples?scope=text").status_code == 422
    researcher = _client_for(org, "researcher@example.com", Role.RESEARCHER)
    assert researcher.get("/api/v1/labeled-examples").status_code == 200
    for role in (Role.REVIEWER, Role.ANALYST):
        assert (
            _client_for(org, f"{role}@example.com", role)
            .get("/api/v1/labeled-examples")
            .status_code
            == 403
        )


ACTIONS = (
    "decide",
    "override_a",
    "override_b",
    "decide_decided",
    "override_same",
    "stale",
    "opt_out",
    "engine_again",
    "assign",
    "unassign",
    "conflict",
)
OPT_OUT = "Agent: Hi! Customer: Please put me on your do not call list."


def _opposite(decision: Decision) -> str:
    return "interested" if decision.engine_resolution != "Interested" else "not_interested"


def _same(decision: Decision) -> str:
    return "interested" if decision.engine_resolution == "Interested" else "not_interested"


class _Run:
    """One random sequence over three pairs: `a` starts in review, `b` decided, `c` opted
    out. Each method is one action of `ACTIONS`; the owner performs them all."""

    def __init__(self, client: Client, owner: Membership) -> None:
        self.client, self.owner = client, owner
        self.current = {
            "a": _score(owner, BARE, "9000000001")[1],
            "b": _score(owner, INTERESTED, "9000000002")[1],
            "c": _score(owner, OPT_OUT, "9000000003")[1],
        }
        self.history: list[Decision] = []
        self.accepted = 0
        self.conflicts_resolved = 0
        self.calls = 0

    def post(self, decision: Decision, **body: Any) -> Any:
        return _review(self.client, decision.pk, **body)

    def accept(self, key: str, response: Any) -> None:
        assert response.status_code == 201, response.json()
        self.accepted += 1
        self.history.append(self.current[key])
        self.current[key] = Decision.objects.get(
            pk=response.json()["data"]["resulting_decision"]["id"]
        )

    def decide(self) -> None:
        target = self.current["a"]
        response = self.post(target, **DECIDE)
        if target.status == "REQUIRES_REVIEW":
            self.accept("a", response)
        else:
            assert response.status_code == 409

    def override_a(self) -> None:
        target = self.current["a"]
        self.accept("a", self.post(target, kind="override", verdict=_opposite(target), note=REASON))

    def override_b(self) -> None:
        target = self.current["b"]
        self.accept("b", self.post(target, kind="override", verdict=_opposite(target), note=REASON))

    def decide_decided(self) -> None:
        assert self.post(self.current["b"], **DECIDE).status_code == 409

    def override_same(self) -> None:
        target = self.current["b"]
        assert (
            self.post(target, kind="override", verdict=_same(target), note=REASON).status_code
            == 409
        )

    def stale(self) -> None:
        if self.history:
            stale = self.post(self.history[0], kind="override", verdict="interested", note=REASON)
            assert stale.status_code == 409

    def opt_out(self) -> None:
        locked = self.post(self.current["c"], kind="override", verdict="interested", note=REASON)
        assert (locked.status_code, locked.json()["error"]["code"]) == (409, "opt_out_locked")
        same = self.post(self.current["c"], kind="override", verdict="not_interested", note=REASON)
        assert (same.status_code, same.json()["error"]["code"]) == (409, "no_change")

    def engine_again(self) -> None:
        self.calls += 1
        text = f"Agent: Call {self.calls}, can you hear me? Customer: Yes."
        self.current["a"] = _score(self.owner, text, "9000000001")[1]

    def assign(self) -> None:
        body = {"decision_id": str(self.current["a"].pk)}
        response = self.client.put("/api/v1/reviews/assignments", body, JSON)
        expected = 200 if self.current["a"].status == "REQUIRES_REVIEW" else 409
        assert response.status_code == expected, response.json()

    def unassign(self) -> None:
        for assignment in list(ReviewAssignment.objects.all()):
            gone = self.client.delete(f"/api/v1/reviews/assignments/{assignment.pk}")
            assert gone.status_code == 204

    def conflict(self) -> None:
        """A fresh identity conflict, assigned, then resolved as different customers:
        one review with one audit row and no decision version; a second verdict on it
        is refused and leaves nothing."""
        n = self.conflicts_resolved
        resolve_customer(actor=self.owner, email=f"conflict{n}@example.com")
        with pytest.raises(IdentityConflictError) as refused:
            resolve_customer(actor=self.owner, phone="9000000002", email=f"conflict{n}@example.com")
        conflict_id = str(refused.value.conflict.pk)
        assigned = self.client.put(
            "/api/v1/reviews/assignments",
            {"subject_kind": "conflict", "conflict_id": conflict_id},
            JSON,
        )
        assert assigned.status_code == 200, assigned.json()
        body = {"kind": "conflict", "conflict_id": conflict_id, "verdict": "different_customers"}
        response = self.client.post("/api/v1/reviews", body, JSON)
        assert response.status_code == 201, response.json()
        self.accepted += 1
        self.conflicts_resolved += 1
        again = self.client.post("/api/v1/reviews", body, JSON)
        assert again.status_code == 409

    def check(self) -> None:
        """Every accepted verdict is one review; the ones on decisions are the human
        versions; nothing else is."""
        assert Review.objects.count() == self.accepted
        assert Decision.objects.exclude(source="engine").count() == (
            self.accepted - self.conflicts_resolved
        )


@settings(
    max_examples=15, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(actions=st.lists(st.sampled_from(ACTIONS), min_size=1, max_size=10))
def test_every_review_and_override_has_one_audit_row(
    owner_client: Client, owner: Membership, product: Product, actions: list[str]
) -> None:
    """Random sequences of accepted and refused verdicts, assignments and new engine
    versions: the reviews that exist are exactly the subjects of the review audit rows,
    one row each (EC4b); a refusal leaves nothing; labelled reviews are the labelled
    examples; and the database agrees when the deferred triggers run."""
    with transaction.atomic():
        run = _Run(owner_client, owner)
        for action in actions:
            getattr(run, action)()
            run.check()

        reviews = set(Review.objects.values_list("pk", flat=True))
        subjects = list(
            AuditEvent.objects.filter(action__in=HUMAN_ACTIONS).values_list("subject_id", flat=True)
        )
        assert set(subjects) == reviews and len(subjects) == len(reviews) == run.accepted
        assert Review.objects.exclude(label="").count() == LabeledExample.objects.count()
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")  # the deferred triggers agree
        transaction.set_rollback(True)

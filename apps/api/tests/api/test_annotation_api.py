"""The annotation endpoints (ADR-0029): every endpoint for every role, API keys and
anonymous callers refused, blind payloads, the refusals' codes, and versions cut
through the API. The isolation cases are in `test_org_isolation.py`, the audit cases
in `test_audit_coverage.py`, the note canary in `test_audit_leak.py`."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from django.test import Client

from intentguard.catalog.models import Product
from intentguard.communications.services import IngestRequest, ingest
from intentguard.datasets.models import AnnotationTask, Dataset
from intentguard.decisions.services import process_communication
from intentguard.orgs.models import Membership, Organization, Role
from intentguard.orgs.services import create_api_key
from support.annotation import CALLS, calls, items_of, member, task_over

pytestmark = pytest.mark.django_db

JSON = "application/json"
INT, U, D = "INTERESTED", "UNCERTAIN", "DISENGAGED"
ROLES = (Role.OWNER, Role.ADMIN, Role.ANALYST, Role.REVIEWER, Role.RESEARCHER)
ANNOTATE = {Role.OWNER, Role.ADMIN, Role.REVIEWER, Role.RESEARCHER}
RESEARCH = {Role.OWNER, Role.ADMIN, Role.RESEARCHER}


@dataclass(frozen=True)
class World:
    owner: Membership
    task: AnnotationTask
    item_ids: list[str]
    dataset: Dataset


def _client(membership: Membership) -> Client:
    client = Client()
    client.force_login(membership.user)
    return client


def owner_client_for(owner: Membership) -> Client:
    return _client(owner)


def _post(client: Client, url: str, body: dict[str, Any] | None = None) -> Any:
    return client.post(url, body or {}, JSON)


def _data(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, response.content
    return response.json()["data"]


def _code(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


@pytest.fixture
def world(owner: Membership, product: Product) -> World:
    Organization.objects.filter(pk=owner.org_id).update(data_origin="synthetic")
    calls(owner, CALLS[:3])
    task = task_over(owner, 3)
    dataset = Dataset.objects.create(org=owner.org, name="acme-calls", task="intent")
    return World(owner, task, [str(i.pk) for i in items_of(task)], dataset)


def _clients(org: Organization, owner: Membership) -> dict[str, Client]:
    clients = {Role.OWNER.value: _client(owner)}
    for role in ROLES[1:]:
        clients[role.value] = _client(member(org, role, f"{role}-api@example.com"))
    return clients


def _reads(world: World) -> dict[str, tuple[str, set[Role]]]:
    task, item = world.task.pk, world.item_ids[0]
    return {
        "annotation_tasks_list": ("/api/v1/annotation-tasks", ANNOTATE),
        "annotation_tasks_get": (f"/api/v1/annotation-tasks/{task}", ANNOTATE),
        "annotation_items_next": (f"/api/v1/annotation-tasks/{task}/next", ANNOTATE),
        "annotation_items_get": (f"/api/v1/annotation-tasks/{task}/items/{item}", ANNOTATE),
        "annotation_items_list": (f"/api/v1/annotation-tasks/{task}/items", RESEARCH),
        "annotation_tasks_agreement": (f"/api/v1/annotation-tasks/{task}/agreement", RESEARCH),
    }


def test_every_read_for_every_role(owner: Membership, world: World) -> None:
    clients = _clients(owner.org, owner)

    for operation, (url, allowed) in _reads(world).items():
        for role in ROLES:
            expected = 200 if role in allowed else 403
            assert clients[role.value].get(url).status_code == expected, (operation, role)


def test_every_write_refuses_the_roles_that_lack_its_permission(
    owner: Membership, world: World
) -> None:
    clients = _clients(owner.org, owner)
    task, item = world.task.pk, world.item_ids[0]
    writes: dict[str, tuple[str, dict[str, Any], set[Role]]] = {
        "datasets_create": ("/api/v1/datasets", {"name": "x"}, RESEARCH),
        "dataset_versions_create": (f"/api/v1/datasets/{world.dataset.pk}/versions", {}, RESEARCH),
        "dataset_versions_preview": (
            f"/api/v1/datasets/{world.dataset.pk}/versions/preview",
            {},
            RESEARCH,
        ),
        "annotation_tasks_create": (
            "/api/v1/annotation-tasks",
            {"name": "t", "selection": {"sample_size": 1}},
            RESEARCH,
        ),
        "annotation_tasks_close": (f"/api/v1/annotation-tasks/{task}/close", {}, RESEARCH),
        "annotation_items_create": (
            f"/api/v1/annotation-tasks/{task}/items",
            {"customer_id": str(uuid.uuid4()), "campaign_id": str(uuid.uuid4()), "window_id": "x"},
            RESEARCH,
        ),
        "annotations_create": (
            f"/api/v1/annotation-tasks/{task}/items/{item}/annotations",
            {"label": INT},
            ANNOTATE,
        ),
        "adjudications_create": (
            f"/api/v1/annotation-tasks/{task}/items/{item}/adjudication",
            {"label": INT},
            RESEARCH,
        ),
    }

    for operation, (url, body, allowed) in writes.items():
        for role in ROLES:
            if role not in allowed:
                response = _post(clients[role.value], url, body)
                assert _code(response) == (403, "forbidden"), (operation, role)
    # A reviewer annotates; an analyst neither reads nor writes.
    reviewer_client = clients[Role.REVIEWER.value]
    annotated = _post(
        reviewer_client,
        f"/api/v1/annotation-tasks/{task}/items/{item}/annotations",
        {"label": U, "scenario": "not_now", "style": "terse", "note": "hesitant"},
    )
    data = _data(annotated, 201)
    assert (data["label"], data["scenario"], data["style"], data["note"]) == (
        U,
        "not_now",
        "terse",
        "hesitant",
    )
    assert data["annotator_display"] == "reviewer-api@example.com"


def test_api_keys_and_anonymous_callers_are_refused(owner: Membership, world: World) -> None:
    secret = create_api_key(actor=owner, name="crm", scopes=[]).secret
    key_client = Client(HTTP_AUTHORIZATION=f"Bearer {secret}")
    task, item = world.task.pk, world.item_ids[0]
    posts = [
        "/api/v1/datasets",
        f"/api/v1/datasets/{world.dataset.pk}/versions",
        f"/api/v1/datasets/{world.dataset.pk}/versions/preview",
        "/api/v1/annotation-tasks",
        f"/api/v1/annotation-tasks/{task}/close",
        f"/api/v1/annotation-tasks/{task}/items",
        f"/api/v1/annotation-tasks/{task}/items/{item}/annotations",
        f"/api/v1/annotation-tasks/{task}/items/{item}/adjudication",
    ]

    for url, _ in _reads(world).values():
        assert key_client.get(url).status_code == 401, url
        assert Client().get(url).status_code == 401, url
    for url in posts:
        assert key_client.post(url, {}, JSON).status_code == 401, url
        assert Client().post(url, {}, JSON).status_code == 401, url


def test_the_annotate_view_carries_the_text_and_nothing_that_steers(
    owner: Membership, product: Product
) -> None:
    """A demo call's metadata holds a seeded `expected`; the call is scored, so the
    model's label, score and evidence exist. None of it reaches the annotate view."""
    text = "Agent: Shall we go ahead? Customer: Go ahead and enrol me, sounds right to me."
    communication = ingest(
        actor=owner,
        request=IngestRequest(
            text=text,
            product_code=product.code,
            phone="+91 9876546000",
            metadata={"demo": True, "scenario": "clear_interest", "expected": "INTERESTED"},
        ),
    ).communication
    assessment = process_communication(communication.pk).assessment
    assert assessment is not None and assessment.label == INT
    task = task_over(owner, 1)
    annotator = _client(member(owner.org, Role.REVIEWER, "blind@example.com"))

    next_body = annotator.get(f"/api/v1/annotation-tasks/{task.pk}/next")
    item_id = _data(next_body)["id"]
    get_body = annotator.get(f"/api/v1/annotation-tasks/{task.pk}/items/{item_id}")

    listed = owner_client_for(owner).get(f"/api/v1/annotation-tasks/{task.pk}/items")
    for response in (next_body, get_body, listed):
        data = _data(response)
        rendered = json.dumps(data)
        # No communication id: GET /communications/{id} would show the model's output.
        assert str(communication.pk) not in rendered
        if response is listed:
            assert "communication_id" not in data["items"][0]
            continue
        assert data["communication"]["text"] == text
        assert set(data["communication"]) == {"channel", "event_time", "text", "has_text", "masked"}
        assert data["mine"] is None and data["annotations"] == []
        for leak in ("expected", "metadata", "score", "model", "evidence", "assessment"):
            assert leak not in rendered, leak
        for value in ("clear_interest", INT, D, U, str(assessment.score)):
            assert value not in rendered, value


def test_the_annotate_view_of_a_case_carries_its_texts_and_nothing_that_steers(
    owner: Membership, product: Product
) -> None:
    """A case (slice 4.9) of three scored communications in a monthly campaign: the
    model's labels, scores and evidence exist, and a fused decision, but the annotate
    view carries the window and each text's channel, time and text alone: no id of a
    communication, the customer, the campaign or the decision, and no label or score."""
    from intentguard.decisions.models import Decision
    from support.cases import add, case_task, month, monthly

    october = month(owner, monthly(owner, product), 3)
    for communication in october.communications:
        process_communication(communication.pk)
    decision = Decision.objects.filter(campaign=october.campaign).latest("created_at")
    assert decision.window_id == "2026-10"
    task = case_task(owner)
    item = add(owner, task, october)
    annotator = _client(member(owner.org, Role.REVIEWER, "blind-cases@example.com"))

    next_body = annotator.get(f"/api/v1/annotation-tasks/{task.pk}/next")
    assert _data(next_body)["id"] == str(item.pk)
    get_body = annotator.get(f"/api/v1/annotation-tasks/{task.pk}/items/{item.pk}")
    listed = owner_client_for(owner).get(f"/api/v1/annotation-tasks/{task.pk}/items")
    ids = [str(c.pk) for c in october.communications]
    ids += [str(october.customer_id), str(october.campaign.pk), str(decision.pk)]
    for response in (next_body, get_body, listed):
        data = _data(response)
        rendered = json.dumps(data)
        for leak in ids:
            assert leak not in rendered, leak
        if response is listed:
            row = data["items"][0]
            assert (row["kind"], row["window_id"]) == ("case", "2026-10")
            continue
        assert data["kind"] == "case" and data["communication"] is None
        case = data["case"]
        assert set(case) == {"window_id", "window_start", "window_end", "texts", "texts_digest"}
        assert len(case["texts_digest"]) == 64  # opaque: a hash of what is shown
        assert [t["channel"] for t in case["texts"]] == ["call", "email", "form"]
        assert [t["text"] for t in case["texts"]] == [c.text for c in october.communications]
        for text in case["texts"]:
            assert set(text) == {"channel", "event_time", "text", "has_text", "masked"}
        assert data["mine"] is None and data["annotations"] == []
        for leak in ("score", "model", "evidence", "assessment", "decision", "metadata"):
            assert leak not in rendered, leak
        for value in (INT, D, U):
            assert value not in rendered, value


def test_nobody_sees_another_persons_label_before_the_item_has_two(
    owner: Membership, world: World
) -> None:
    task, item = world.task.pk, world.item_ids[0]
    owner_client = _client(owner)
    annotator = member(owner.org, Role.REVIEWER, "second@example.com")
    annotator_client = _client(annotator)
    item_url = f"/api/v1/annotation-tasks/{task}/items/{item}"
    _data(_post(owner_client, f"{item_url}/annotations", {"label": D}), 201)

    theirs = _data(annotator_client.get(item_url))
    mine = _data(owner_client.get(item_url))
    listed = _data(owner_client.get(f"/api/v1/annotation-tasks/{task}/items"))["items"]

    assert theirs["mine"] is None and theirs["annotations"] == [] and D not in json.dumps(theirs)
    assert mine["mine"]["label"] == D and mine["annotations"] == []
    assert next(i for i in listed if i["id"] == item)["annotations"] == []
    assert next(i for i in listed if i["id"] == item)["annotation_count"] == 1

    _data(_post(annotator_client, f"{item_url}/annotations", {"label": INT}), 201)

    both = _data(owner_client.get(item_url))
    assert sorted(a["label"] for a in both["annotations"]) == [D, INT]
    still_blind = _data(annotator_client.get(item_url))
    assert still_blind["annotations"] == [] and still_blind["mine"]["label"] == INT
    listed = _data(owner_client.get(f"/api/v1/annotation-tasks/{task}/items?state=disputed"))
    assert [i["id"] for i in listed["items"]] == [item]
    assert len(listed["items"][0]["annotations"]) == 2


def test_a_whole_task_through_the_api(owner: Membership, world: World) -> None:
    """Two annotators disagree on one item of three; the owner adjudicates it, closes
    the task and cuts a version; every refusal answers with its code."""
    task = world.task.pk
    owner_client = _client(owner)
    annotator_client = _client(member(owner.org, Role.REVIEWER, "pair@example.com"))
    base = f"/api/v1/annotation-tasks/{task}"
    labels = {world.item_ids[0]: (INT, INT), world.item_ids[1]: (D, U), world.item_ids[2]: (U, U)}

    for client, which in ((owner_client, 0), (annotator_client, 1)):
        for _ in labels:
            item = _data(client.get(f"{base}/next"))
            _data(
                _post(
                    client,
                    f"{base}/items/{item['id']}/annotations",
                    {"label": labels[item["id"]][which]},
                ),
                201,
            )
        assert client.get(f"{base}/next").status_code == 204
    disputed = world.item_ids[1]

    assert _code(_post(owner_client, f"{base}/items/{disputed}/annotations", {"label": INT})) == (
        409,
        "already_annotated",
    )
    third = _client(member(owner.org, Role.RESEARCHER, "third@example.com"))
    assert _code(_post(third, f"{base}/items/{disputed}/annotations", {"label": INT})) == (
        409,
        "item_complete",
    )
    assert _code(_post(owner_client, f"{base}/close")) == (409, "task_has_disputes")
    assert _code(
        _post(owner_client, f"{base}/items/{world.item_ids[0]}/adjudication", {"label": INT})
    ) == (409, "not_disputed")
    agreement = _data(owner_client.get(f"{base}/agreement"))
    assert agreement["raw"] == {"value": pytest.approx(2 / 3), "n": 3}
    assert agreement["items"] == 3 and agreement["annotators"] == 2
    [pair] = agreement["kappa"]
    assert {pair["annotator_a_display"], pair["annotator_b_display"]} == {
        owner.user.email,
        "pair@example.com",
    }
    assert agreement["confusion"]["n"] == 3 and agreement["alpha"]["n"] == 3

    adjudicated = _data(
        _post(owner_client, f"{base}/items/{disputed}/adjudication", {"label": U, "note": "a no"}),
        201,
    )
    assert (adjudicated["label"], adjudicated["adjudicator_display"]) == (U, owner.user.email)
    closed = _data(_post(owner_client, f"{base}/close"))
    assert closed["status"] == "closed"
    assert closed["progress"] == {
        "total": 3,
        "open": 0,
        "agreed": 2,
        "disputed": 0,
        "adjudicated": 1,
        "unavailable": 0,
    }
    assert closed["raw_agreement"] == {"value": pytest.approx(2 / 3), "n": 3}
    assert _code(_post(owner_client, f"{base}/close")) == (409, "task_closed")
    assert _code(_post(third, f"{base}/items/{disputed}/annotations", {"label": INT})) == (
        409,
        "task_closed",
    )
    assert owner_client.get(f"{base}/next").status_code == 204

    created = _data(
        _post(owner_client, "/api/v1/datasets", {"name": "acme-labelled", "description": "x"}),
        201,
    )
    assert (created["is_project"], created["task"]) == (False, "intent")
    assert _code(_post(owner_client, "/api/v1/datasets", {"name": "acme-labelled"})) == (
        409,
        "dataset_name_taken",
    )
    url = f"/api/v1/datasets/{created['id']}/versions"
    assert _code(_post(owner_client, url, {})) == (422, "dataset_empty")
    assert _code(_post(owner_client, f"{url}/preview", {})) == (422, "dataset_empty")
    preview = _data(_post(owner_client, f"{url}/preview", {"task_ids": [str(task)], "seed": 3}))
    assert (preview["item_count"], preview["refusal"], preview["excluded"]) == (3, None, {})
    assert preview["stranded"] == {"count": 0, "share": 0.0, "keys": []}
    assert preview["leakage_report"]["passed"] is True
    assert _data(owner_client.get(url))["items"] == []  # the dry run wrote nothing
    version = _data(_post(owner_client, url, {"task_ids": [str(task)], "seed": 3}), 201)
    assert version["counts"] == preview["counts"]
    assert (version["version"], version["item_count"], version["source"]) == (1, 3, "annotation")
    assert version["provenance"]["labels"] == {
        "annotation_adjudicated": 1,
        "annotation_unanimous": 2,
    }
    assert version["leakage_report"]["passed"] is True
    listed = _data(owner_client.get(url))
    assert [v["id"] for v in listed["items"]] == [version["id"]]


def test_a_task_of_unfiltered_calls_and_its_refusals(owner: Membership, world: World) -> None:
    owner_client = _client(owner)

    created = _post(
        owner_client,
        "/api/v1/annotation-tasks",
        {
            "name": "Second look",
            "instructions": "Label by the rule.",
            "selection": {"sample_size": 2, "seed": 9, "channel": "call"},
        },
    )
    data = _data(created, 201)
    assert (data["status"], data["progress"]["total"], data["label_rule"]) == (
        "open",
        2,
        "wts-label-rule-1",
    )
    assert data["selection"]["matched"] == 3 and data["raw_agreement"] == {"value": None, "n": 0}
    empty = _post(
        owner_client,
        "/api/v1/annotation-tasks",
        {"name": "None", "selection": {"sample_size": 1, "channel": "email"}},
    )
    assert _code(empty) == (422, "task_empty")
    too_many = _post(
        owner_client,
        "/api/v1/annotation-tasks",
        {"name": "Big", "selection": {"sample_size": 5001}},
    )
    assert too_many.status_code == 422
    listed = _data(owner_client.get("/api/v1/annotation-tasks?status=open"))
    assert {t["name"] for t in listed["items"]} == {"Second look", "Calls to label"}
    assert _data(owner_client.get("/api/v1/annotation-tasks?status=closed"))["items"] == []


def test_a_period_with_or_without_an_offset_reads_as_utc(owner: Membership, world: World) -> None:
    """A time without an offset is read as UTC, as the exports read theirs: mixing the
    two forms is never a 500, in a task's selection or in a version's review period."""
    client = _client(owner)
    selections = [
        {"event_from": "2020-01-01T00:00:00", "event_to": "2030-01-01T00:00:00Z"},
        {"event_from": "2020-01-01T00:00:00+05:30", "event_to": "2030-01-01T00:00:00"},
        {"event_from": "2020-01-01T00:00:00"},
    ]
    stored_from = [
        "2020-01-01T00:00:00+00:00",
        "2019-12-31T18:30:00+00:00",
        "2020-01-01T00:00:00+00:00",
    ]
    for n, (period, expected) in enumerate(zip(selections, stored_from, strict=True)):
        body = {"name": f"period {n}", "selection": {"sample_size": 1, **period}}
        created = _data(_post(client, "/api/v1/annotation-tasks", body), 201)
        assert created["selection"]["event_from"] == expected
    backwards = {"event_from": "2030-01-01T00:00:00", "event_to": "2020-01-01T00:00:00Z"}
    refused = _post(
        client,
        "/api/v1/annotation-tasks",
        {"name": "x", "selection": {"sample_size": 1, **backwards}},
    )
    assert refused.status_code == 422
    assert {f["field"] for f in refused.json()["error"]["fields"]} == {"selection.event_to"}
    url = f"/api/v1/datasets/{world.dataset.pk}/versions"
    for period in (
        {"reviews_from": "2020-01-01T00:00:00", "reviews_to": "2030-01-01T00:00:00Z"},
        {"reviews_from": "2020-01-01T00:00:00"},
    ):
        assert _code(_post(client, url, period)) == (422, "dataset_empty")
    reversed_period = {"reviews_from": "2030-01-01T00:00:00", "reviews_to": "2020-01-01T00:00:00Z"}
    assert _code(_post(client, url, reversed_period)) == (422, "invalid_input")
    overflow = {"reviews_from": "0001-01-01T00:00:00+05:00"}
    assert _code(_post(client, url, overflow)) == (422, "invalid_input")


# ---- case tasks (slice 4.9) ------------------------------------------------------------


def _case_body(of: Any, window_id: str = "2026-10") -> dict[str, Any]:
    return {
        "kind": "case",
        "customer_id": str(of.customer_id),
        "campaign_id": str(of.campaign.pk),
        "window_id": window_id,
    }


def test_a_case_task_made_with_the_defaults_cuts_a_multichannel_version(
    owner: Membership, product: Product
) -> None:
    """The probe of the review: a case task created with nothing but its kind labels by
    the case rule, so a multichannel dataset made with its defaults takes it. Each
    annotation sends back the `texts_digest` its GET showed."""
    from support.cases import month, monthly

    Organization.objects.filter(pk=owner.org_id).update(data_origin="synthetic")
    campaign = monthly(owner, product)
    months = [month(owner, campaign, n) for n in range(6)]
    owner_client = _client(owner)
    readers = [owner_client, _client(member(owner.org, Role.REVIEWER, "cases@example.com"))]
    task = _data(
        _post(owner_client, "/api/v1/annotation-tasks", {"name": "c", "kind": "case"}), 201
    )
    assert (task["kind"], task["label_rule"], task["selection"]) == ("case", "wts-case-rule-1", {})
    url = f"/api/v1/annotation-tasks/{task['id']}"
    # A researcher adds the cases from their decisions; the two readers are others.
    adder_client = _client(member(owner.org, Role.RESEARCHER, "adder-api@example.com"))
    added = [_data(_post(adder_client, f"{url}/items", _case_body(m)), 201) for m in months]
    assert {row["added_by_display"] for row in added} == {"adder-api@example.com"}
    assert {row["created_at"] for row in added} == {None}
    ids = [row["id"] for row in added]
    labels = [INT, D, U, INT, D, U]
    for item_id, value in zip(ids, labels, strict=True):
        for reader in readers:
            detail = _data(reader.get(f"{url}/items/{item_id}"))
            assert detail["added_by_you"] is False
            shown = detail["case"]["texts_digest"]
            body = {"label": value, "texts_digest": shown}
            _data(_post(reader, f"{url}/items/{item_id}/annotations", body), 201)
    _data(_post(owner_client, f"{url}/close"))
    dataset = _data(
        _post(owner_client, "/api/v1/datasets", {"name": "mc", "task": "multichannel"}), 201
    )
    assert dataset["case_label_rule"] == "wts-case-rule-1"

    version = _data(
        _post(
            owner_client,
            f"/api/v1/datasets/{dataset['id']}/versions",
            {"task_ids": [task["id"]], "seed": 3},
        ),
        201,
    )

    assert version["item_count"] == 18 and version["counts"]["cases"] == 6


def test_a_task_of_one_kind_refuses_the_other_kinds_rule(owner: Membership, world: World) -> None:
    client = _client(owner)
    for body in (
        {"name": "c", "kind": "case", "label_rule": "wts-label-rule-1"},
        {"name": "t", "label_rule": "wts-case-rule-1", "selection": {"sample_size": 1}},
    ):
        response = _post(client, "/api/v1/annotation-tasks", body)
        assert _code(response) == (422, "invalid_input"), body
    task = _data(
        _post(client, "/api/v1/annotation-tasks", {"name": "t", "selection": {"sample_size": 1}}),
        201,
    )
    assert task["label_rule"] == "wts-label-rule-1"


def test_a_case_annotation_needs_the_digest_it_was_shown(
    owner: Membership, product: Product
) -> None:
    """Without the digest, 422; with a stale one (a text arrived after the GET), 409
    `case_changed`, and nothing is written; read again, it is recorded."""
    from intentguard.datasets.models import Annotation
    from support.cases import add, at, case_task, month, monthly, write

    october = month(owner, monthly(owner, product), 0)
    task = case_task(owner)
    item = add(owner, task, october)
    client = _client(owner)
    url = f"/api/v1/annotation-tasks/{task.pk}/items/{item.pk}"
    shown = _data(client.get(url))["case"]["texts_digest"]
    write(
        owner,
        october.campaign,
        channel="email",
        text="One more thought, written late.",
        when=at(25),
        phone="+91 98765 50000",
    )

    missing = _post(client, f"{url}/annotations", {"label": INT})
    stale = _post(client, f"{url}/annotations", {"label": INT, "texts_digest": shown})

    assert _code(missing)[0] == 422
    assert "texts_digest" in json.dumps(missing.json()["error"])
    assert _code(stale) == (409, "case_changed")
    assert not Annotation.objects.exists()
    again = _data(client.get(url))["case"]
    assert len(again["texts"]) == 4 and again["texts_digest"] != shown
    body = {"label": INT, "texts_digest": again["texts_digest"]}
    assert _data(_post(client, f"{url}/annotations", body), 201)["label"] == INT
    assert Annotation.objects.get().texts_digest == again["texts_digest"]


def test_adding_cases_is_throttled(owner: Membership, product: Product) -> None:
    from django.core.cache import caches
    from django.test import override_settings

    from support.cases import case_task, month, monthly

    campaign = monthly(owner, product)
    months = [month(owner, campaign, n) for n in range(3)]
    task = case_task(owner)
    client = _client(owner)
    url = f"/api/v1/annotation-tasks/{task.pk}/items"
    with override_settings(THROTTLE_RATES={"read": "2/min", "write": "2/min", "export": "2/min"}):
        caches["throttle"].clear()
        for of in months[:2]:
            assert _post(client, url, _case_body(of)).status_code == 201
        assert _code(_post(client, url, _case_body(months[2]))) == (429, "rate_limited")
    caches["throttle"].clear()

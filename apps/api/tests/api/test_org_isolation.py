"""Phase 1 exit criterion: two organizations never see each other's data.

Organization A owns two scored communications, one of them an explicit opt-out,
and an identity conflict; for the summary it also has a call sent to review, one
still pending and one whose scoring failed. Organization B's owner must get an
empty list from every list endpoint, 404 from every detail endpoint, dashboard
aggregates that count nothing and only B's own members. Each check first shows
that A's owner gets the data, so B's empty answer cannot pass on a fixture that
produced nothing.

The research registry (ADR-0028) and the model registry (ADR-0030) hold project rows
beside tenant rows: each of their list and detail endpoints has two cases, the
project's row visible to both organizations and A's own row hidden from B.
"""

import uuid
from pathlib import Path
from typing import Any

import pytest
from django.core.cache import caches
from django.test import Client
from django.utils import timezone

from intentguard.accounts.models import User
from intentguard.catalog.models import Campaign, Product, ShadowRule
from intentguard.catalog.services import create_product, create_shadow_rule
from intentguard.communications.models import (
    Backfill,
    Batch,
    BatchRecord,
    Communication,
    IngestedFile,
    IngestedFileStatus,
)
from intentguard.communications.services import (
    BatchDefaults,
    IngestRequest,
    create_batch,
    finalize_batch,
    ingest,
    mark_failed,
)
from intentguard.contacts.models import ContactAttempt
from intentguard.contacts.services import SubmittedRecord, record_attempts
from intentguard.customers.models import IdentityConflict
from intentguard.customers.services import IdentityConflictError, resolve_customer
from intentguard.dashboard.selectors import DEFAULT_ACTIVITY_DAYS, SCORE_BUCKETS
from intentguard.datasets.models import Annotation, AnnotationItem
from intentguard.datasets.services import (
    VersionRequest,
    close_task,
    create_dataset,
    cut_version,
    record_annotation,
)
from intentguard.decisions.services import ProcessOutcome, process_communication
from intentguard.domain.batch_files import RecordFields
from intentguard.domain.contacts import ContactRecord
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import set_status, sync_registry
from intentguard.orgs.models import Membership, Organization, ProviderCredential
from intentguard.orgs.services import create_organization
from intentguard.reviews.services import record_review
from support.annotation import CALLS, calls, items_of, label_all, reviewer, task_over
from support.backfills import INTERESTED, scored_past
from support.batches import drain
from support.calibration import calibrate
from support.contacts import row, submit
from support.llm import Provider, consent, credential, llm_model
from support.models import REASON, candidate, promoted
from support.research import register_frozen, small_run, tenant_dataset
from support.shadow import model_cache

pytestmark = pytest.mark.django_db


def _ingest(owner: Membership, text: str, phone: str) -> Communication:
    return ingest(
        actor=owner, request=IngestRequest(text=text, product_code="gold-card", phone=phone)
    ).communication


def _score(owner: Membership, text: str, phone: str) -> tuple[Communication, ProcessOutcome]:
    comm = _ingest(owner, text, phone)
    outcome = process_communication(comm.pk)
    assert outcome.decision is not None and outcome.assessment is not None
    return comm, outcome


@pytest.fixture
def scored(owner: Membership, product: Product) -> dict[str, str]:
    comm, outcome = _score(owner, "Customer: Yes, send me the details", "9100000001")
    # The dashboard counts opt-outs from the assessment's guard column.
    _score(owner, "Customer: No thanks, I'm not interested. Stop calling me.", "9100000002")
    # A phone and an email that belong to two customers: recorded as a conflict, refused.
    resolve_customer(actor=owner, email="asha@example.com")
    with pytest.raises(IdentityConflictError) as refused:
        resolve_customer(actor=owner, phone="9100000001", email="asha@example.com")
    # Two bare replies in review: one stays in the queue, one is decided (a review and
    # a labelled example, so A's review lists hold rows).
    _, queued_outcome = _score(owner, "Agent: Can you hear me? Customer: Yes.", "9100000006")
    _, decided_outcome = _score(owner, "Agent: Can you hear me? Customer: Yes.", "9100000007")
    queued, to_decide = queued_outcome.decision, decided_outcome.decision
    assert queued is not None and to_decide is not None
    review = record_review(
        actor=owner,
        kind="decide",
        decision_id=to_decide.pk,
        verdict="interested",
        label="INTERESTED",
        note="",
    )
    assert outcome.decision is not None and queued.status == "REQUIRES_REVIEW"
    # A contact attempt for the interested customer.
    recorded = record_attempts(
        actor=owner,
        submissions=[
            SubmittedRecord(
                row=1,
                record=ContactRecord(
                    event_id="iso-1",
                    occurred_at="2026-10-30T09:00:00+00:00",
                    channel="call",
                    outcome="connected",
                    mid=comm.customer.mid,
                    product_code=product.code,
                ),
            )
        ],
        source="api",
        list_every_row=True,
    )
    assert recorded.created == 1
    batch = create_batch(
        actor=owner,
        defaults=BatchDefaults(),
        records=[
            RecordFields.model_validate(
                {"text": "Customer: Yes.", "phone": "9100000010", "product_code": product.code}
            )
        ],
    )
    return {
        "communication": str(comm.pk),
        "decision": str(outcome.decision.pk),
        "product": str(product.pk),
        "campaign": str(comm.campaign_id),
        "mid": comm.customer.mid,
        "queued_decision": str(queued.pk),
        "review": str(review.pk),
        "conflict": str(refused.value.conflict.pk),
        "attempt": str(recorded.results[0].attempt_id),
        "batch": str(batch.pk),
    }


@pytest.fixture
def full_summary(owner: Membership, scored: dict[str, str]) -> None:
    """Beside `scored`'s interested call and opt-out, the rows that give organization A
    some of every other figure of the summary."""
    # A lone "Yes" is a bare reply: the guard sends it to review, with no resolution.
    _score(owner, "Agent: Can you hear me? Customer: Yes.", "9100000003")
    _ingest(owner, "Customer: Call me back next week.", "9100000004")  # not scored yet
    failed = _ingest(owner, "Customer: Send me the brochure.", "9100000005")
    mark_failed(failed.pk, "TimeoutError: no answer")  # as the worker's final retry does
    # A pair with tries and no contact, and one reached with no transcript yet.
    submit(
        owner,
        [
            row("iso-tries", phone="9100000008", outcome="busy"),
            row("iso-reached", phone="9100000009", outcome="connected"),
        ],
    )


@pytest.fixture
def outsider_client() -> Client:
    outsider = User.objects.create_user(email="outsider@example.com", password="x" * 12)
    create_organization(name="Elsewhere", slug="elsewhere", owner=outsider)
    client = Client()
    client.force_login(outsider)
    return client


LIST_ENDPOINTS = (
    "/api/v1/products",
    "/api/v1/campaigns",
    "/api/v1/customers",
    "/api/v1/communications",
    "/api/v1/communications?channel=call",  # the channel filter (ADR-0034) is tenant-scoped
    "/api/v1/decisions",
    "/api/v1/dashboard/results",
    "/api/v1/identity-conflicts",
    "/api/v1/contact-attempts",
    "/api/v1/customer-status",
    "/api/v1/reviews/queue/decisions",
    "/api/v1/reviews/queue/conflicts",
    "/api/v1/reviews",
    "/api/v1/labeled-examples",
    "/api/v1/batches",
)


def _data(client: Client, url: str) -> Any:
    res = client.get(url)
    assert res.status_code == 200, url
    return res.json()["data"]


def _items(client: Client, url: str) -> list[object]:
    """A plain list's elements, or a cursor page's items."""
    data = _data(client, url)
    return list(data["items"] if isinstance(data, dict) else data)


def test_lists_are_empty_for_another_organization(
    owner_client: Client, outsider_client: Client, scored: dict[str, str]
) -> None:
    for url in LIST_ENDPOINTS:
        assert _items(owner_client, url), url
        assert _items(outsider_client, url) == [], url


def test_exports_hold_nothing_of_another_organization(
    owner_client: Client, outsider_client: Client, scored: dict[str, str]
) -> None:
    """The outsider's CSV is the header alone and its JSONL is empty, also when it names
    the owner's campaign or product in a filter (no existence signal either)."""
    caches["throttle"].clear()  # the export rate is low; this test downloads a dozen files
    for kind in ("decisions", "customer-status", "contact-attempts"):
        url = f"/api/v1/exports/{kind}"
        own = owner_client.get(url)
        assert own.status_code == 200 and len(own.content.splitlines()) >= 2, kind
        header = own.content.splitlines()[:1]
        narrowed: list[dict[str, str]] = [{"campaign_id": scored["campaign"]}]
        if kind == "customer-status":
            narrowed.append({"product_id": scored["product"]})
        for params in ({}, *narrowed):
            other = outsider_client.get(url, params)
            assert other.status_code == 200, (kind, params)
            assert other.content.splitlines() == header, (kind, params)
        assert outsider_client.get(url, {"format": "jsonl"}).content == b""


def test_details_are_not_found_for_another_organization(
    owner_client: Client, outsider_client: Client, scored: dict[str, str]
) -> None:
    detail_urls = (
        f"/api/v1/products/{scored['product']}",
        f"/api/v1/campaigns/{scored['campaign']}",
        f"/api/v1/campaigns/{scored['campaign']}/policies",
        f"/api/v1/campaigns/{scored['campaign']}/policies/current",
        f"/api/v1/communications/{scored['communication']}",
        f"/api/v1/communications/{scored['communication']}/assessments",
        f"/api/v1/decisions/{scored['decision']}",
        f"/api/v1/customers/{scored['mid']}",
        f"/api/v1/reviews/{scored['review']}",
        f"/api/v1/identity-conflicts/{scored['conflict']}",
        f"/api/v1/contact-attempts/{scored['attempt']}",
        f"/api/v1/contact-attempts/summary?customer={scored['mid']}",
        f"/api/v1/batches/{scored['batch']}",
        f"/api/v1/batches/{scored['batch']}/records",
        f"/api/v1/campaigns/{scored['campaign']}/shadow-rules",
        f"/api/v1/communications/{scored['communication']}/shadow-assessments",
    )
    for url in detail_urls:
        assert owner_client.get(url).status_code == 200, url
        assert outsider_client.get(url).status_code == 404, url


def test_an_import_naming_another_organizations_mid_writes_nothing(
    outsider_client: Client, scored: dict[str, str]
) -> None:
    outsider = Membership.objects.select_related("org").get(user__email="outsider@example.com")
    create_product(actor=outsider, code="gold-card", name="Gold Card")
    body = {
        "attempts": [
            {
                "event_id": "iso-2",
                "occurred_at": "2026-10-30T09:00:00+00:00",
                "channel": "call",
                "outcome": "connected",
                "customer": {"mid": scored["mid"]},
                "product_code": "gold-card",
            }
        ]
    }
    before = ContactAttempt.objects.count()

    res = outsider_client.post("/api/v1/contact-attempts", body, "application/json")

    assert res.status_code == 200, res.json()
    [result] = res.json()["data"]["results"]
    assert result["status"] == "rejected"
    assert result["problems"] == [{"field": "mid", "message": "no customer holds this MID"}]
    assert ContactAttempt.objects.count() == before


def test_another_organizations_decision_cannot_be_reviewed_or_assigned(
    owner_client: Client, outsider_client: Client, scored: dict[str, str]
) -> None:
    body = {
        "kind": "decide",
        "decision_id": scored["queued_decision"],
        "verdict": "interested",
        "label": "INTERESTED",
    }
    assert outsider_client.post("/api/v1/reviews", body, "application/json").status_code == 404
    assignment = {"decision_id": scored["queued_decision"]}
    assert (
        outsider_client.put(
            "/api/v1/reviews/assignments", assignment, "application/json"
        ).status_code
        == 404
    )
    assert owner_client.get("/api/v1/reviews/summary").json()["data"]["open"] == 1
    assert outsider_client.get("/api/v1/reviews/summary").json()["data"] == {
        "open": 0,
        "unassigned": 0,
        "mine": 0,
        "overdue": 0,
        "conflicts_open": 0,
        "conflicts_unassigned": 0,
        "conflicts_mine": 0,
        "conflicts_overdue": 0,
    }
    assert _items(owner_client, f"/api/v1/reviews?decision_id={scored['queued_decision']}") == []


def test_another_organizations_decision_cannot_be_recomputed(
    owner_client: Client, outsider_client: Client, scored: dict[str, str]
) -> None:
    """Slice 4.8: the outsider owns its organization (`catalog.manage`), yet A's decision
    is not found; A's owner reaches it (a 409: the policy says what it says)."""
    url = f"/api/v1/decisions/{scored['decision']}/recompute"
    refused = outsider_client.post(url)
    assert refused.status_code == 404, refused.content
    own = owner_client.post(url)
    assert own.status_code == 409 and own.json()["error"]["code"] == "no_change"


def test_customer_filters_by_a_mid_both_organizations_use_are_scoped(
    owner_client: Client, outsider_client: Client, scored: dict[str, str]
) -> None:
    """MIDs are per organization: the outsider's first customer is also MID-000001, so a
    `customer` filter that found the merge group without the organization would show
    A's calls and decisions to the outsider."""
    res = outsider_client.post(
        "/api/v1/customers", {"phone": "+91 91000 00099"}, content_type="application/json"
    )
    assert res.status_code == 201 and res.json()["data"]["customer"]["mid"] == scored["mid"]

    for path in ("communications", "decisions"):
        url = f"/api/v1/{path}?customer={scored['mid']}"
        assert _items(owner_client, url), url
        assert _items(outsider_client, url) == [], url


def test_the_dashboard_summary_counts_nothing_of_another_organization(
    owner_client: Client, outsider_client: Client, full_summary: None
) -> None:
    """Every figure, each one above zero for A: a figure counted without the
    organization shows the outsider A's rows."""
    own = _data(owner_client, "/api/v1/dashboard/summary")
    counts = {figure: value for figure, value in own.items() if figure != "average_score"}
    assert counts == {
        "customers_decided": 5,
        "interested": 2,
        "not_interested": 1,
        "needs_review": 2,
        "opt_outs": 1,
        "communications_total": 7,
        "communications_pending": 1,
        "communications_scored": 5,
        "communications_failed": 1,
        "not_contacted": 1,
        "contacted": 1,
        "awaiting_decision": 2,
    }
    # A new figure fails above until `full_summary` gives A some of it: with none of it
    # in A, the outsider's zero would prove nothing.
    assert all(counts.values()) and own["average_score"] is not None

    other = _data(outsider_client, "/api/v1/dashboard/summary")
    assert other == {**dict.fromkeys(counts, 0), "average_score": None}


def test_dashboard_activity_counts_nothing_of_another_organization(
    owner_client: Client, outsider_client: Client, scored: dict[str, str]
) -> None:
    own = _data(owner_client, "/api/v1/dashboard/activity")
    assert sum(day["communications"] for day in own) == 4
    assert any(day["average_score"] is not None for day in own)

    other = _data(outsider_client, "/api/v1/dashboard/activity")
    assert len(other) == DEFAULT_ACTIVITY_DAYS  # zero-filled, one row per day
    assert [day["communications"] for day in other] == [0] * DEFAULT_ACTIVITY_DAYS
    assert [day["average_score"] for day in other] == [None] * DEFAULT_ACTIVITY_DAYS


def test_the_score_distribution_counts_nothing_of_another_organization(
    owner_client: Client, outsider_client: Client, scored: dict[str, str]
) -> None:
    own = _data(owner_client, "/api/v1/dashboard/score-distribution")
    assert sum(bucket["count"] for bucket in own) == 4

    other = _data(outsider_client, "/api/v1/dashboard/score-distribution")
    assert [bucket["count"] for bucket in other] == [0] * SCORE_BUCKETS


def test_members_are_only_the_organizations_own(
    owner_client: Client, outsider_client: Client
) -> None:
    def emails(client: Client) -> list[str]:
        members = _data(client, "/api/v1/orgs/current/members")
        return [member["user"]["email"] for member in members]

    assert emails(owner_client) == ["owner@example.com"]
    assert emails(outsider_client) == ["outsider@example.com"]


def test_audit_log_is_scoped(
    owner_client: Client, outsider_client: Client, scored: dict[str, str]
) -> None:
    """The outsider's trail holds exactly its own `org.created` event (its fixture creates
    the organization through `create_organization`) and none of A's subjects. Not in
    LIST_ENDPOINTS, which expects empty lists."""
    url = "/api/v1/orgs/current/audit-events"
    mine = _data(owner_client, url)["items"]
    theirs = _data(outsider_client, url)["items"]

    a_subjects = {item["subject_id"] for item in mine}
    assert {scored["product"], scored["campaign"], scored["communication"]} & a_subjects
    assert [(item["action"], item["subject_label"]) for item in theirs] == [
        ("org.created", "elsewhere")
    ]
    assert not a_subjects & {item["subject_id"] for item in theirs}


def test_the_customer_status_summary_counts_nothing_of_another_organization(
    owner_client: Client, outsider_client: Client, scored: dict[str, str]
) -> None:
    ours = _data(owner_client, "/api/v1/customer-status/summary")
    theirs = _data(outsider_client, "/api/v1/customer-status/summary")

    assert ours["total"] > 0
    assert theirs == dict.fromkeys(ours, 0)
    assert (
        _data(outsider_client, f"/api/v1/customer-status?customer={scored['mid']}")["items"] == []
    )


def test_another_organizations_conflict_cannot_be_resolved_or_merged(
    outsider_client: Client, scored: dict[str, str]
) -> None:
    resolved = outsider_client.post(
        "/api/v1/reviews",
        {"kind": "conflict", "conflict_id": scored["conflict"], "verdict": "not_actionable"},
        "application/json",
    )
    merged = outsider_client.post(
        f"/api/v1/customers/{scored['mid']}/merge",
        {"merged_mid": "MID-000002", "conflict_id": scored["conflict"]},
        "application/json",
    )

    assert resolved.status_code == 404 and merged.status_code == 404
    assert IdentityConflict.objects.get(pk=scored["conflict"]).status == "open"


def test_another_organizations_batch_takes_no_records_and_cannot_be_finalized(
    outsider_client: Client, scored: dict[str, str]
) -> None:
    body = {"records": [{"text": "Customer: Yes.", "customer": {"phone": "9100000011"}}]}
    added = outsider_client.post(
        f"/api/v1/batches/{scored['batch']}/records", body, "application/json"
    )
    assert added.status_code == 404, added.content
    finalized = outsider_client.post(f"/api/v1/batches/{scored['batch']}/finalize")
    assert finalized.status_code == 404, finalized.content
    cancelled = outsider_client.post(f"/api/v1/batches/{scored['batch']}/cancel")
    assert cancelled.status_code == 404, cancelled.content
    retried = outsider_client.post(f"/api/v1/batches/{scored['batch']}/retry")
    assert retried.status_code == 404, retried.content
    # The progress stream answers 404 before it opens (the owner's would stream).
    events = outsider_client.get(f"/api/v1/batches/{scored['batch']}/events")
    assert events.status_code == 404 and events["Content-Type"].startswith("application/json")
    assert BatchRecord.objects.filter(batch_id=scored["batch"]).count() == 1
    assert Batch.objects.get(pk=scored["batch"]).status == "open"


def test_the_communications_batch_filter_is_scoped(
    outsider_client: Client, owner: Membership, scored: dict[str, str]
) -> None:
    batch = Batch.objects.get(pk=scored["batch"])
    finalize_batch(actor=owner, batch_id=batch.pk)
    drain(batch)
    assert Communication.objects.filter(batch=batch).exists()
    assert _items(outsider_client, f"/api/v1/communications?batch_id={batch.pk}") == []


@pytest.fixture
def research(owner: Membership) -> dict[str, dict[str, str]]:
    """The project's benchmark and a run of it, and organization A's own dataset,
    version and run (ADR-0028): project rows are every organization's to read, a
    tenant's rows are its own."""
    project = register_frozen()
    tenant = tenant_dataset(owner.org)
    own, version = tenant.version.dataset, tenant.version
    return {
        "project": {
            "run": str(small_run(project).pk),
            "dataset": str(project.version.dataset_id),
            "version": str(project.version.pk),
        },
        "tenant": {
            "run": str(small_run(tenant, owner=owner.org).pk),
            "dataset": str(own.pk),
            "version": str(version.pk),
        },
    }


def _research_reads(ids: dict[str, str]) -> tuple[list[tuple[str, str]], list[str]]:
    """Each list with the id its items must hold, and each detail."""
    lists = [
        ("/api/v1/experiments/runs", ids["run"]),
        ("/api/v1/datasets", ids["dataset"]),
        (f"/api/v1/datasets/{ids['dataset']}/versions", ids["version"]),
    ]
    details = [
        f"/api/v1/experiments/runs/{ids['run']}",
        f"/api/v1/datasets/versions/{ids['version']}",
    ]
    return lists, details


def _ids(client: Client, url: str) -> set[str]:
    return {str(item["id"]) for item in _items(client, url)}  # type: ignore[index]


def test_project_research_rows_are_visible_to_every_organization(
    owner_client: Client, outsider_client: Client, research: dict[str, dict[str, str]]
) -> None:
    lists, details = _research_reads(research["project"])

    for client in (owner_client, outsider_client):
        for url, wanted in lists:
            assert wanted in _ids(client, url), url
        for url in details:
            assert client.get(url).status_code == 200, url


def test_an_organizations_research_rows_are_its_own(
    owner_client: Client, outsider_client: Client, research: dict[str, dict[str, str]]
) -> None:
    lists, details = _research_reads(research["tenant"])

    for url, wanted in lists[:2]:
        assert wanted in _ids(owner_client, url), url
        assert wanted not in _ids(outsider_client, url), url
    versions, own = lists[2]
    assert own in _ids(owner_client, versions)
    assert outsider_client.get(versions).status_code == 404  # another's dataset: not found
    for url in details:
        assert owner_client.get(url).status_code == 200, url
        assert outsider_client.get(url).status_code == 404, url


def test_the_hypotheses_are_the_projects_for_every_organization(
    owner_client: Client, outsider_client: Client, research: dict[str, dict[str, str]]
) -> None:
    """The summaries describe the project's committed runs (slice 4.12): an organization's
    own runs, recorded or not, change nothing in them, and every organization reads the
    same body."""
    url = "/api/v1/experiments/hypotheses"

    mine, theirs = _data(owner_client, url), _data(outsider_client, url)

    assert mine == theirs
    assert [item["id"] for item in mine["items"]] == ["H1", "H2", "H3"]
    assert research["tenant"]["run"] not in str(mine)


def test_inbox_files_are_the_organizations_own(
    owner: Membership, owner_client: Client, outsider_client: Client
) -> None:
    """The inbox manifest (ADR-0027) lists the caller's organization's files only."""
    IngestedFile.objects.create(
        org=owner.org,
        key_sha256="0" * 64,
        etag="e",
        name="calls.csv",
        size=1,
        modified_at=timezone.now(),
        status=IngestedFileStatus.SKIPPED,
        reason="test",
    )
    url = "/api/v1/orgs/current/inbox/files"
    assert [item["name"] for item in _data(owner_client, url)["items"]] == ["calls.csv"]
    assert _items(outsider_client, url) == []


@pytest.fixture
def annotation(owner: Membership, product: Product) -> dict[str, str]:
    """Organization A's annotation (ADR-0029): an open task with an agreed item and an
    open one, a closed task over three calls (one per split), and a dataset with a
    version cut from it."""
    Organization.objects.filter(pk=owner.org_id).update(data_origin="synthetic")
    calls(owner, CALLS[:5])
    second = reviewer(owner.org)
    open_task = task_over(owner, 2, name="open", not_in_other_task=True)
    agreed, waiting = items_of(open_task)
    for annotator in (owner, second):
        record_annotation(
            actor=annotator, task_id=open_task.pk, item_id=agreed.pk, label="UNCERTAIN"
        )
    closed_task = task_over(owner, 3, name="closed", not_in_other_task=True)
    label_all(closed_task, owner, ["INTERESTED"] * 3)
    label_all(closed_task, second, ["INTERESTED"] * 3)
    close_task(actor=owner, task_id=closed_task.pk)
    dataset = create_dataset(actor=owner, name="acme-labelled")
    version = cut_version(
        actor=owner, dataset_id=dataset.pk, request=VersionRequest(task_ids=(closed_task.pk,))
    )
    return {
        "task": str(open_task.pk),
        "agreed": str(agreed.pk),
        "waiting": str(waiting.pk),
        "closed_task": str(closed_task.pk),
        "dataset": str(dataset.pk),
        "version": str(version.pk),
    }


def test_annotation_rows_are_the_organizations_own(
    owner_client: Client, outsider_client: Client, annotation: dict[str, str]
) -> None:
    task = annotation["task"]
    assert annotation["task"] in _ids(owner_client, "/api/v1/annotation-tasks")
    assert _items(outsider_client, "/api/v1/annotation-tasks") == []
    assert annotation["dataset"] in _ids(owner_client, "/api/v1/datasets")
    assert annotation["dataset"] not in _ids(outsider_client, "/api/v1/datasets")
    details = [
        f"/api/v1/annotation-tasks/{task}",
        f"/api/v1/annotation-tasks/{task}/items",
        f"/api/v1/annotation-tasks/{task}/items/{annotation['agreed']}",
        f"/api/v1/annotation-tasks/{task}/agreement",
        f"/api/v1/annotation-tasks/{task}/next",
        f"/api/v1/datasets/{annotation['dataset']}/versions",
        f"/api/v1/datasets/versions/{annotation['version']}",
    ]
    for url in details:
        assert owner_client.get(url).status_code == 200, url
        assert outsider_client.get(url).status_code == 404, url
    assert _items(owner_client, f"/api/v1/annotation-tasks/{task}/items")


def test_another_organizations_annotation_cannot_be_written(
    outsider_client: Client, annotation: dict[str, str]
) -> None:
    task, item = annotation["task"], annotation["waiting"]
    body = {"label": "INTERESTED"}
    writes = [
        (f"/api/v1/annotation-tasks/{task}/items/{item}/annotations", body),
        (f"/api/v1/annotation-tasks/{task}/items/{annotation['agreed']}/adjudication", body),
        (f"/api/v1/annotation-tasks/{task}/close", {}),
        (f"/api/v1/datasets/{annotation['dataset']}/versions", {}),
        (f"/api/v1/datasets/{annotation['dataset']}/versions/preview", {}),
    ]
    for url, payload in writes:
        response = outsider_client.post(url, payload, "application/json")
        assert response.status_code == 404, (url, response.content)
    own = outsider_client.post("/api/v1/datasets", {"name": "elsewhere-calls"}, "application/json")
    own_id = own.json()["data"]["id"]
    naming_a_task = outsider_client.post(
        f"/api/v1/datasets/{own_id}/versions",
        {"task_ids": [annotation["closed_task"]]},
        "application/json",
    )
    assert naming_a_task.status_code == 404
    assert AnnotationItem.objects.get(pk=uuid.UUID(item)).state == "open"
    assert not Annotation.objects.filter(item_id=uuid.UUID(item)).exists()


def test_no_organization_writes_a_project_dataset(
    owner_client: Client, outsider_client: Client, annotation: dict[str, str]
) -> None:
    """The project's datasets are every organization's to read and none's to write."""
    project = register_frozen().version.dataset
    body = {"task_ids": [annotation["closed_task"]]}
    for client in (owner_client, outsider_client):
        assert str(project.pk) in _ids(client, "/api/v1/datasets")
        response = client.post(f"/api/v1/datasets/{project.pk}/versions", body, "application/json")
        assert response.status_code == 404
        preview = f"/api/v1/datasets/{project.pk}/versions/preview"
        assert client.post(preview, body, "application/json").status_code == 404
    assert project.versions.count() == 1


@pytest.fixture
def models(owner: Membership, tmp_path: Path) -> dict[str, str]:
    """The project's built-in and organization A's own model version (ADR-0030), each
    with a promotion row, so their histories hold something to hide or show."""
    sync_registry()
    zeroshot = ModelVersion.objects.get(name="zeroshot")
    set_status(model=zeroshot, enable=False, reason="Disabled to give it a history")
    own = promoted(owner, candidate(owner, tmp_path))
    return {"project": str(zeroshot.pk), "tenant": str(own.pk)}


def _model_reads(model_id: str) -> tuple[str, list[str]]:
    return "/api/v1/models", [f"/api/v1/models/{model_id}", f"/api/v1/models/{model_id}/promotions"]


def test_the_projects_models_are_visible_to_every_organization(
    owner_client: Client, outsider_client: Client, models: dict[str, str]
) -> None:
    listing, details = _model_reads(models["project"])
    for client in (owner_client, outsider_client):
        assert models["project"] in _ids(client, listing)
        for url in details:
            assert client.get(url).status_code == 200, url
        history = _items(client, f"/api/v1/models/{models['project']}/promotions")
        # The history shows, but an operator's reason is staff's text: no organization
        # reads it (it is blank).
        assert history and all(row["reason"] == "" for row in history)  # type: ignore[index]


def test_calibrations_are_seen_with_their_model_only(
    owner_client: Client, outsider_client: Client, models: dict[str, str]
) -> None:
    """A built-in's calibration is the project's, every organization's to read; an
    organization's model's is its own: another organization sees neither it nor the
    flag that it exists (ADR-0031)."""
    baseline = ModelVersion.objects.owned_by(None).get(name="baseline")
    tenant = ModelVersion.objects.get(pk=models["tenant"])
    for model in (baseline, tenant):
        calibrate(model, {"a": 4.0, "b": -2.0}, method="platt")
    for client in (owner_client, outsider_client):
        [card] = client.get(f"/api/v1/models/{baseline.pk}").json()["data"]["calibrations"]
        assert card["params"] == {"a": 4.0, "b": -2.0}
        flags = {row["id"]: row["calibrated"] for row in _items_of(client, "/api/v1/models")}
        assert flags[str(baseline.pk)] is True
    assert owner_client.get(f"/api/v1/models/{tenant.pk}").json()["data"]["calibrations"]
    assert outsider_client.get(f"/api/v1/models/{tenant.pk}").status_code == 404
    assert str(tenant.pk) not in {row["id"] for row in _items_of(outsider_client, "/api/v1/models")}


def _items_of(client: Client, url: str) -> list[dict[str, object]]:
    response = client.get(url)
    assert response.status_code == 200, response.content
    return response.json()["data"]  # type: ignore[no-any-return]


def test_an_organizations_models_are_its_own(
    owner_client: Client, outsider_client: Client, models: dict[str, str]
) -> None:
    listing, details = _model_reads(models["tenant"])
    assert models["tenant"] in _ids(owner_client, listing)
    assert models["tenant"] not in _ids(outsider_client, listing)
    for url in details:
        assert owner_client.get(url).status_code == 200, url
        assert outsider_client.get(url).status_code == 404, url
    # Its own promotions' reasons are the organization's to read.
    [promotion] = _items(owner_client, f"/api/v1/models/{models['tenant']}/promotions")
    assert promotion["reason"] == REASON  # type: ignore[index]
    # Its campaigns' filter answers nothing of it either.
    url = f"/api/v1/campaigns?model_version_id={models['tenant']}"
    assert _items(outsider_client, url) == []


def _comparisons(model_id: str, campaign_id: str) -> list[str]:
    scope = f"campaign_id={campaign_id}"
    return [
        f"/api/v1/models/{model_id}/comparison?{scope}",
        f"/api/v1/models/{model_id}/comparison/disagreements?{scope}",
    ]


def test_a_comparison_reads_a_model_the_caller_may_read_on_its_own_campaign(
    owner_client: Client,
    outsider_client: Client,
    models: dict[str, str],
    scored: dict[str, str],
) -> None:
    """The comparison (ADR-0032) is the experiments slice's read of the registry's rows:
    the project's model compares on either organization's own campaign; A's model on A's
    campaign only; and A's campaign is not found for B, whatever model it names."""
    theirs = create_product(
        actor=Membership.objects.select_related("org", "user").get(org__slug="elsewhere"),
        code="silver-card",
        name="Silver Card",
    )
    elsewhere = Campaign.objects.get(product=theirs, is_default=True)
    for url in _comparisons(models["project"], scored["campaign"]):
        assert owner_client.get(url).status_code == 200, url
        assert outsider_client.get(url).status_code == 404, url  # A's campaign
    for url in _comparisons(models["project"], str(elsewhere.pk)):
        assert outsider_client.get(url).status_code == 200, url  # the project's model
    for url in _comparisons(models["tenant"], scored["campaign"]):
        assert owner_client.get(url).status_code == 200, url
    for url in _comparisons(models["tenant"], str(elsewhere.pk)):
        assert outsider_client.get(url).status_code == 404, url  # A's model


def test_another_organizations_campaign_takes_no_shadow_rule(
    owner: Membership, outsider_client: Client, models: dict[str, str], scored: dict[str, str]
) -> None:
    rules = f"/api/v1/campaigns/{scored['campaign']}/shadow-rules"
    body = {"model_version_id": models["project"]}
    assert outsider_client.post(rules, body, "application/json").status_code == 404
    own = create_shadow_rule(
        actor=owner,
        campaign=Campaign.objects.get(pk=scored["campaign"]),
        model_version_id=uuid.UUID(models["tenant"]),
    )
    assert outsider_client.delete(f"{rules}/{own.pk}").status_code == 404
    assert ShadowRule.objects.get(pk=own.pk).enabled


def test_another_organizations_case_task_customer_and_campaign_cannot_be_named(
    owner: Membership, owner_client: Client, outsider_client: Client, product: Product
) -> None:
    """A case (slice 4.9) names a task, a customer and a campaign: each is the
    organization's own, so another organization's is not found, whichever side names it."""
    from support.cases import add, case_task, month, monthly

    october = month(owner, monthly(owner, product), 0)
    task = case_task(owner)
    item = add(owner, task, october)
    body = {
        "kind": "case",
        "customer_id": str(october.customer_id),
        "campaign_id": str(october.campaign.pk),
        "window_id": "2026-10",
    }
    theirs = outsider_client.post(
        "/api/v1/annotation-tasks",
        {"name": "Elsewhere cases", "kind": "case", "label_rule": "wts-case-rule-1"},
        "application/json",
    )
    assert theirs.status_code == 201, theirs.content
    their_task = theirs.json()["data"]["id"]

    for client, url in (
        (outsider_client, f"/api/v1/annotation-tasks/{task.pk}/items"),  # A's task
        (outsider_client, f"/api/v1/annotation-tasks/{their_task}/items"),  # A's case
    ):
        response = client.post(url, body, "application/json")
        assert response.status_code == 404, (url, response.content)
    for url in (
        f"/api/v1/annotation-tasks/{task.pk}/items/{item.pk}",
        f"/api/v1/annotation-tasks/{task.pk}/next",
    ):
        assert owner_client.get(url).status_code == 200, url
        assert outsider_client.get(url).status_code == 404, url
    assert AnnotationItem.objects.filter(kind="case").count() == 1


@pytest.mark.usefixtures("llm_enabled")
def test_llm_credentials_consents_and_scorers_are_the_organizations_own(
    owner: Membership, owner_client: Client, outsider_client: Client, provider: Provider
) -> None:
    """ADR-0036: each list is the caller's organization's, and another organization's
    credential cannot be revoked, tested or named by a scorer (404, 422: no existence
    signal); its LLM scorer is not found."""
    consent(owner)
    chosen = credential(owner)
    model = llm_model(owner, chosen)
    lists = ("/api/v1/orgs/current/llm-credentials",)
    for url in lists:
        assert _items(owner_client, url), url
        assert _items(outsider_client, url) == [], url
    assert _data(owner_client, "/api/v1/orgs/current/egress-consents")["items"]
    assert _data(outsider_client, "/api/v1/orgs/current/egress-consents")["items"] == []

    base = f"/api/v1/orgs/current/llm-credentials/{chosen.pk}"
    assert outsider_client.delete(base).status_code == 404
    assert outsider_client.post(f"{base}/test").status_code == 404
    named = outsider_client.post(
        "/api/v1/models/llm",
        {"credential_id": str(chosen.pk), "name": "stolen-llm", "version": "v1"},
        "application/json",
    )
    assert named.status_code == 422, named.content
    assert owner_client.get(f"/api/v1/models/{model.pk}").status_code == 200
    assert outsider_client.get(f"/api/v1/models/{model.pk}").status_code == 404
    assert provider.requests == []
    assert ProviderCredential.objects.get(pk=chosen.pk).status == "active"


# ---- backfills (ADR-0036, slice 4.11) -------------------------------------------------------


@pytest.fixture
def _cache_for_candidates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return model_cache(monkeypatch, tmp_path)


@pytest.mark.usefixtures("llm_enabled", "clean_queue")
@pytest.mark.usefixtures("_cache_for_candidates")
def test_backfills_are_the_organizations_own(
    owner: Membership,
    owner_client: Client,
    outsider_client: Client,
    product: Product,
    tmp_path: Path,
) -> None:
    """A backfill, its progress, its list and its cancel belong to the organization that
    started it: another organization gets 404 on each. A model version of another
    organization, and a campaign of another, are not found; the project's own versions
    (a built-in's row) are readable by both, and each organization's backfills of one are its
    own."""
    model = candidate(owner, tmp_path)
    past = scored_past(owner, product, [INTERESTED, INTERESTED])
    decided = past.calls[0].assessments.get().model_version_id
    builtin = ModelVersion.objects.filter(org__isnull=True).exclude(pk=decided).first()
    assert builtin is not None  # a built-in the call was not decided by

    def body(**fields: object) -> dict[str, object]:
        return {
            "campaign_id": str(past.campaign.pk),
            "range_from": past.start.isoformat(),
            "range_to": past.end.isoformat(),
            "limit": 10,
            "mode": "jobs",
            **fields,
        }

    def start(client: Client, chosen: ModelVersion, **fields: object) -> Any:
        base = f"/api/v1/models/{chosen.pk}/backfills"
        token = client.post(f"{base}/estimate", body(**fields), "application/json")
        assert token.status_code == 200, token.content
        return client.post(
            base,
            {**body(**fields), "count_token": token.json()["data"]["count_token"]},
            "application/json",
        )

    started = start(owner_client, model)
    assert started.status_code == 201, started.content
    mine = started.json()["data"]["id"]

    # Another organization's backfill: not found, however it is asked.
    assert outsider_client.get(f"/api/v1/backfills/{mine}").status_code == 404
    assert outsider_client.post(f"/api/v1/backfills/{mine}/cancel").status_code == 404
    assert outsider_client.get(f"/api/v1/models/{model.pk}/backfills").status_code == 404
    # Another organization's model version and campaign: not found.
    base = f"/api/v1/models/{model.pk}/backfills"
    assert outsider_client.post(f"{base}/estimate", body(), "application/json").status_code == 404
    elsewhere = outsider_client.post(
        f"/api/v1/models/{builtin.pk}/backfills/estimate", body(), "application/json"
    )
    assert elsewhere.status_code == 404  # the project's version is readable; the campaign is not
    assert ModelVersion.objects.filter(pk=builtin.pk).exists()
    # The project's own version: the owner may backfill it, and the outsider never sees that.
    shared = start(owner_client, builtin)
    assert shared.status_code == 201, shared.content
    listed = _data(owner_client, f"/api/v1/models/{builtin.pk}/backfills")["items"]
    assert [item["id"] for item in listed] == [shared.json()["data"]["id"]]
    assert _items(outsider_client, f"/api/v1/models/{builtin.pk}/backfills") == []
    assert Backfill.objects.filter(org=owner.org).count() == 2
    assert owner_client.get(f"/api/v1/backfills/{mine}").status_code == 200

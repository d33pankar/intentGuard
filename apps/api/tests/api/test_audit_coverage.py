"""Every write the API offers is audited, or says why not (ADR-0016).

The maps below hold every POST, PATCH, PUT and DELETE operation of the OpenAPI
document: an audited one with the events it must write, in order, and the rest with a
reason. A new mutating endpoint fails CI until it joins one map; each later slice
extends both. Each audited operation then runs once through the API, and exactly its
events must appear, with its actor and subject.
"""

from __future__ import annotations

import json
import tempfile
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from intentguard.accounts.models import User
from intentguard.api.v1 import api
from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import add_policy_version, create_campaign, create_shadow_rule
from intentguard.communications.models import BatchRecord
from intentguard.communications.services import (
    BatchDefaults,
    IngestRequest,
    create_batch,
    ingest,
    mark_record_failed,
)
from intentguard.contacts.services import COLUMNS
from intentguard.core.tabular import write_csv
from intentguard.customers.models import Customer
from intentguard.customers.services import IdentityConflictError, resolve_customer
from intentguard.datasets.models import AnnotationItem, AnnotationTask
from intentguard.datasets.services import (
    TaskSelection,
    close_task,
    create_dataset,
    create_task,
    record_annotation,
)
from intentguard.decisions.models import Decision
from intentguard.decisions.services import process_communication
from intentguard.domain.batch_files import RecordFields
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs.models import Membership, Organization, Role
from intentguard.orgs.services import create_api_key, invite_member
from intentguard.reviews.services import assign, record_conflict_review
from support.backfills import scored_past
from support.llm import BASE_URL as LLM_URL
from support.llm import HOST as LLM_HOST
from support.llm import consent as llm_consent
from support.llm import credential as llm_credential
from support.llm import llm_model
from support.models import candidate, evaluation_run, promoted

# The LLM writes need a key, the allowlist and a provider (ADR-0036): the mocked one.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("llm_enabled", "provider")]

MUTATING = {"post", "patch", "put", "delete"}
PROMOTION_REASON = "Measured on val; the reason stays out of the trail."
TRANSCRIPT = "Agent: Calling about your card. Customer: Yes, send me the details."
PASSWORD = "a-long-enough-password"

AUDITED: dict[str, tuple[str, ...]] = {
    "orgs_create": ("org.created",),
    "orgs_update": ("org.updated",),
    "members_set_role": ("member.role_changed",),
    "members_remove": ("member.removed",),
    "invitations_create": ("invitation.created",),
    "invitations_revoke": ("invitation.revoked",),
    "invitations_accept": ("invitation.accepted",),
    "api_keys_create": ("api_key.created",),
    "api_keys_revoke": ("api_key.revoked",),
    "products_create": ("product.created",),
    "products_update": ("product.updated",),
    "campaigns_create": ("campaign.created",),
    "campaigns_update": ("campaign.updated",),
    "policies_create": ("policy.version_created",),
    "customers_resolve": ("customer.created",),
    "customers_update": ("customer.updated",),
    "customers_add_identifier": ("identifier.added",),
    "communications_create": ("customer.created", "communication.ingested"),
    "communications_upload": ("customer.created", "communication.ingested"),
    "reviews_assign": ("review.assigned",),
    "reviews_unassign": ("review.unassigned",),
    "reviews_create": ("review.recorded",),
    "contact_attempts_create": ("contact_attempts.recorded",),
    "contact_attempts_import": ("contact_attempts.recorded",),
    "customers_merge": ("customer.merged",),
    "batches_create": ("batch.created",),
    "batches_upload": ("batch.created", "batch.finalized"),
    "batches_records_add": ("batch.records_added",),
    "batches_finalize": ("batch.finalized",),
    "batches_cancel": ("batch.cancelled",),
    "batches_retry": ("batch.retried",),
    "inbox_scan": ("inbox.scan_requested",),
    "datasets_create": ("dataset.created",),
    "dataset_versions_create": ("dataset_version.created",),
    "annotation_tasks_create": ("annotation_task.created",),
    "annotation_tasks_close": ("annotation_task.closed",),
    "annotation_items_create": ("annotation_item.created",),
    "annotations_create": ("annotation.recorded",),
    "adjudications_create": ("annotation.adjudicated",),
    "models_promote": ("model.promoted",),
    "models_demote": ("model.demoted",),
    "shadow_rules_create": ("shadow.started",),
    "shadow_rules_stop": ("shadow.stopped",),
    "decisions_recompute": ("decision.recomputed",),
    "llm_credentials_create": ("llm_credential.created",),
    "llm_credentials_revoke": ("llm_credential.revoked",),
    "llm_credentials_test": ("llm_credential.tested",),
    "egress_consents_grant": ("egress_consent.granted",),
    "egress_consents_revoke": ("egress_consent.revoked",),
    "llm_scorers_create": ("model.registered",),
    "backfills_create": ("backfill.started",),
    "backfills_cancel": ("backfill.cancelled",),
}
NOT_AUDITED: dict[str, str] = {
    "me_set_active_org": "a session preference, not a change to the organization",
    "invitations_lookup": "writes nothing; a POST only so that the token travels in the body",
    "communications_extract": "a preview: it stores nothing",
    "dataset_versions_preview": "a dry run of a cut: it writes nothing",
    "backfills_estimate": "a dry run of a backfill: it counts and writes nothing",
}


def test_every_mutating_operation_is_audited_or_says_why_not() -> None:
    schema = api.get_openapi_schema()
    mutating = {
        operation["operationId"]
        for methods in schema["paths"].values()
        for method, operation in methods.items()
        if method in MUTATING
    }
    assert not set(AUDITED) & set(NOT_AUDITED)
    assert mutating == set(AUDITED) | set(NOT_AUDITED)


# ---- one run per audited operation ------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Ran:
    """What a scenario's request did: the subject it acted on, and who acted."""

    subject_type: str
    subject_id: uuid.UUID
    actor_kind: str = "member"
    org: Organization | None = None  # the organization the events belong to, when not A


@dataclass(frozen=True, slots=True)
class World:
    owner: Membership
    analyst: Membership
    client: Client  # the owner's session
    product: Product
    campaign: Campaign


def _ok(response: object, *codes: int) -> dict[str, object]:
    status = response.status_code  # type: ignore[attr-defined]
    assert status in codes, response.content  # type: ignore[attr-defined]
    body = response.json()  # type: ignore[attr-defined]
    return body.get("data") or {}


def _id(data: dict[str, object]) -> uuid.UUID:
    return uuid.UUID(str(data["id"]))


def _communication_id(data: dict[str, object]) -> uuid.UUID:
    return _id(data["communication"])  # type: ignore[arg-type]


type Act = Callable[[], Ran]


def _post(client: Client, url: str, body: Mapping[str, object]) -> object:
    return client.post(url, body, "application/json")


def _patch(client: Client, url: str, body: Mapping[str, object]) -> object:
    return client.patch(url, body, "application/json")


def _customer(world: World) -> Customer:
    return resolve_customer(actor=world.owner, phone="+91 98765 40000").customer


def _orgs_create(world: World) -> Act:
    def act() -> Ran:
        data = _ok(_post(world.client, "/api/v1/orgs", {"name": "Beta", "slug": "beta"}), 201)
        org = Organization.objects.get(pk=_id(data))
        return Ran("organization", org.pk, org=org)

    return act


def _orgs_update(world: World) -> Act:
    def act() -> Ran:
        _ok(_patch(world.client, "/api/v1/orgs/current", {"retention_days": 30}), 200)
        return Ran("organization", world.owner.org_id)

    return act


def _members_set_role(world: World) -> Act:
    def act() -> Ran:
        url = f"/api/v1/orgs/current/members/{world.analyst.pk}"
        _ok(_patch(world.client, url, {"role": "reviewer"}), 200)
        return Ran("membership", world.analyst.pk)

    return act


def _members_remove(world: World) -> Act:
    def act() -> Ran:
        response = world.client.delete(f"/api/v1/orgs/current/members/{world.analyst.pk}")
        assert response.status_code == 204, response.content
        return Ran("membership", world.analyst.pk)

    return act


def _invitations_create(world: World) -> Act:
    def act() -> Ran:
        body = {"email": "new@example.com", "role": "analyst"}
        return Ran(
            "invitation",
            _id(_ok(_post(world.client, "/api/v1/orgs/current/invitations", body), 201)),
        )

    return act


def _invitations_revoke(world: World) -> Act:
    issued = invite_member(actor=world.owner, email="new@example.com", role="analyst")

    def act() -> Ran:
        response = world.client.delete(f"/api/v1/orgs/current/invitations/{issued.invitation.pk}")
        assert response.status_code == 204, response.content
        return Ran("invitation", issued.invitation.pk)

    return act


def _invitations_accept(world: World) -> Act:
    issued = invite_member(actor=world.owner, email="new@example.com", role="analyst")

    def act() -> Ran:
        body = {"token": issued.token, "password": PASSWORD, "display_name": "New"}
        _ok(_post(Client(), "/api/v1/invitations/accept", body), 200)
        return Ran("invitation", issued.invitation.pk)

    return act


def _api_keys_create(world: World) -> Act:
    def act() -> Ran:
        body = {"name": "crm", "scopes": ["communications.ingest"]}
        data = _ok(_post(world.client, "/api/v1/orgs/current/api-keys", body), 201)
        return Ran("api_key", _id(data))

    return act


def _api_keys_revoke(world: World) -> Act:
    key = create_api_key(actor=world.owner, name="crm", scopes=[]).api_key

    def act() -> Ran:
        response = world.client.delete(f"/api/v1/orgs/current/api-keys/{key.pk}")
        assert response.status_code == 204, response.content
        return Ran("api_key", key.pk)

    return act


def _products_create(world: World) -> Act:
    def act() -> Ran:
        body = {"code": "silver-card", "name": "Silver Card"}
        return Ran("product", _id(_ok(_post(world.client, "/api/v1/products", body), 201)))

    return act


def _products_update(world: World) -> Act:
    def act() -> Ran:
        url = f"/api/v1/products/{world.product.pk}"
        _ok(_patch(world.client, url, {"name": "Gold Card Plus"}), 200)
        return Ran("product", world.product.pk)

    return act


def _campaigns_create(world: World) -> Act:
    def act() -> Ran:
        body = {"product_id": str(world.product.pk), "name": "Q1"}
        return Ran("campaign", _id(_ok(_post(world.client, "/api/v1/campaigns", body), 201)))

    return act


def _campaigns_update(world: World) -> Act:
    def act() -> Ran:
        url = f"/api/v1/campaigns/{world.campaign.pk}"
        _ok(_patch(world.client, url, {"status": "paused"}), 200)
        return Ran("campaign", world.campaign.pk)

    return act


def _policies_create(world: World) -> Act:
    def act() -> Ran:
        url = f"/api/v1/campaigns/{world.campaign.pk}/policies"
        return Ran("policy", _id(_ok(_post(world.client, url, {"threshold": 0.55}), 201)))

    return act


def _customers_resolve(world: World) -> Act:
    def act() -> Ran:
        data = _ok(_post(world.client, "/api/v1/customers", {"phone": "+91 98765 41111"}), 201)
        return Ran("customer", uuid.UUID(str(data["customer"]["id"])))  # type: ignore[index]

    return act


def _customers_update(world: World) -> Act:
    customer = _customer(world)

    def act() -> Ran:
        url = f"/api/v1/customers/{customer.mid}"
        _ok(_patch(world.client, url, {"full_name": "Asha Rao"}), 200)
        return Ran("customer", customer.pk)

    return act


def _customers_add_identifier(world: World) -> Act:
    customer = _customer(world)

    def act() -> Ran:
        url = f"/api/v1/customers/{customer.mid}/identifiers"
        _ok(_post(world.client, url, {"kind": "email", "value": "asha@example.com"}), 201)
        return Ran("customer", customer.pk)

    return act


def _communications_create(world: World) -> Act:
    secret = create_api_key(actor=world.owner, name="crm", scopes=[]).secret

    def act() -> Ran:
        key_client = Client(HTTP_AUTHORIZATION=f"Bearer {secret}")
        body = {
            "product_code": "gold-card",
            "customer": {"phone": "+91 98765 42222"},
            "text": TRANSCRIPT,
        }
        data = _ok(_post(key_client, "/api/v1/communications", body), 202)
        return Ran("communication", _communication_id(data), actor_kind="api_key")

    return act


def _communications_upload(world: World) -> Act:
    def act() -> Ran:
        upload = SimpleUploadedFile("call.txt", TRANSCRIPT.encode(), content_type="text/plain")
        form = {"file": upload, "product_code": "gold-card", "phone": "+91 98765 43333"}
        return Ran(
            "communication",
            _communication_id(_ok(world.client.post("/api/v1/communications/upload", form), 202)),
        )

    return act


def _in_review_decision(world: World) -> Decision:
    """A bare reply, scored inline: the guard sends it to review."""
    communication = ingest(
        actor=world.owner,
        request=IngestRequest(
            text="Agent: Can you hear me? Customer: Yes.",
            product_code="gold-card",
            phone="+91 98765 44444",
        ),
    ).communication
    outcome = process_communication(communication.pk)
    assert outcome.decision is not None
    return outcome.decision


def _decisions_recompute(world: World) -> Act:
    """A decision the campaign's next policy version decides otherwise (slice 4.8)."""
    decision = _in_review_decision(world)
    campaign = Campaign.objects.get(pk=decision.campaign_id)
    add_policy_version(campaign=campaign, created_by=world.owner.user, threshold=0.45)

    def act() -> Ran:
        url = f"/api/v1/decisions/{decision.pk}/recompute"
        return Ran("decision", _id(_ok(world.client.post(url), 201)))

    return act


def _reviews_assign(world: World) -> Act:
    decision = _in_review_decision(world)

    def act() -> Ran:
        response = world.client.put(
            "/api/v1/reviews/assignments", {"decision_id": str(decision.pk)}, "application/json"
        )
        return Ran("review_assignment", _id(_ok(response, 200)))

    return act


def _reviews_unassign(world: World) -> Act:
    decision = _in_review_decision(world)
    assignment = assign(actor=world.owner, decision_id=decision.pk, assignee_membership_id=None)

    def act() -> Ran:
        response = world.client.delete(f"/api/v1/reviews/assignments/{assignment.pk}")
        assert response.status_code == 204, response.content
        return Ran("review_assignment", assignment.pk)

    return act


def _reviews_create(world: World) -> Act:
    decision = _in_review_decision(world)

    def act() -> Ran:
        body = {
            "kind": "decide",
            "decision_id": str(decision.pk),
            "verdict": "not_interested",
            "label": "DISENGAGED",
            "note": "Only confirmed hearing us",
        }
        return Ran("review", _id(_ok(_post(world.client, "/api/v1/reviews", body), 201)))

    return act


def _attempt_row(event_id: str, mid: str) -> dict[str, object]:
    return {
        "event_id": event_id,
        "occurred_at": "2026-10-30T09:00:00+00:00",
        "channel": "call",
        "outcome": "connected",
        "mid": mid,
        "product_code": "gold-card",
    }


def _contact_attempts_create(world: World) -> Act:
    """A known MID, so that the request creates no customer: one event, the import's."""
    customer = _customer(world)

    def act() -> Ran:
        attempt = {**_attempt_row("audit-1", customer.mid), "customer": {"mid": customer.mid}}
        del attempt["mid"]
        data = _ok(_post(world.client, "/api/v1/contact-attempts", {"attempts": [attempt]}), 200)
        assert data["created"] == 1
        return Ran("contact_import", uuid.UUID(str(data["import_id"])))

    return act


def _contact_attempts_import(world: World) -> Act:
    customer = _customer(world)

    def act() -> Ran:
        upload = SimpleUploadedFile(
            "attempts.csv", write_csv(COLUMNS, [_attempt_row("audit-2", customer.mid)])
        )
        data = _ok(world.client.post("/api/v1/contact-attempts/import", {"file": upload}), 200)
        assert data["created"] == 1
        return Ran("contact_import", uuid.UUID(str(data["import_id"])))

    return act


def _customers_merge(world: World) -> Act:
    """Two customers, their conflict resolved as the same customer (the setup's events);
    the merge itself writes its one event, no other conflict being open."""
    a = resolve_customer(
        actor=world.owner, phone="+91 98765 41111", email="m1@example.com"
    ).customer
    b = resolve_customer(
        actor=world.owner, phone="+91 98765 42222", email="m2@example.com"
    ).customer
    with pytest.raises(IdentityConflictError) as refused:
        resolve_customer(actor=world.owner, phone="+91 98765 41111", email="m2@example.com")
    conflict = refused.value.conflict
    record_conflict_review(
        actor=world.owner, conflict_id=conflict.pk, verdict="same_customer", survivor_mid=a.mid
    )

    def act() -> Ran:
        body = {"merged_mid": b.mid, "conflict_id": str(conflict.pk)}
        _ok(_post(world.client, f"/api/v1/customers/{a.mid}/merge", body), 200)
        return Ran("customer", a.pk)

    return act


BATCH_RECORD = {
    "text": TRANSCRIPT,
    "product_code": "gold-card",
    "customer": {"phone": "+91 98765 46666"},
}


def _batches_create(world: World) -> Act:
    secret = create_api_key(actor=world.owner, name="batch", scopes=[]).secret

    def act() -> Ran:
        key_client = Client(HTTP_AUTHORIZATION=f"Bearer {secret}")
        body = {"name": "Monday", "records": [BATCH_RECORD]}
        data = _ok(_post(key_client, "/api/v1/batches", body), 201)
        return Ran("batch", _id(data), actor_kind="api_key")

    return act


def _batches_upload(world: World) -> Act:
    def act() -> Ran:
        line = json.dumps(
            {"text": TRANSCRIPT, "product_code": "gold-card", "phone": "+91 98765 47777"}
        )
        upload = SimpleUploadedFile("calls.jsonl", (line + "\n").encode())
        data = _ok(world.client.post("/api/v1/batches/upload", {"file": upload}), 202)
        return Ran("batch", _id(data))

    return act


def _open_batch(world: World) -> uuid.UUID:
    return create_batch(
        actor=world.owner,
        defaults=BatchDefaults(),
        records=[RecordFields.model_validate({"text": TRANSCRIPT, "phone": "+91 98765 48888"})],
    ).pk


def _batches_records_add(world: World) -> Act:
    batch_id = _open_batch(world)

    def act() -> Ran:
        url = f"/api/v1/batches/{batch_id}/records"
        _ok(_post(world.client, url, {"records": [BATCH_RECORD]}), 200)
        return Ran("batch", batch_id)

    return act


def _batches_cancel(world: World) -> Act:
    batch_id = _open_batch(world)

    def act() -> Ran:
        _ok(_post(world.client, f"/api/v1/batches/{batch_id}/cancel", {}), 200)
        return Ran("batch", batch_id)

    return act


def _batches_retry(world: World) -> Act:
    batch = create_batch(
        actor=world.owner,
        defaults=BatchDefaults(),
        records=[RecordFields.model_validate({"text": TRANSCRIPT, "phone": "+91 98765 49999"})],
        finalize=True,
    )
    [row] = BatchRecord.objects.filter(batch=batch)
    mark_record_failed(row.pk, "OperationalError", attempt=4)

    def act() -> Ran:
        _ok(_post(world.client, f"/api/v1/batches/{batch.pk}/retry", {}), 200)
        return Ran("batch", batch.pk)

    return act


def _inbox_scan(world: World) -> Act:
    org = world.owner.org
    org.inbox_enabled = True
    org.save(update_fields=["inbox_enabled"])

    def act() -> Ran:
        _ok(_post(world.client, "/api/v1/orgs/current/inbox/scan", {}), 202)
        return Ran("organization", org.pk)

    return act


def _batches_finalize(world: World) -> Act:
    batch_id = _open_batch(world)

    def act() -> Ran:
        _ok(_post(world.client, f"/api/v1/batches/{batch_id}/finalize", {}), 200)
        return Ran("batch", batch_id)

    return act


def _annotation_task(world: World, *, labels: tuple[str, ...] = ()) -> AnnotationTask:
    """A task over one call; each of `labels` is an annotation, the owner's first and
    then a reviewer's, so two labels that differ leave the item disputed."""
    ingest(
        actor=world.owner,
        request=IngestRequest(
            text="Agent: Any thoughts? Customer: I will ring you after the holidays.",
            product_code="gold-card",
            phone="+91 98765 41212",
        ),
    )
    task = create_task(
        actor=world.owner,
        name="Audit calls",
        instructions="",
        label_rule="wts-label-rule-1",
        selection=TaskSelection(sample_size=1),
    )
    item = AnnotationItem.objects.get(task=task)
    readers = [world.owner]
    if len(labels) > 1:
        readers.append(_member(world, Role.REVIEWER, "second-reader@example.com"))
    for reader, label in zip(readers, labels, strict=False):
        record_annotation(actor=reader, task_id=task.pk, item_id=item.pk, label=label)
    return task


def _member(world: World, role: str, email: str) -> Membership:
    user = User.objects.create_user(email=email, password=PASSWORD)
    created = Membership.objects.create(org=world.owner.org, user=user, role=role)
    return Membership.objects.select_related("org", "user").get(pk=created.pk)


def _datasets_create(world: World) -> Act:
    def act() -> Ran:
        data = _ok(_post(world.client, "/api/v1/datasets", {"name": "acme-calls"}), 201)
        return Ran("dataset", _id(data))

    return act


def _dataset_versions_create(world: World) -> Act:
    """A closed task over three calls, labelled alike by two people: one call per split,
    as a version needs."""
    Organization.objects.filter(pk=world.owner.org_id).update(data_origin="synthetic")
    for n, reply in enumerate(("I will ring you back", "Maybe in spring", "Let me think")):
        ingest(
            actor=world.owner,
            request=IngestRequest(
                text=f"Agent: Any thoughts? Customer: {reply}, after the holidays.",
                product_code="gold-card",
                phone=f"+91 98765 4150{n}",
            ),
        )
    task = create_task(
        actor=world.owner,
        name="Audit calls",
        instructions="",
        label_rule="wts-label-rule-1",
        selection=TaskSelection(sample_size=3),
    )
    second = _member(world, Role.REVIEWER, "second-reader@example.com")
    for item in AnnotationItem.objects.filter(task=task):
        for reader in (world.owner, second):
            record_annotation(actor=reader, task_id=task.pk, item_id=item.pk, label="UNCERTAIN")
    close_task(actor=world.owner, task_id=task.pk)
    dataset = create_dataset(actor=world.owner, name="acme-calls")

    def act() -> Ran:
        url = f"/api/v1/datasets/{dataset.pk}/versions"
        data = _ok(_post(world.client, url, {"task_ids": [str(task.pk)]}), 201)
        return Ran("dataset_version", _id(data))

    return act


def _annotation_tasks_create(world: World) -> Act:
    ingest(
        actor=world.owner,
        request=IngestRequest(text=TRANSCRIPT, product_code="gold-card", phone="+91 98765 41313"),
    )

    def act() -> Ran:
        body = {"name": "Q1 calls", "selection": {"sample_size": 1, "seed": 4}}
        return Ran(
            "annotation_task", _id(_ok(_post(world.client, "/api/v1/annotation-tasks", body), 201))
        )

    return act


def _annotation_tasks_close(world: World) -> Act:
    task = _annotation_task(world)

    def act() -> Ran:
        _ok(_post(world.client, f"/api/v1/annotation-tasks/{task.pk}/close", {}), 200)
        return Ran("annotation_task", task.pk)

    return act


def _annotations_create(world: World) -> Act:
    task = _annotation_task(world)
    item = AnnotationItem.objects.get(task=task)

    def act() -> Ran:
        url = f"/api/v1/annotation-tasks/{task.pk}/items/{item.pk}/annotations"
        return Ran("annotation", _id(_ok(_post(world.client, url, {"label": "UNCERTAIN"}), 201)))

    return act


def _annotation_items_create(world: World) -> Act:
    """A case task and a monthly campaign's call in October (slice 4.9)."""
    campaign = create_campaign(
        actor=world.owner, product=world.product, name="Monthly", window_policy="monthly"
    )
    call = ingest(
        actor=world.owner,
        request=IngestRequest(
            text=TRANSCRIPT,
            campaign_id=campaign.pk,
            event_time=datetime(2026, 10, 7, 9, tzinfo=UTC),
            phone="+91 98765 41414",
        ),
    ).communication
    task = create_task(
        actor=world.owner,
        name="Audit cases",
        instructions="",
        label_rule="wts-case-rule-1",
        selection=None,
        kind="case",
    )

    def act() -> Ran:
        body = {
            "kind": "case",
            "customer_id": str(call.customer_id),
            "campaign_id": str(campaign.pk),
            "window_id": "2026-10",
        }
        url = f"/api/v1/annotation-tasks/{task.pk}/items"
        return Ran("annotation_item", _id(_ok(_post(world.client, url, body), 201)))

    return act


def _adjudications_create(world: World) -> Act:
    task = _annotation_task(world, labels=("INTERESTED", "UNCERTAIN"))
    item = AnnotationItem.objects.get(task=task)

    def act() -> Ran:
        url = f"/api/v1/annotation-tasks/{task.pk}/items/{item.pk}/adjudication"
        return Ran("adjudication", _id(_ok(_post(world.client, url, {"label": "UNCERTAIN"}), 201)))

    return act


def _candidate(world: World) -> ModelVersion:
    with tempfile.TemporaryDirectory() as folder:
        return candidate(world.owner, Path(folder))


def _models_promote(world: World) -> Act:
    model = _candidate(world)
    run = evaluation_run(model, owner=world.owner.org)

    def act() -> Ran:
        body = {"reason": PROMOTION_REASON, "evidence_run_ids": [str(run.pk)]}
        _ok(_post(world.client, f"/api/v1/models/{model.pk}/promote", body), 200)
        return Ran("model_version", model.pk)

    return act


def _models_demote(world: World) -> Act:
    model = promoted(world.owner, _candidate(world))

    def act() -> Ran:
        url = f"/api/v1/models/{model.pk}/demote"
        _ok(_post(world.client, url, {"reason": PROMOTION_REASON}), 200)
        return Ran("model_version", model.pk)

    return act


def _shadow_rules_create(world: World) -> Act:
    model = _candidate(world)

    def act() -> Ran:
        url = f"/api/v1/campaigns/{world.campaign.pk}/shadow-rules"
        data = _ok(_post(world.client, url, {"model_version_id": str(model.pk)}), 201)
        return Ran("shadow_rule", _id(data))

    return act


def _shadow_rules_stop(world: World) -> Act:
    rule = create_shadow_rule(
        actor=world.owner, campaign=world.campaign, model_version_id=_candidate(world).pk
    )

    def act() -> Ran:
        url = f"/api/v1/campaigns/{world.campaign.pk}/shadow-rules/{rule.pk}"
        _ok(world.client.delete(url), 200)
        return Ran("shadow_rule", rule.pk)

    return act


def _llm_credentials_create(world: World) -> Act:
    def act() -> Ran:
        body = {"label": "primary", "base_url": LLM_URL, "model": "gpt-test", "secret": "sk-x" * 4}
        data = _ok(_post(world.client, "/api/v1/orgs/current/llm-credentials", body), 201)
        return Ran("llm_credential", _id(data))

    return act


def _llm_credentials_revoke(world: World) -> Act:
    chosen = llm_credential(world.owner)

    def act() -> Ran:
        _ok(world.client.delete(f"/api/v1/orgs/current/llm-credentials/{chosen.pk}"), 200)
        return Ran("llm_credential", chosen.pk)

    return act


def _llm_credentials_test(world: World) -> Act:
    chosen = llm_credential(world.owner)

    def act() -> Ran:
        url = f"/api/v1/orgs/current/llm-credentials/{chosen.pk}/test"
        _ok(world.client.post(url), 200)
        return Ran("llm_credential", chosen.pk)

    return act


def _egress_consents_grant(world: World) -> Act:
    def act() -> Ran:
        body = {"host": LLM_HOST, "slug": world.owner.org.slug}
        data = _ok(_post(world.client, "/api/v1/orgs/current/egress-consents", body), 200)
        return Ran("egress_consent", _id(data))

    return act


def _egress_consents_revoke(world: World) -> Act:
    llm_consent(world.owner)

    def act() -> Ran:
        url = "/api/v1/orgs/current/egress-consents/revoke"
        return Ran("egress_consent", _id(_ok(_post(world.client, url, {"host": LLM_HOST}), 200)))

    return act


def _llm_scorers_create(world: World) -> Act:
    llm_consent(world.owner)
    chosen = llm_credential(world.owner)

    def act() -> Ran:
        body = {"credential_id": str(chosen.pk), "name": "acme-llm", "version": "v1"}
        return Ran("model_version", _id(_ok(_post(world.client, "/api/v1/models/llm", body), 201)))

    return act


def _backfill_world(world: World) -> tuple[ModelVersion, dict[str, object]]:
    """An LLM scorer with consent, and a past of one scored call on the world's campaign: the
    model and the body a client would send."""
    llm_consent(world.owner)
    model = llm_model(world.owner, llm_credential(world.owner))
    past = scored_past(world.owner, world.product, [TRANSCRIPT], campaign=world.campaign)
    body: dict[str, object] = {
        "campaign_id": str(past.campaign.pk),
        "range_from": past.start.isoformat(),
        "range_to": past.end.isoformat(),
        "limit": 100,
        "mode": "jobs",
    }
    return model, body


def _backfills_create(world: World) -> Act:
    model, body = _backfill_world(world)
    base = f"/api/v1/models/{model.pk}/backfills"
    token = _ok(_post(world.client, f"{base}/estimate", body), 200)["count_token"]

    def act() -> Ran:
        data = _ok(_post(world.client, base, {**body, "count_token": token}), 201)
        return Ran("backfill", _id(data))

    return act


def _backfills_cancel(world: World) -> Act:
    model, body = _backfill_world(world)
    base = f"/api/v1/models/{model.pk}/backfills"
    token = _ok(_post(world.client, f"{base}/estimate", body), 200)["count_token"]
    started = _ok(_post(world.client, base, {**body, "count_token": token}), 201)

    def act() -> Ran:
        _ok(world.client.post(f"/api/v1/backfills/{started['id']}/cancel"), 200)
        return Ran("backfill", _id(started))

    return act


SCENARIOS: dict[str, Callable[[World], Act]] = {
    "orgs_create": _orgs_create,
    "orgs_update": _orgs_update,
    "members_set_role": _members_set_role,
    "members_remove": _members_remove,
    "invitations_create": _invitations_create,
    "invitations_revoke": _invitations_revoke,
    "invitations_accept": _invitations_accept,
    "api_keys_create": _api_keys_create,
    "api_keys_revoke": _api_keys_revoke,
    "products_create": _products_create,
    "products_update": _products_update,
    "campaigns_create": _campaigns_create,
    "campaigns_update": _campaigns_update,
    "policies_create": _policies_create,
    "customers_resolve": _customers_resolve,
    "customers_update": _customers_update,
    "customers_add_identifier": _customers_add_identifier,
    "communications_create": _communications_create,
    "communications_upload": _communications_upload,
    "reviews_assign": _reviews_assign,
    "reviews_unassign": _reviews_unassign,
    "reviews_create": _reviews_create,
    "contact_attempts_create": _contact_attempts_create,
    "contact_attempts_import": _contact_attempts_import,
    "customers_merge": _customers_merge,
    "batches_create": _batches_create,
    "batches_upload": _batches_upload,
    "batches_records_add": _batches_records_add,
    "batches_finalize": _batches_finalize,
    "batches_cancel": _batches_cancel,
    "batches_retry": _batches_retry,
    "inbox_scan": _inbox_scan,
    "datasets_create": _datasets_create,
    "dataset_versions_create": _dataset_versions_create,
    "annotation_tasks_create": _annotation_tasks_create,
    "annotation_tasks_close": _annotation_tasks_close,
    "annotation_items_create": _annotation_items_create,
    "annotations_create": _annotations_create,
    "adjudications_create": _adjudications_create,
    "models_promote": _models_promote,
    "models_demote": _models_demote,
    "shadow_rules_create": _shadow_rules_create,
    "shadow_rules_stop": _shadow_rules_stop,
    "decisions_recompute": _decisions_recompute,
    "llm_credentials_create": _llm_credentials_create,
    "llm_credentials_revoke": _llm_credentials_revoke,
    "llm_credentials_test": _llm_credentials_test,
    "egress_consents_grant": _egress_consents_grant,
    "egress_consents_revoke": _egress_consents_revoke,
    "llm_scorers_create": _llm_scorers_create,
    "backfills_create": _backfills_create,
    "backfills_cancel": _backfills_cancel,
}


def test_every_audited_operation_has_a_scenario() -> None:
    assert set(SCENARIOS) == set(AUDITED)


@pytest.fixture
def world(owner: Membership, analyst: Membership, owner_client: Client, product: Product) -> World:
    campaign = create_campaign(actor=owner, product=product, name="Retention")
    return World(
        owner=owner, analyst=analyst, client=owner_client, product=product, campaign=campaign
    )


@pytest.mark.parametrize("operation", sorted(AUDITED))
def test_an_audited_operation_writes_exactly_its_events(operation: str, world: World) -> None:
    """The scenario's setup writes what it writes; the request alone must then write
    exactly the operation's events, in order, all with the request's actor, the last
    one about the operation's subject."""
    act = SCENARIOS[operation](world)
    before = set(AuditEvent.objects.values_list("pk", flat=True))

    ran = act()

    events = list(AuditEvent.objects.exclude(pk__in=before).order_by("created_at", "id"))
    org = ran.org or world.owner.org
    assert [event.action for event in events] == list(AUDITED[operation])
    assert {event.org_id for event in events} == {org.pk}
    assert {event.actor_kind for event in events} == {ran.actor_kind}
    last = events[-1]
    assert (last.subject_type, last.subject_id) == (ran.subject_type, ran.subject_id)


def _new_events(before: set[uuid.UUID]) -> list[AuditEvent]:
    return list(AuditEvent.objects.exclude(pk__in=before).order_by("created_at", "id"))


def test_a_refused_identity_conflict_keeps_its_event(world: World) -> None:
    """The conflict is recorded, with its event, in its own transaction: both survive the
    409, and nothing else is written."""
    resolve_customer(actor=world.owner, phone="+91 98765 44444")
    resolve_customer(actor=world.owner, email="other@example.com")
    before = set(AuditEvent.objects.values_list("pk", flat=True))

    body = {"phone": "+91 98765 44444", "email": "other@example.com"}
    response = world.client.post("/api/v1/customers", body, "application/json")

    assert response.status_code == 409, response.content
    [event] = _new_events(before)
    assert (event.action, event.subject_type, event.actor_kind) == (
        "identity_conflict.recorded",
        "identity_conflict",
        "member",
    )
    assert event.context["submitted"] == ["phone", "email"]
    assert len(event.context["candidate_customer_ids"]) == 2


def test_a_replayed_ingest_writes_no_event(world: World) -> None:
    body = {
        "product_code": "gold-card",
        "customer": {"phone": "+91 98765 45555"},
        "text": TRANSCRIPT,
    }
    first = world.client.post("/api/v1/communications", body, "application/json")
    assert first.status_code == 202, first.content
    before = set(AuditEvent.objects.values_list("pk", flat=True))

    again = world.client.post("/api/v1/communications", body, "application/json")

    assert again.status_code == 200, again.content
    assert _new_events(before) == []


def test_a_replayed_contact_import_writes_no_event(world: World) -> None:
    customer = _customer(world)
    upload = write_csv(COLUMNS, [_attempt_row("audit-3", customer.mid)])
    first = world.client.post(
        "/api/v1/contact-attempts/import", {"file": SimpleUploadedFile("a.csv", upload)}
    )
    assert first.status_code == 200 and first.json()["data"]["created"] == 1
    before = set(AuditEvent.objects.values_list("pk", flat=True))

    again = world.client.post(
        "/api/v1/contact-attempts/import", {"file": SimpleUploadedFile("a.csv", upload)}
    )

    assert again.status_code == 200 and again.json()["data"]["duplicates"] == 1
    assert _new_events(before) == []


def test_a_conflict_verdict_writes_its_event_on_the_review(world: World) -> None:
    """`reviews_create` with kind `conflict` writes `identity_conflict.resolved`, whose
    subject is the review (the deferred trigger's requirement), and nothing else."""
    resolve_customer(actor=world.owner, phone="+91 98765 43333")
    resolve_customer(actor=world.owner, email="c3@example.com")
    with pytest.raises(IdentityConflictError) as refused:
        resolve_customer(actor=world.owner, phone="+91 98765 43333", email="c3@example.com")
    before = set(AuditEvent.objects.values_list("pk", flat=True))

    body = {
        "kind": "conflict",
        "conflict_id": str(refused.value.conflict.pk),
        "verdict": "not_actionable",
    }
    data = _ok(_post(world.client, "/api/v1/reviews", body), 201)

    [event] = _new_events(before)
    assert (event.action, event.subject_type, str(event.subject_id)) == (
        "identity_conflict.resolved",
        "review",
        data["id"],
    )

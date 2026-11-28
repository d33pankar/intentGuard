"""Audit events never carry a customer's personal data or transcript text (ADR-0016).

A customer update, an identifier add, a refused conflict and an ingest each submit
canaries: a name, an address, a phone, an email and transcript text. None may appear
anywhere in the events they write. Rows cannot be redacted later, so this is the guard.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from django.test import Client

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.communications.services import IngestRequest, ingest
from intentguard.customers.services import (
    IdentityConflictError,
    add_identifier,
    resolve_customer,
    update_customer,
)
from intentguard.datasets.services import record_annotation
from intentguard.decisions.services import process_communication
from intentguard.orgs.models import Membership, Organization
from support.annotation import CALLS, calls, items_of, reviewer, task_over
from support.models import candidate, evaluation_run

if TYPE_CHECKING:
    from conftest import RenderedLogs

pytestmark = pytest.mark.django_db

NAME = "Zelda Canarywood"
ADDRESS = "42 Canary Lane, Canaryville"
PHONE = "+91 98765 47777"
PHONE_DIGITS = "9876547777"
EMAIL = "zelda.canary@example.com"
OTHER_EMAIL = "canary.second@example.com"
TRANSCRIPT_MARKER = "zz-transcript-canary"
CANARIES = (
    NAME,
    "Canarywood",
    ADDRESS,
    "Canary Lane",
    PHONE,
    PHONE_DIGITS,
    EMAIL,
    OTHER_EMAIL,
    "zelda.canary",
    TRANSCRIPT_MARKER,
)


def _rendered(events: list[AuditEvent]) -> str:
    """Every field of every event, as the API and the admin would show them."""
    return json.dumps(
        [
            {
                "subject_label": e.subject_label,
                "actor_display": e.actor_display,
                "changes": e.changes,
                "context": e.context,
                "action": e.action,
            }
            for e in events
        ]
    )


def test_customer_events_carry_none_of_the_submitted_identity(
    owner: Membership, product: Product
) -> None:
    created = resolve_customer(actor=owner, phone=PHONE, full_name=NAME, address=ADDRESS).customer
    update_customer(actor=owner, customer=created, full_name=f"{NAME} II", address=f"{ADDRESS} 2")
    add_identifier(actor=owner, customer=created, kind="email", value=EMAIL)
    resolve_customer(actor=owner, email=OTHER_EMAIL)
    with pytest.raises(IdentityConflictError):
        resolve_customer(actor=owner, phone=PHONE, email=OTHER_EMAIL, full_name=NAME)
    ingest(
        actor=owner,
        request=IngestRequest(
            text=f"Agent: Hello. Customer: Yes please, {TRANSCRIPT_MARKER}, send it.",
            product_code=product.code,
            phone=PHONE,
            full_name=NAME,
            address=ADDRESS,
        ),
    )

    events = list(AuditEvent.objects.for_org(owner.org).order_by("created_at", "id"))
    actions = {event.action for event in events}
    # Each path under test wrote its event, so the search below reads real rows.
    assert {
        "customer.created",
        "customer.updated",
        "identifier.added",
        "identity_conflict.recorded",
        "communication.ingested",
    } <= actions
    rendered = _rendered(events)
    for canary in CANARIES:
        assert canary not in rendered, canary
    [updated] = [event for event in events if event.action == "customer.updated"]
    assert updated.changes == {"address": {"changed": True}, "full_name": {"changed": True}}


NOTE_CANARY = "zz-note-canary call me on 98765 47777"
REASON_CANARY = "zz-reason-canary: the customer, Zelda Canarywood, rang back and asked us to stop"


def test_review_notes_reach_no_event_payload_api_body_or_log_line(
    owner: Membership,
    owner_client: Client,
    product: Product,
    rendered_logs: RenderedLogs,
) -> None:
    """A decide's note and an override's reason are free text: they stay on the review row.
    The events, the audit API's payload and every log line are searched for them."""
    bare = ingest(
        actor=owner,
        request=IngestRequest(
            text="Agent: Can you hear me? Customer: Yes.", product_code=product.code, phone=PHONE
        ),
    ).communication
    reviewed = process_communication(bare.pk).decision
    assert reviewed is not None
    decided = owner_client.post(
        "/api/v1/reviews",
        {
            "kind": "decide",
            "decision_id": str(reviewed.pk),
            "verdict": "not_interested",
            "label": "DISENGAGED",
            "note": NOTE_CANARY,
        },
        "application/json",
    )
    assert decided.status_code == 201, decided.json()
    resulting = decided.json()["data"]["resulting_decision"]["id"]
    overridden = owner_client.post(
        "/api/v1/reviews",
        {
            "kind": "override",
            "decision_id": resulting,
            "verdict": "interested",
            "note": REASON_CANARY,
        },
        "application/json",
    )
    assert overridden.status_code == 201, overridden.json()

    events = list(AuditEvent.objects.for_org(owner.org).order_by("created_at", "id"))
    assert {"review.recorded", "decision.overridden"} <= {event.action for event in events}
    rendered = _rendered(events)
    payload = owner_client.get("/api/v1/orgs/current/audit-events").content.decode()
    assert "review.recorded" in payload  # the search below reads real rows
    assert rendered_logs.named("request_finished"), "the requests were logged"
    for canary in ("zz-note-canary", "zz-reason-canary", "98765 47777", "Canarywood", NAME):
        assert canary not in rendered, canary
        assert canary not in payload, canary
        assert canary not in rendered_logs.text, canary


CONFLICT_NOTE = "zz-conflict-note-canary: Zelda said both numbers are hers, 98765 47777"
MERGE_NOTE = "zz-merge-note-canary: merging after Zelda Canarywood confirmed by email"


def test_conflict_and_merge_events_carry_no_note_and_no_identity(
    owner: Membership, owner_client: Client, rendered_logs: RenderedLogs
) -> None:
    """A conflict verdict and a merge, through the API: their notes and the submitted
    identity reach neither the audit rows nor the logs, and the conflict row keeps a
    fixed summary, not the note."""
    a = resolve_customer(actor=owner, phone=PHONE, full_name=NAME).customer
    b = resolve_customer(actor=owner, email=OTHER_EMAIL).customer
    with pytest.raises(IdentityConflictError) as refused:
        resolve_customer(actor=owner, phone=PHONE, email=OTHER_EMAIL, full_name=NAME)
    conflict = refused.value.conflict

    resolved = owner_client.post(
        "/api/v1/reviews",
        {
            "kind": "conflict",
            "conflict_id": str(conflict.pk),
            "verdict": "same_customer",
            "survivor_mid": a.mid,
            "note": CONFLICT_NOTE,
        },
        "application/json",
    )
    merged = owner_client.post(
        f"/api/v1/customers/{a.mid}/merge",
        {"merged_mid": b.mid, "conflict_id": str(conflict.pk), "note": MERGE_NOTE},
        "application/json",
    )

    assert resolved.status_code == 201 and merged.status_code == 200
    conflict.refresh_from_db()
    assert conflict.resolution == f"resolved as the same customer; {a.mid} survives"
    events = list(AuditEvent.objects.for_org(owner.org).order_by("created_at", "id"))
    assert {"identity_conflict.resolved", "customer.merged"} <= {e.action for e in events}
    rendered = _rendered(events)
    assert "/api/v1/reviews" in rendered_logs.text and "/merge" in rendered_logs.text
    for canary in (*CANARIES, "zz-conflict-note-canary", "zz-merge-note-canary", "both numbers"):
        assert canary not in rendered, canary
        assert canary not in rendered_logs.text, canary


ANNOTATION_NOTE = "zz-annotation-note-canary: Zelda Canarywood said call 98765 47777"
ADJUDICATION_NOTE = "zz-adjudication-note-canary: zelda.canary@example.com wrote back"
VERSION_NOTE = "zz-version-note-canary: cut after Zelda Canarywood's call"


def test_annotation_notes_reach_no_event_payload_or_log_line(
    owner: Membership,
    owner_client: Client,
    product: Product,
    rendered_logs: RenderedLogs,
) -> None:
    """Annotation and adjudication notes are free text, like review notes (ADR-0029): they
    stay on their rows. Nor does a label before the item has two reach the trail, which
    owners and admins read while they may be annotating the same item."""
    Organization.objects.filter(pk=owner.org_id).update(data_origin="synthetic")
    calls(owner, CALLS[:3])  # three calls: a version holds an item in each split
    task = task_over(owner, 3)
    item, *others = items_of(task)
    reader = reviewer(owner.org)
    second = Client()
    second.force_login(reader.user)
    base = f"/api/v1/annotation-tasks/{task.pk}/items/{item.pk}"

    first = owner_client.post(
        f"{base}/annotations",
        {"label": "DISENGAGED", "note": ANNOTATION_NOTE},
        "application/json",
    )
    assert first.status_code == 201, first.json()
    [recorded] = AuditEvent.objects.filter(action="annotation.recorded")
    assert "DISENGAGED" not in json.dumps(recorded.context)  # one label so far: blind
    for other in others:  # the other two agreed, without notes
        for annotator in (owner, reader):
            record_annotation(actor=annotator, task_id=task.pk, item_id=other.pk, label="UNCERTAIN")
    assert (
        second.post(f"{base}/annotations", {"label": "UNCERTAIN"}, "application/json").status_code
        == 201
    )
    adjudicated = owner_client.post(
        f"{base}/adjudication",
        {"label": "UNCERTAIN", "note": ADJUDICATION_NOTE},
        "application/json",
    )
    assert adjudicated.status_code == 201, adjudicated.json()
    assert owner_client.post(f"/api/v1/annotation-tasks/{task.pk}/close").status_code == 200
    dataset = owner_client.post("/api/v1/datasets", {"name": "canary-calls"}, "application/json")
    version = owner_client.post(
        f"/api/v1/datasets/{dataset.json()['data']['id']}/versions",
        {"task_ids": [str(task.pk)], "note": VERSION_NOTE},
        "application/json",
    )
    assert version.status_code == 201, version.json()

    events = list(AuditEvent.objects.for_org(owner.org).order_by("created_at", "id"))
    assert {
        "annotation.recorded",
        "annotation.adjudicated",
        "annotation_task.closed",
        "dataset_version.created",
    } <= {e.action for e in events}
    rendered = _rendered(events)
    payload = owner_client.get("/api/v1/orgs/current/audit-events").content.decode()
    assert "annotation.adjudicated" in payload  # the search below reads real rows
    assert "/adjudication" in rendered_logs.text  # and the requests were logged
    for canary in (
        "zz-annotation-note-canary",
        "zz-adjudication-note-canary",
        "zz-version-note-canary",
        "98765 47777",
        "zelda.canary",
        "Canarywood",
        CALLS[0],
    ):
        assert canary not in rendered, canary
        assert canary not in payload, canary
        assert canary not in rendered_logs.text, canary


PROMOTION_REASON = "zz-promotion-canary: Zelda Canarywood's calls scored better with it"
DEMOTION_REASON = "zz-demotion-canary: zelda.canary@example.com asked us to roll back"


def test_promotion_reasons_reach_no_event_payload_or_log_line(
    owner: Membership,
    owner_client: Client,
    tmp_path: Path,
    rendered_logs: RenderedLogs,
) -> None:
    """A promotion's and a demotion's reason are staff's free text (ADR-0030): they stay on
    the promotion row, which the organization's members read, and nowhere else."""
    model = candidate(owner, tmp_path)
    run = evaluation_run(model, owner=owner.org)
    url = f"/api/v1/models/{model.pk}"
    body = {"reason": PROMOTION_REASON, "evidence_run_ids": [str(run.pk)]}
    assert owner_client.post(f"{url}/promote", body, "application/json").status_code == 200
    demoted = owner_client.post(f"{url}/demote", {"reason": DEMOTION_REASON}, "application/json")
    assert demoted.status_code == 200

    events = list(AuditEvent.objects.for_org(owner.org).order_by("created_at", "id"))
    assert {"model.promoted", "model.demoted"} <= {event.action for event in events}
    rendered = _rendered(events)
    payload = owner_client.get("/api/v1/orgs/current/audit-events").content.decode()
    assert "model.promoted" in payload
    assert rendered_logs.named("request_finished"), "the requests were logged"
    for canary in ("zz-promotion-canary", "zz-demotion-canary", "Canarywood", "zelda.canary"):
        assert canary not in rendered, canary
        assert canary not in payload, canary
        assert canary not in rendered_logs.text, canary
    reasons = owner_client.get(f"{url}/promotions").content.decode()
    assert "zz-promotion-canary" in reasons  # the row keeps it, for the members to read

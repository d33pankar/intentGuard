"""The inbox over the API (slice 3.3, ADR-0027): the switch on the organization, a scan
requested now, and the files discovery saw."""

from __future__ import annotations

import pytest
from django.test import Client
from procrastinate.contrib.django.models import ProcrastinateJob

from intentguard.accounts.models import User
from intentguard.audit.models import AuditEvent
from intentguard.communications.models import (
    Batch,
    BatchStatus,
    IngestedFile,
    IngestedFileStatus,
)
from intentguard.communications.services.discovery import DISCOVERY_TASK
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import issue_api_key

pytestmark = pytest.mark.django_db

JSON = "application/json"
SCAN = "/api/v1/orgs/current/inbox/scan"
FILES = "/api/v1/orgs/current/inbox/files"


def _switch(client: Client, on: bool) -> dict[str, object]:
    response = client.patch("/api/v1/orgs/current", {"inbox_enabled": on}, content_type=JSON)
    assert response.status_code == 200, response.content
    data: dict[str, object] = response.json()["data"]
    return data


def test_the_switch_and_where_files_go(owner_client: Client, org: Organization) -> None:
    before = owner_client.get("/api/v1/orgs/current").json()["data"]
    assert before["inbox_enabled"] is False and before["inbox_scanned_at"] is None

    data = _switch(owner_client, True)

    assert data["inbox_enabled"] is True and data["inbox_prefix"] == f"inbox/{org.pk}/"
    event = AuditEvent.objects.filter(action="org.updated").order_by("-created_at").first()
    assert event is not None
    assert event.changes == {"inbox_enabled": {"before": False, "after": True}}


def test_a_scan_is_queued_once_and_audited(owner_client: Client, org: Organization) -> None:
    _switch(owner_client, True)
    ProcrastinateJob.objects.filter(task_name=DISCOVERY_TASK).delete()

    first = owner_client.post(SCAN)
    again = owner_client.post(SCAN)

    assert first.status_code == 202 and first.json()["data"] == {"queued": True}
    assert again.status_code == 202 and again.json()["data"] == {"queued": False}
    [job] = ProcrastinateJob.objects.filter(task_name=DISCOVERY_TASK)
    assert job.args == {"org_id": str(org.pk)} and job.lock == f"inbox:{org.pk}"
    contexts = [
        e.context
        for e in AuditEvent.objects.filter(action="inbox.scan_requested").order_by("created_at")
    ]
    assert contexts == [{"queued": True}, {"queued": False}]


def test_scan_refusals(owner_client: Client, analyst_client: Client, org: Organization) -> None:
    off = owner_client.post(SCAN)
    assert off.status_code == 409 and off.json()["error"]["code"] == "inbox_disabled"
    _switch(owner_client, True)
    assert analyst_client.post(SCAN).status_code == 403
    admin = User.objects.create_user(email="admin.inbox@example.com", password="x" * 12)
    Membership.objects.create(org=org, user=admin, role="admin")
    admin_client = Client()
    admin_client.force_login(admin)
    assert admin_client.post(SCAN).status_code == 202
    assert Client().post(SCAN).status_code == 401
    issued = issue_api_key(org=org, name="crm", scopes=[], created_by=None)
    keyed = Client().post(SCAN, headers={"Authorization": f"Bearer {issued.secret}"})
    assert keyed.status_code == 401  # session only, as the organization's settings are
    assert (
        not AuditEvent.objects.filter(action="inbox.scan_requested")
        .exclude(actor_user_id=admin.pk)
        .exists()
    )


def test_files_newest_first_with_their_batches(owner_client: Client, org: Organization) -> None:
    batch = Batch.objects.create(
        org=org, source="discovery", format="csv", status=BatchStatus.COMPLETED
    )
    rows = [
        IngestedFile.objects.create(
            org=org,
            key_sha256=f"{n:064x}",
            etag=f"etag-{n}",
            name=name,
            size=100 + n,
            modified_at=batch.created_at,
            status=status,
            reason=reason,
            batch=batch if status != IngestedFileStatus.SKIPPED else None,
        )
        for n, (name, status, reason) in enumerate(
            [
                ("calls.csv", IngestedFileStatus.INGESTED, ""),
                ("notes.docx", IngestedFileStatus.SKIPPED, "Not a type the inbox reads"),
                ("old.csv", IngestedFileStatus.INGESTED, ""),
            ]
        )
    ]

    page = owner_client.get(FILES, {"limit": 2}).json()["data"]

    assert [item["name"] for item in page["items"]] == ["old.csv", "notes.docx"]
    skipped = page["items"][1]
    assert skipped["status"] == "skipped" and skipped["batch_id"] is None
    assert skipped["reason"] == "Not a type the inbox reads" and skipped["size"] == 101
    rest = owner_client.get(FILES, {"cursor": page["next_cursor"]}).json()["data"]
    assert [item["name"] for item in rest["items"]] == ["calls.csv"]
    assert rest["items"][0]["batch_id"] == str(batch.pk) and rest["next_cursor"] is None
    assert rest["items"][0]["id"] == str(rows[0].pk)

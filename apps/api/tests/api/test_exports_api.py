"""The export endpoints (ADR-0023): content types, filenames and filters; who may export
(roles and key scopes); one audit row per download and none for a refusal; the export
rate limit; the row cap."""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

import pytest
from django.core.cache import caches
from django.test import Client, override_settings

from intentguard.accounts.models import User
from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.catalog.services import create_campaign
from intentguard.communications.services import IngestRequest, ingest
from intentguard.decisions.services import process_communication
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import issue_api_key
from intentguard.reviews.services import record_review
from support.contacts import at, row, submit

pytestmark = pytest.mark.django_db

URL = "/api/v1/exports"
KINDS = {"decisions": "decision_id", "customer-status": "mid", "contact-attempts": "event_id"}
PHONE = "+91 98765 43000"


@pytest.fixture(autouse=True)
def _fresh_rate_limits() -> None:
    caches["throttle"].clear()


@pytest.fixture
def world(owner: Membership, product: Product) -> dict[str, Any]:
    comm = ingest(
        actor=owner,
        request=IngestRequest(
            text="Customer: Yes, send me the details.", product_code="gold-card", phone=PHONE
        ),
    ).communication
    process_communication(comm.pk)
    submit(owner, [row("x-1", phone=PHONE, outcome="connected", occurred_at=at(1))])
    other = create_campaign(actor=owner, product=product, name="Winback")
    return {
        "mid": comm.customer.mid,
        "campaign_id": str(comm.campaign_id),
        "product_id": str(product.pk),
        "other": str(other.pk),
    }


def _reviewed_pair(owner: Membership) -> None:
    """A bare reply the engine sends to review, then decided: two versions of one pair."""
    comm = ingest(
        actor=owner,
        request=IngestRequest(
            text="Agent: Can you hear me? Customer: Yes.",
            product_code="gold-card",
            phone="+91 98765 43001",
        ),
    ).communication
    outcome = process_communication(comm.pk)
    assert outcome.decision is not None
    record_review(
        actor=owner,
        kind="decide",
        decision_id=outcome.decision.pk,
        verdict="interested",
        label="INTERESTED",
        note="",
    )


def _client_for(org: Organization, email: str, role: str) -> Client:
    user = User.objects.create_user(email=email, password="correct-horse-battery-staple")
    Membership.objects.create(org=org, user=user, role=role)
    client = Client()
    client.force_login(user)
    return client


def _lines(res: Any) -> list[str]:
    """The file's lines: `\\n`-terminated (CSV rows end in `\\r\\n`), never split on a
    Unicode separator inside a cell."""
    text: str = res.content.decode("utf-8")
    return [line.rstrip("\r") for line in text.split("\n") if line]


def test_each_export_downloads_in_both_formats(owner_client: Client, world: dict[str, Any]) -> None:
    for kind, first_column in KINDS.items():
        res = owner_client.get(f"{URL}/{kind}")
        assert res.status_code == 200, res.content
        assert res["Content-Type"] == "text/csv; charset=utf-8"
        assert {t.strip() for t in res["Cache-Control"].split(",")} >= {"private", "no-store"}
        assert re.fullmatch(
            rf'attachment; filename="intentguard-{kind}-[a-z0-9-]+-\d{{8}}T\d{{6}}Z\.csv"',
            res["Content-Disposition"],
        ), res["Content-Disposition"]
        header, data = _lines(res)
        assert header.startswith(first_column + ",") and world["mid"] in data

        res = owner_client.get(f"{URL}/{kind}", {"format": "jsonl"})
        assert res.status_code == 200, res.content
        assert res["Content-Type"] == "application/jsonl"
        assert res["Content-Disposition"].endswith('.jsonl"')
        [record] = [json.loads(line) for line in _lines(res)]
        assert record["mid"] == world["mid"]


def test_filters_reach_the_rows_and_bad_values_are_refused(
    owner_client: Client, owner: Membership, world: dict[str, Any]
) -> None:
    other = {"campaign_id": world["other"]}
    for kind in KINDS:
        assert len(_lines(owner_client.get(f"{URL}/{kind}", other))) == 1, kind  # header only
    assert len(_lines(owner_client.get(f"{URL}/decisions", {"from": "2030-01-01T00:00:00Z"}))) == 1
    _reviewed_pair(owner)  # three versions over two pairs
    assert len(_lines(owner_client.get(f"{URL}/decisions"))) == 4
    assert len(_lines(owner_client.get(f"{URL}/decisions", {"current_only": "true"}))) == 3
    assert (
        len(_lines(owner_client.get(f"{URL}/customer-status", {"product_id": world["product_id"]})))
        == 3
    )
    assert (
        len(_lines(owner_client.get(f"{URL}/customer-status", {"product_id": str(uuid.uuid4())})))
        == 1
    )
    # Attempts at 10:00Z: a window read as UTC when no offset is given.
    assert (
        len(_lines(owner_client.get(f"{URL}/contact-attempts", {"from": "2026-10-30T09:30:00"})))
        == 2
    )
    assert (
        len(_lines(owner_client.get(f"{URL}/contact-attempts", {"to": "2026-10-30T10:00:00Z"})))
        == 1
    )
    # Both pairs are interested (an engine decision, a human one): neither is "contacted".
    assert len(_lines(owner_client.get(f"{URL}/customer-status", {"status": "interested"}))) == 3
    assert len(_lines(owner_client.get(f"{URL}/customer-status", {"status": "contacted"}))) == 1

    for kind, params, code in (
        ("decisions", {"format": "xlsx"}, "validation_error"),
        ("customer-status", {"status": "bogus"}, "validation_error"),
        ("contact-attempts", {"from": "yesterday"}, "validation_error"),
        ("contact-attempts", {"campaign_id": "not-a-uuid"}, "validation_error"),
        # Offsets that push the instant outside the calendar: a 422, not a 500.
        ("decisions", {"from": "0001-01-01T00:00:00+05:00"}, "invalid_input"),
        ("contact-attempts", {"to": "9999-12-31T23:59:59-05:00"}, "invalid_input"),
    ):
        res = owner_client.get(f"{URL}/{kind}", params)
        assert res.status_code == 422, (kind, params, res.content)
        assert res.json()["error"]["code"] == code, (kind, params)
    assert not AuditEvent.objects.filter(action="export.downloaded", context__rows=None).exists()


@pytest.mark.parametrize(
    ("role", "status"),
    [("admin", 200), ("analyst", 200), ("reviewer", 403), ("researcher", 403)],
)
def test_who_may_export(owner: Membership, world: dict[str, Any], role: str, status: int) -> None:
    client = _client_for(owner.org, f"{role}@example.com", role)
    for kind in KINDS:
        res = client.get(f"{URL}/{kind}")
        assert res.status_code == status, (kind, res.content)
        if status == 403:
            assert res.json()["error"]["code"] == "forbidden"
    written = AuditEvent.objects.filter(action="export.downloaded").count()
    assert written == (len(KINDS) if status == 200 else 0)


def test_keys_export_only_with_the_scope(owner: Membership, world: dict[str, Any]) -> None:
    scoped = issue_api_key(org=owner.org, name="bi", scopes=["data.export"], created_by=None).secret
    default = issue_api_key(org=owner.org, name="crm", scopes=[], created_by=None).secret
    client = Client()

    allowed = client.get(
        f"{URL}/contact-attempts", {"format": "jsonl"}, HTTP_AUTHORIZATION=f"Bearer {scoped}"
    )
    refused = client.get(f"{URL}/contact-attempts", HTTP_AUTHORIZATION=f"Bearer {default}")
    anonymous = client.get(f"{URL}/contact-attempts")

    assert allowed.status_code == 200 and json.loads(_lines(allowed)[0])["event_id"] == "x-1"
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "forbidden"
    assert anonymous.status_code == 401
    [event] = AuditEvent.objects.filter(action="export.downloaded")
    assert (event.actor_kind, event.actor_display) == ("api_key", f"bi (ig_{scoped.split('_')[1]})")


def test_each_download_writes_one_audit_row_about_the_export(
    owner_client: Client, owner: Membership, world: dict[str, Any]
) -> None:
    owner_client.get(
        f"{URL}/decisions", {"campaign_id": world["campaign_id"], "to": "2030-01-01T00:00:00Z"}
    )
    owner_client.get(
        f"{URL}/customer-status",
        {"format": "jsonl", "status": "interested", "product_id": world["product_id"]},
    )
    owner_client.get(f"{URL}/contact-attempts", {"campaign_id": world["other"]})

    events = list(AuditEvent.objects.filter(action="export.downloaded").order_by("created_at"))
    assert [(e.subject_type, e.subject_id, e.subject_label) for e in events] == [
        ("export", None, "decisions"),
        ("export", None, "customer-status"),
        ("export", None, "contact-attempts"),
    ]
    assert {(e.actor_kind, e.actor_user_id, e.org_id) for e in events} == {
        ("member", owner.user_id, owner.org_id)
    }
    assert [e.context for e in events] == [
        {
            "kind": "decisions",
            "format": "csv",
            "filters": {
                "campaign_id": world["campaign_id"],
                "to": "2030-01-01T00:00:00Z",
                "current_only": False,
            },
            "rows": 1,
        },
        {
            "kind": "customer-status",
            "format": "jsonl",
            "filters": {"product_id": world["product_id"], "status": "interested"},
            "rows": 1,
        },
        {
            "kind": "contact-attempts",
            "format": "csv",
            "filters": {"campaign_id": world["other"]},
            "rows": 0,
        },
    ]
    assert all(e.changes == {} for e in events)
    rendered = json.dumps([e.context for e in events])
    assert world["mid"] not in rendered and PHONE not in rendered


@override_settings(THROTTLE_RATES={"read": "300/min", "write": "60/min", "export": "2/min"})
def test_a_caller_over_the_export_rate_gets_429(
    owner_client: Client, world: dict[str, Any]
) -> None:
    assert owner_client.get(f"{URL}/decisions").status_code == 200
    assert owner_client.get(f"{URL}/contact-attempts").status_code == 200  # one rate for all kinds

    refused = owner_client.get(f"{URL}/customer-status")

    assert refused.status_code == 429 and refused.json()["error"]["code"] == "rate_limited"
    assert "Retry-After" in refused
    assert AuditEvent.objects.filter(action="export.downloaded").count() == 2


def test_more_rows_than_the_cap_is_a_422(
    owner_client: Client, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("intentguard.exports.selectors.MAX_ROWS", 0)

    res = owner_client.get(f"{URL}/contact-attempts")

    assert res.status_code == 422, res.content
    error = res.json()["error"]
    assert error["code"] == "export_too_large" and "narrow the filters" in error["detail"]
    assert not AuditEvent.objects.filter(action="export.downloaded").exists()

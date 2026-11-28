import pytest
from django.test import Client

from intentguard.accounts.models import User
from intentguard.audit.models import AuditEvent
from intentguard.orgs.models import Membership, Organization

pytestmark = pytest.mark.django_db
JSON = "application/json"


def test_validation_policy_and_retention_are_settable(
    owner_client: Client, org: Organization
) -> None:
    current = owner_client.get("/api/v1/orgs/current").json()["data"]
    # A new organization keeps text for 90 days (ADR-0024); 0 clears the window.
    assert current["validation_policy"] == "standard" and current["retention_days"] == 90
    res = owner_client.patch(
        "/api/v1/orgs/current",
        {"validation_policy": "strict", "retention_days": 30},
        content_type=JSON,
    )
    assert res.status_code == 200, res.json()
    assert res.json()["data"]["validation_policy"] == "strict"
    assert res.json()["data"]["retention_days"] == 30
    res = owner_client.patch("/api/v1/orgs/current", {"retention_days": 0}, content_type=JSON)
    assert res.json()["data"]["retention_days"] is None
    assert (
        owner_client.patch(
            "/api/v1/orgs/current", {"validation_policy": "lax"}, content_type=JSON
        ).status_code
        == 422
    )
    org.refresh_from_db()
    assert org.validation_policy == "strict" and org.retention_days is None


def test_review_settings_are_settable_and_audited(owner_client: Client) -> None:
    """SLA hours, training consent and data origin (ADR-0019): defaults, a change with
    its `org.updated` event, zero hours disabling the SLA, and refused values."""
    current = owner_client.get("/api/v1/orgs/current").json()["data"]
    assert (current["review_sla_hours"], current["training_consent"], current["data_origin"]) == (
        48,
        False,
        "real",
    )

    res = owner_client.patch(
        "/api/v1/orgs/current",
        {"review_sla_hours": 24, "training_consent": True, "data_origin": "synthetic"},
        content_type=JSON,
    )
    assert res.status_code == 200, res.json()
    data = res.json()["data"]
    assert (data["review_sla_hours"], data["training_consent"], data["data_origin"]) == (
        24,
        True,
        "synthetic",
    )
    events = owner_client.get("/api/v1/orgs/current/audit-events?action=org.updated").json()
    changes = events["data"]["items"][0]["changes"]
    assert changes["review_sla_hours"] == {"before": 48, "after": 24}
    assert changes["training_consent"] == {"before": False, "after": True}
    assert changes["data_origin"] == {"before": "real", "after": "synthetic"}

    res = owner_client.patch("/api/v1/orgs/current", {"review_sla_hours": 0}, content_type=JSON)
    assert res.json()["data"]["review_sla_hours"] is None
    for bad in ({"review_sla_hours": 721}, {"data_origin": "imagined"}):
        assert owner_client.patch("/api/v1/orgs/current", bad, content_type=JSON).status_code == 422


def test_masking_is_settable_by_owners_and_audited(
    owner_client: Client, analyst_client: Client, org: Organization
) -> None:
    """`mask_pii` (ADR-0024) starts off, is an `org.update` like the other settings, and
    its change is audited; analysts cannot change it."""
    assert owner_client.get("/api/v1/orgs/current").json()["data"]["mask_pii"] is False

    res = owner_client.patch("/api/v1/orgs/current", {"mask_pii": True}, content_type=JSON)

    assert res.status_code == 200 and res.json()["data"]["mask_pii"] is True
    org.refresh_from_db()
    assert org.mask_pii is True
    event = AuditEvent.objects.filter(action="org.updated").order_by("-created_at").first()
    assert event is not None and event.changes == {"mask_pii": {"before": False, "after": True}}
    refused = analyst_client.patch("/api/v1/orgs/current", {"mask_pii": False}, content_type=JSON)
    assert refused.status_code == 403
    for role, status in (("admin", 200), ("reviewer", 403), ("researcher", 403)):
        user = User.objects.create_user(email=f"{role}.mask@example.com", password="x" * 12)
        Membership.objects.create(org=org, user=user, role=role)
        client = Client()
        client.force_login(user)
        res = client.patch("/api/v1/orgs/current", {"mask_pii": False}, content_type=JSON)
        assert res.status_code == status, role

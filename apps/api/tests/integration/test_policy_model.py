"""A policy version names its model (ADR-0030): an active model the organization may
use (a built-in or its own), or none for the default. The campaign and its policy show
the current model, campaigns are listed by the model their current version names, and
a new version changes the model for the communications ingested after it."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from pytest_django import DjangoAssertNumQueries

from intentguard.accounts.models import User
from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Campaign, Policy, Product
from intentguard.catalog.services import add_policy_version_for, create_campaign
from intentguard.communications.services import IngestRequest, ingest
from intentguard.core.errors import InvalidInputError
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import set_status, sync_registry
from intentguard.orgs.models import Membership
from intentguard.orgs.services import create_organization
from support.models import REASON, candidate, promoted

pytestmark = pytest.mark.django_db

JSON = "application/json"


@pytest.fixture
def campaign(product: Product) -> Campaign:
    return Campaign.objects.get(product=product, is_default=True)


def _policies_url(campaign: Campaign) -> str:
    return f"/api/v1/campaigns/{campaign.pk}/policies"


def _data(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, response.content
    return response.json()["data"]


def test_a_policy_names_an_active_model_its_organization_may_use(
    owner: Membership, owner_client: Client, campaign: Campaign, tmp_path: Path
) -> None:
    sync_registry()
    zeroshot = ModelVersion.objects.get(name="zeroshot")
    own = promoted(owner, candidate(owner, tmp_path))

    for model in (zeroshot, own):
        policy = _data(
            owner_client.post(_policies_url(campaign), {"model_version_id": str(model.pk)}, JSON),
            201,
        )
        assert policy["model_version"] == {
            "id": str(model.pk),
            "name": model.name,
            "version": model.version,
            "kind": model.kind,
        }
    current = _data(owner_client.get(f"{_policies_url(campaign)}/current"))
    assert current["model_version"]["id"] == str(own.pk)
    assert _data(owner_client.get(f"/api/v1/campaigns/{campaign.pk}"))["model_version"]["id"] == (
        str(own.pk)
    )
    default = _data(owner_client.post(_policies_url(campaign), {}, JSON), 201)
    assert default["model_version"] is None
    assert _data(owner_client.get(f"/api/v1/campaigns/{campaign.pk}"))["model_version"] is None


def test_a_candidate_a_disabled_or_anothers_model_is_refused(
    owner: Membership, owner_client: Client, campaign: Campaign, tmp_path: Path
) -> None:
    sync_registry()
    zeroshot = ModelVersion.objects.get(name="zeroshot")
    set_status(model=zeroshot, enable=False, reason=REASON)
    mine = candidate(owner, tmp_path)
    user = User.objects.create_user(email="beta@example.com", password=None)
    org = create_organization(name="Beta", slug="beta", owner=user)
    beta = Membership.objects.select_related("org", "user").get(org=org, user=user)
    theirs = promoted(beta, candidate(beta, tmp_path, name="beta-tfidf"))
    versions = Policy.objects.filter(campaign=campaign).count()

    for model_id in (mine.pk, zeroshot.pk, theirs.pk, uuid.uuid7()):
        response = owner_client.post(
            _policies_url(campaign), {"model_version_id": str(model_id)}, JSON
        )
        assert response.status_code == 422, model_id
        error = response.json()["error"]
        assert error["fields"] == [
            {"field": "model_version_id", "message": "is not an active model"}
        ]
        assert str(model_id) not in str(error)

    assert Policy.objects.filter(campaign=campaign).count() == versions


def test_the_versions_event_shows_the_model_it_changed(
    owner: Membership, campaign: Campaign, tmp_path: Path
) -> None:
    model = promoted(owner, candidate(owner, tmp_path))
    add_policy_version_for(actor=owner, campaign=campaign, model_version_id=model.pk)
    add_policy_version_for(actor=owner, campaign=campaign, model_version_id=model.pk)
    add_policy_version_for(actor=owner, campaign=campaign)

    changes = [
        event.changes
        for event in AuditEvent.objects.filter(action="policy.version_created").order_by(
            "created_at", "id"
        )
    ]
    assert changes == [
        {"model_version_id": {"before": None, "after": str(model.pk)}},
        {},
        {"model_version_id": {"before": str(model.pk), "after": None}},
    ]


def test_campaigns_are_listed_by_the_model_their_current_version_names(
    owner: Membership, owner_client: Client, product: Product, campaign: Campaign, tmp_path: Path
) -> None:
    model = promoted(owner, candidate(owner, tmp_path))
    other = create_campaign(actor=owner, product=product, name="Retention")
    moved_on = create_campaign(actor=owner, product=product, name="Winback")
    add_policy_version_for(actor=owner, campaign=campaign, model_version_id=model.pk)
    add_policy_version_for(actor=owner, campaign=moved_on, model_version_id=model.pk)
    add_policy_version_for(actor=owner, campaign=moved_on)  # its current version names none

    listed = _data(owner_client.get("/api/v1/campaigns", {"model_version_id": str(model.pk)}))

    assert [c["id"] for c in listed] == [str(campaign.pk)]
    assert listed[0]["model_version"]["name"] == "acme-tfidf"
    every = {c["id"]: c["model_version"] for c in _data(owner_client.get("/api/v1/campaigns"))}
    assert every[str(other.pk)] is None and every[str(moved_on.pk)] is None
    assert (
        _data(owner_client.get("/api/v1/campaigns", {"model_version_id": str(uuid.uuid7())})) == []
    )


def test_the_campaign_list_reads_the_models_in_a_constant_number_of_queries(
    owner: Membership,
    owner_client: Client,
    product: Product,
    campaign: Campaign,
    tmp_path: Path,
    *,
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    """`Campaign.model_version` never queries: the selector reads every listed
    campaign's current model in one query."""
    model = promoted(owner, candidate(owner, tmp_path))
    add_policy_version_for(actor=owner, campaign=campaign, model_version_id=model.pk)
    owner_client.get("/api/v1/campaigns")  # warm-up: once-per-process work is not per row
    with CaptureQueriesContext(connection) as one_campaign:
        assert len(_data(owner_client.get("/api/v1/campaigns"))) == 1

    for n in range(5):
        more = create_campaign(actor=owner, product=product, name=f"Campaign {n}")
        add_policy_version_for(actor=owner, campaign=more, model_version_id=model.pk)
    with django_assert_num_queries(len(one_campaign)):
        listed = _data(owner_client.get("/api/v1/campaigns"))
    assert {c["model_version"]["id"] for c in listed} == {str(model.pk)} and len(listed) == 6


def test_a_campaigns_model_is_read_by_its_selector_never_by_the_model(
    campaign: Campaign,
) -> None:
    fresh = Campaign.objects.get(pk=campaign.pk)
    with pytest.raises(AttributeError, match="with_current_models"):
        _ = fresh.model_version


def test_a_new_version_changes_the_model_for_what_is_ingested_after_it(
    owner: Membership, campaign: Campaign, tmp_path: Path
) -> None:
    model = promoted(owner, candidate(owner, tmp_path))

    def call(phone: str) -> str:
        request = IngestRequest(
            text="Customer: Yes, send me the details.", product_code="gold-card", phone=phone
        )
        return ingest(actor=owner, request=request).communication.requested_model

    before = call("9100000001")
    add_policy_version_for(actor=owner, campaign=campaign, model_version_id=model.pk)
    during = call("9100000002")
    add_policy_version_for(actor=owner, campaign=campaign)
    after = call("9100000003")

    assert (before, during, after) == ("baseline", "acme-tfidf", "baseline")


def test_the_service_locks_and_checks_the_model(
    owner: Membership, campaign: Campaign, tmp_path: Path
) -> None:
    mine = candidate(owner, tmp_path)
    with pytest.raises(InvalidInputError, match="names an active model"):
        add_policy_version_for(actor=owner, campaign=campaign, model_version_id=mine.pk)
    promoted(owner, mine)
    policy = add_policy_version_for(actor=owner, campaign=campaign, model_version_id=mine.pk)
    assert policy.model_version_id == mine.pk

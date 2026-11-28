"""The campaign admin shows a campaign's policy versions and never changes them.

Policies are append-only (ADR-0008): `trg_policy_append_only` refuses every UPDATE
and DELETE of `catalog_policy`, and a new version is added through the API. An
inline that left any field editable (the organization, which every tenant model
inherits from `OrgScopedModel`) let staff submit a change that the trigger refuses,
a 500, so the policy inline is read-only like the customer's identifiers.
"""

from __future__ import annotations

import pytest
from django.test import Client
from django.urls import reverse

from intentguard.accounts.models import User
from intentguard.catalog.models import Campaign, Policy, Product
from intentguard.catalog.services import create_campaign
from intentguard.orgs.services import create_organization

pytestmark = pytest.mark.django_db


@pytest.fixture
def campaign(product: Product) -> Campaign:
    """The product's default campaign, created with its first policy version."""
    return Campaign.objects.get(product=product, is_default=True)


@pytest.fixture
def staff_client(db: None) -> Client:
    """A superuser; a failing request answers its 500 instead of raising in the test."""
    staff = User.objects.create_superuser(email="staff@example.com", password=None)
    client = Client(raise_request_exception=False)
    client.force_login(staff)
    return client


def policies_of(campaign: Campaign) -> list[tuple[object, ...]]:
    rows = Policy.objects.filter(campaign=campaign).order_by("version")
    return list(rows.values_list("pk", "org_id", "version", "threshold", "note"))


def test_the_campaign_page_shows_policy_versions_read_only(
    staff_client: Client, campaign: Campaign
) -> None:
    page = staff_client.get(reverse("admin:catalog_campaign_change", args=[campaign.pk]))

    assert page.status_code == 200
    html = page.content.decode()
    assert "initial defaults" in html  # the version is shown,
    assert 'name="policies-0-org"' not in html  # its organization never as an input
    assert 'name="policies-0-DELETE"' not in html
    [inline] = page.context["inline_admin_formsets"]
    assert inline.formset.model is Policy
    assert len(inline.formset.initial_forms) == 1
    assert inline.has_view_permission
    assert not inline.has_add_permission
    assert not inline.has_change_permission
    assert not inline.has_delete_permission


def test_a_crafted_post_cannot_move_a_policy_version_to_another_organization(
    staff_client: Client, campaign: Campaign
) -> None:
    elsewhere = create_organization(
        name="Elsewhere",
        slug="elsewhere",
        owner=User.objects.create_user(email="elsewhere@example.com", password="x" * 12),
    )
    before = policies_of(campaign)
    [policy] = Policy.objects.filter(campaign=campaign)
    form = {
        "org": str(campaign.org_id),
        "product": str(campaign.product_id),
        "name": campaign.name,
        "status": campaign.status,
        "window_policy": campaign.window_policy,
        "is_default": "on",
        "policies-TOTAL_FORMS": "1",
        "policies-INITIAL_FORMS": "1",
        "policies-MIN_NUM_FORMS": "0",
        "policies-MAX_NUM_FORMS": "1000",
        "policies-0-id": str(policy.pk),
        "policies-0-campaign": str(campaign.pk),
        # The version moved to another organization: an UPDATE the trigger refuses.
        "policies-0-org": str(elsewhere.pk),
    }

    res = staff_client.post(reverse("admin:catalog_campaign_change", args=[campaign.pk]), form)

    assert res.status_code == 302, res.content.decode()[:2000]
    assert policies_of(campaign) == before
    policy.refresh_from_db()
    assert policy.org_id == campaign.org_id


def test_the_window_policy_is_read_only_in_the_change_form(
    staff_client: Client, product: Product
) -> None:
    """ADR-0035: set at creation, never changed; a posted value changes nothing."""
    owner = product.org.memberships.get(role="owner")
    campaign = create_campaign(actor=owner, product=product, name="Q4", window_policy="monthly")
    url = reverse("admin:catalog_campaign_change", args=[campaign.pk])
    form = {
        "name": "Q4",
        "status": "active",
        "window_policy": "per_communication",
        "policies-TOTAL_FORMS": "0",
        "policies-INITIAL_FORMS": "0",
        "policies-MIN_NUM_FORMS": "0",
        "policies-MAX_NUM_FORMS": "1000",
        "_save": "",
    }

    staff_client.post(url, form)

    campaign.refresh_from_db()
    assert campaign.window_policy == "monthly"
    page = staff_client.get(url)
    assert page.context["adminform"].form.fields["window_policy"].disabled

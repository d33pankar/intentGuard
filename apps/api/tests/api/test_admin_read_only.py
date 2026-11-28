"""Admin pages never write what only a service may write (2.1's admin hardening).

Admin edits bypass the services and the audit trail; Django's `LogEntry` records
staff edits, nothing more. So the fields a service owns are read-only, and the pages
whose rows only a service may create refuse to add:

- a customer's MID comes from `allocate_mid`, and a changed organization would move it
  away from its identifiers, communications and decisions;
- a product's or campaign's organization, and a campaign's product, tie it to rows
  that keep the old one, so they show as disabled fields offering only their value
  (disabled, not read-only, so the form still checks the unique constraints that
  include them); an added product or campaign would lack its Default campaign or its
  policy version 1;
- an organization added here would have no owner, and one with audit events can never
  be deleted (`PROTECT`, ADR-0016);
- an invitation's organization, email, role and expiry, and an API key's organization
  and scopes, decide whom it admits and what it may do, past `orgs.services`' checks;
- identity conflicts and audit events are history, as are the research registry's
  datasets, dataset versions and runs, which only the command line writes (ADR-0028),
  and annotation tasks, items, annotations and adjudications, which only the
  annotation services write (ADR-0029);
- a model version's status changes only with its promotion row, which the database
  requires, and versions are registered from the command line (ADR-0030).
"""

from __future__ import annotations

import pytest
from django.contrib import admin
from django.db.models import Model
from django.http import HttpRequest
from django.test import Client, RequestFactory
from django.urls import reverse

from intentguard.accounts.models import User
from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Campaign, Product
from intentguard.communications.models import Batch, BatchRecord
from intentguard.customers.models import Customer, CustomerMerge, IdentityConflict
from intentguard.datasets.models import (
    Adjudication,
    Annotation,
    AnnotationItem,
    AnnotationTask,
    Dataset,
    DatasetVersion,
)
from intentguard.experiments.models import ExperimentRun
from intentguard.modelregistry.models import ModelPromotion, ModelVersion
from intentguard.orgs.models import ApiKey, Invitation, Organization

pytestmark = pytest.mark.django_db

READ_ONLY_FIELDS: list[tuple[type[Model], set[str]]] = [
    (Customer, {"org", "mid", "merged_into", "merged_at"}),
    (Invitation, {"org", "email", "role", "expires_at"}),
    (ApiKey, {"org", "scopes"}),
    (Organization, {"mid_sequence", "review_sla_hours", "training_consent", "data_origin"}),
]
NO_ADD = [
    Customer,
    Product,
    Campaign,
    Organization,
    Invitation,
    ApiKey,
    IdentityConflict,
    CustomerMerge,
    AuditEvent,
    Batch,
    BatchRecord,
    Dataset,
    DatasetVersion,
    ExperimentRun,
    AnnotationTask,
    AnnotationItem,
    Annotation,
    Adjudication,
    ModelVersion,
    ModelPromotion,
]
# Nothing editable, nothing deletable: history, and what only services and jobs write.
HISTORY = [
    IdentityConflict,
    CustomerMerge,
    AuditEvent,
    Batch,
    BatchRecord,
    Dataset,
    DatasetVersion,
    ExperimentRun,
    AnnotationTask,
    AnnotationItem,
    Annotation,
    Adjudication,
    ModelVersion,
    ModelPromotion,
]


@pytest.fixture
def staff_request(db: None) -> HttpRequest:
    request = RequestFactory().get("/internal/admin/")
    request.user = User.objects.create_superuser(email="staff@example.com", password=None)
    return request


@pytest.mark.parametrize(
    ("model", "fields"), READ_ONLY_FIELDS, ids=lambda v: getattr(v, "__name__", "")
)
def test_fields_a_service_owns_are_read_only(
    model: type[Model], fields: set[str], staff_request: HttpRequest
) -> None:
    model_admin = admin.site._registry[model]
    assert fields <= set(model_admin.get_readonly_fields(staff_request, None))


@pytest.mark.parametrize("model", NO_ADD, ids=lambda m: m.__name__)
def test_rows_only_a_service_creates_cannot_be_added(
    model: type[Model], staff_request: HttpRequest
) -> None:
    assert not admin.site._registry[model].has_add_permission(staff_request)


@pytest.mark.parametrize("model", HISTORY, ids=lambda m: m.__name__)
def test_history_is_neither_changed_nor_deleted(
    model: type[Model], staff_request: HttpRequest
) -> None:
    model_admin = admin.site._registry[model]
    assert not model_admin.has_change_permission(staff_request, None)
    assert not model_admin.has_delete_permission(staff_request, None)


def test_an_organization_cannot_be_deleted(staff_request: HttpRequest) -> None:
    """Its audit events keep it (PROTECT): offboarding is a maintenance procedure
    (Phase 5), not an admin action."""
    assert not admin.site._registry[Organization].has_delete_permission(staff_request, None)


@pytest.fixture
def staff_client(db: None) -> Client:
    client = Client()
    client.force_login(User.objects.create_superuser(email="staff2@example.com", password=None))
    return client


def _form(page: object, name: str) -> object:
    return page.context["adminform"].form.fields[name]  # type: ignore[attr-defined]


def test_a_campaign_shows_its_product_and_organization_as_fixed_choices(
    staff_client: Client, product: Product
) -> None:
    campaign = Campaign.objects.get(product=product, is_default=True)

    page = staff_client.get(reverse("admin:catalog_campaign_change", args=[campaign.pk]))

    assert page.status_code == 200
    for name, value in (("org", campaign.org_id), ("product", product.pk)):
        field = _form(page, name)
        assert field.disabled  # type: ignore[attr-defined]
        assert list(field.queryset.values_list("pk", flat=True)) == [value]  # type: ignore[attr-defined]
    assert staff_client.get(reverse("admin:catalog_campaign_add")).status_code == 403


def test_a_posted_organization_or_product_changes_nothing(
    staff_client: Client, product: Product
) -> None:
    """A disabled field keeps its value whatever the request posts."""
    other = Organization.objects.create(name="Elsewhere", slug="elsewhere")
    campaign = Campaign.objects.get(product=product, is_default=True)
    url = reverse("admin:catalog_campaign_change", args=[campaign.pk])
    form = {
        "name": "Default",
        "status": "active",
        "window_policy": campaign.window_policy,
        "org": str(other.pk),
        "_save": "",
    }

    staff_client.post(url, form)

    campaign.refresh_from_db()
    assert campaign.org_id == product.org_id


@pytest.mark.parametrize("kind", ["product code", "campaign name"])
def test_a_taken_code_or_name_is_a_form_error_not_a_500(
    staff_client: Client, product: Product, kind: str
) -> None:
    """The unique constraints that include the organization still hold in the form:
    read-only, the organization left the form, and the duplicate reached the insert."""
    from intentguard.catalog.services import create_campaign, create_product

    owner = product.org.memberships.get(role="owner")
    if kind == "product code":
        create_product(actor=owner, code="silver-card", name="Silver Card")
        url = reverse("admin:catalog_product_change", args=[product.pk])
        form = {"code": "silver-card", "name": product.name, "description": "", "_save": ""}
    else:
        campaign = create_campaign(actor=owner, product=product, name="Q1")
        url = reverse("admin:catalog_campaign_change", args=[campaign.pk])
        form = {
            "name": "Default",
            "status": "active",
            "window_policy": campaign.window_policy,
            "_save": "",
        }

    response = staff_client.post(url, form)

    assert response.status_code == 200  # the page again, with the error
    assert response.context["adminform"].form.errors


def test_a_batch_records_staged_text_is_not_shown(staff_request: HttpRequest) -> None:
    model_admin = admin.site._registry[BatchRecord]
    assert "payload" not in model_admin.get_fields(staff_request, None)

"""The admin shows a customer's identifiers and never changes them.

Identity changes go through `customers.services`: phones are normalized to E.164
against the organization's region, a value another customer holds is refused, and
each kind's positions stay within the five slots. An editable inline skipped all of
that (and removing or renumbering an identifier left gaps that later adds collided
with), so staff see identifiers read-only.
"""

from __future__ import annotations

import pytest
from django.test import Client
from django.urls import reverse

from intentguard.accounts.models import User
from intentguard.customers.models import Customer, CustomerIdentifier
from intentguard.customers.services import add_identifier, resolve_customer
from intentguard.orgs.models import Membership

pytestmark = pytest.mark.django_db


@pytest.fixture
def customer(owner: Membership) -> Customer:
    stored = resolve_customer(actor=owner, phone="+91 90000 00001", full_name="Asha").customer
    add_identifier(actor=owner, customer=stored, kind="phone", value="+91 90000 00002")
    return stored


@pytest.fixture
def staff_client(db: None) -> Client:
    staff = User.objects.create_superuser(email="staff@example.com", password=None)
    client = Client()
    client.force_login(staff)
    return client


def identifiers_of(customer: Customer) -> list[tuple[str, int, str, str]]:
    rows = CustomerIdentifier.objects.filter(customer=customer).order_by("kind", "position")
    return list(rows.values_list("kind", "position", "value_normalized", "value_raw"))


def test_the_customer_page_shows_identifiers_read_only(
    staff_client: Client, customer: Customer
) -> None:
    page = staff_client.get(reverse("admin:customers_customer_change", args=[customer.pk]))

    assert page.status_code == 200
    [inline] = page.context["inline_admin_formsets"]
    assert inline.formset.model is CustomerIdentifier
    assert inline.has_view_permission
    assert not inline.has_add_permission
    assert not inline.has_change_permission
    assert not inline.has_delete_permission
    assert len(inline.formset.initial_forms) == 2
    html = page.content.decode()
    assert "+919000000002" in html  # shown,
    assert 'name="identifiers-0-position"' not in html  # never as an input
    assert 'name="identifiers-0-DELETE"' not in html


def test_a_crafted_post_neither_renumbers_nor_removes_identifiers(
    staff_client: Client, customer: Customer
) -> None:
    before = identifiers_of(customer)
    first, second = CustomerIdentifier.objects.filter(customer=customer).order_by("position")
    form = {
        "org": str(customer.org_id),
        "mid": customer.mid,
        "full_name": customer.full_name,
        "address": customer.address,
        "attributes": "{}",
        "identifiers-TOTAL_FORMS": "2",
        "identifiers-INITIAL_FORMS": "2",
        "identifiers-MIN_NUM_FORMS": "0",
        "identifiers-MAX_NUM_FORMS": "1000",
        # The first phone moved to position 4, the second one removed.
        "identifiers-0-id": str(first.pk),
        "identifiers-0-customer": str(customer.pk),
        "identifiers-0-kind": "phone",
        "identifiers-0-value_raw": first.value_raw,
        "identifiers-0-position": "4",
        "identifiers-1-id": str(second.pk),
        "identifiers-1-customer": str(customer.pk),
        "identifiers-1-kind": "phone",
        "identifiers-1-value_raw": second.value_raw,
        "identifiers-1-position": str(second.position),
        "identifiers-1-DELETE": "on",
    }

    res = staff_client.post(reverse("admin:customers_customer_change", args=[customer.pk]), form)

    assert res.status_code == 302, res.content.decode()[:2000]
    assert identifiers_of(customer) == before

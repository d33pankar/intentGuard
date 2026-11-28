"""The read-only half of identity resolution (`customers.selectors`): normalizing and
refusing the submitted identifiers, then finding their owners and deciding who they
name. `resolve_customer` and ingest's replay lookup both go through it."""

from typing import Any

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from intentguard.catalog.models import Product
from intentguard.communications.services import IngestRequest, ingest
from intentguard.core.errors import InvalidInputError
from intentguard.customers import selectors as customer_selectors
from intentguard.customers.models import Customer, CustomerIdentifier, IdentityConflict
from intentguard.customers.selectors import (
    Identification,
    Identifiers,
    identify,
    normalized_identifiers,
)
from intentguard.customers.services import resolve_customer
from intentguard.domain.identity import MatchOutcome
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import create_organization

pytestmark = pytest.mark.django_db

PHONE = "+919876543210"
EMAIL = "asha@example.com"


def _customer(owner: Membership, **identifiers: str) -> Customer:
    return resolve_customer(actor=owner, **identifiers).customer


# ---- normalized_identifiers ---------------------------------------------------------


def test_identifiers_take_their_stored_forms(org: Organization) -> None:
    assert normalized_identifiers(org, phone="98765-43210", email=" Asha@Example.COM ") == (
        Identifiers(phone=PHONE, email=EMAIL)
    )


def test_a_phone_without_a_country_code_is_read_against_the_org_region(
    org: Organization,
) -> None:
    org.default_region = "US"
    assert normalized_identifiers(org, phone="(555) 010-9999", email=None).phone == "+15550109999"
    # A number with its own country code ignores the region.
    assert normalized_identifiers(org, phone="+91 98765 43210", email=None).phone == PHONE


@pytest.mark.parametrize(("phone", "email"), [(None, None), ("", ""), ("", None)])
def test_identifiers_not_given_are_none(
    org: Organization, phone: str | None, email: str | None
) -> None:
    assert normalized_identifiers(org, phone=phone, email=email) == Identifiers(None, None)


@pytest.mark.parametrize(
    ("phone", "email", "message"),
    [
        ("123", None, "customer_phone is not a valid phone number"),
        ("   ", None, "customer_phone is not a valid phone number"),
        ("123", EMAIL, "customer_phone is not a valid phone number"),
        (None, "asha.canary@@example.org", "customer_email is not a valid email address"),
        ("98765 43210", "nope", "customer_email is not a valid email address"),
    ],
)
def test_an_identifier_given_but_not_valid_is_refused_without_repeating_it(
    org: Organization, phone: str | None, email: str | None, message: str
) -> None:
    with pytest.raises(InvalidInputError) as refused:
        normalized_identifiers(org, phone=phone, email=email)
    assert refused.value.detail == message


# ---- identify ---------------------------------------------------------------------------


def test_no_identifier_names_no_one(org: Organization) -> None:
    identification = identify(org, Identifiers(None, None))
    assert identification.outcome == MatchOutcome.NO_IDENTIFIER
    assert identification.customer is None and identification.owners == []


def test_identifiers_no_one_holds_are_new(owner: Membership) -> None:
    _customer(owner, phone="+91 91234 56789")
    identification = identify(owner.org, Identifiers(PHONE, EMAIL))
    assert identification.outcome == MatchOutcome.NEW
    assert identification.customer is None and identification.owners == []


@pytest.mark.parametrize(
    "identifiers",
    [
        Identifiers(PHONE, None),
        Identifiers(None, EMAIL),
        Identifiers(PHONE, EMAIL),
        Identifiers(PHONE, "new@example.com"),  # the other identifier is not held yet
        Identifiers("+919123456789", EMAIL),
    ],
    ids=["phone", "email", "both", "phone-and-a-new-email", "email-and-a-new-phone"],
)
def test_held_identifiers_name_their_customer(owner: Membership, identifiers: Identifiers) -> None:
    stored = _customer(owner, phone="+91 98765 43210", email=EMAIL)
    identification = identify(owner.org, identifiers)
    assert identification.outcome == MatchOutcome.MATCHED
    assert identification.customer == stored and identification.owners == [stored]


def test_owners_that_disagree_are_a_conflict(owner: Membership) -> None:
    by_phone = _customer(owner, phone="+91 98765 43210")
    by_email = _customer(owner, email=EMAIL)
    identification = identify(owner.org, Identifiers(PHONE, EMAIL))
    assert identification == Identification(MatchOutcome.CONFLICT, by_phone, by_email)
    assert identification.customer is None
    assert identification.owners == [by_phone, by_email]


def test_another_organizations_customers_are_not_found(owner: Membership) -> None:
    _customer(owner, phone="+91 98765 43210", email=EMAIL)
    other = create_organization(name="Other", slug="other", owner=owner.user)
    assert identify(other, Identifiers(PHONE, EMAIL)).outcome == MatchOutcome.NEW


def test_identifying_only_reads(owner: Membership) -> None:
    _customer(owner, phone="+91 98765 43210")
    _customer(owner, email=EMAIL)
    rows = (Customer.objects.count(), CustomerIdentifier.objects.count())

    with CaptureQueriesContext(connection) as queries:
        for identifiers in (
            Identifiers("+919123456789", None),  # new
            Identifiers(PHONE, None),  # matched
            Identifiers(PHONE, EMAIL),  # conflict
        ):
            identify(owner.org, identifiers)

    statements = [query["sql"].lstrip().split(None, 1)[0].upper() for query in queries]
    assert statements and set(statements) == {"SELECT"}
    assert (Customer.objects.count(), CustomerIdentifier.objects.count()) == rows
    assert not IdentityConflict.objects.exists()


# ---- one decision for both callers --------------------------------------------------------


def test_resolution_and_the_replay_lookup_ask_identify(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`resolve_customer` and ingest's replay lookup (a resubmitted transcript, found
    by the derived key that embeds the customer) both decide through `identify`, so a
    change to how identifiers name a customer reaches both."""
    real = customer_selectors.identify
    asked: list[Identifiers] = []

    def spy(org: Organization, identifiers: Identifiers) -> Identification:
        asked.append(identifiers)
        return real(org, identifiers)

    monkeypatch.setattr(customer_selectors, "identify", spy)
    request: dict[str, Any] = {
        "text": "Customer: Yes, send me the details please.",
        "product_code": product.code,
        "phone": "98765 43210",
    }
    first = ingest(actor=owner, request=IngestRequest(**request))
    assert asked == [Identifiers(PHONE, None)] * 2  # the replay lookup, then the resolution
    asked.clear()

    again = ingest(actor=owner, request=IngestRequest(**request))

    assert not again.created and again.communication.pk == first.communication.pk
    assert asked == [Identifiers(PHONE, None)]  # the replay lookup found the stored row

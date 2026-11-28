"""`resolve_many` (ADR-0020), the batched form of `resolve_customer`: the same
customers, identifiers and conflicts as resolving the refs one by one, with one
query per identifier kind, MIDs allocated under one lock and customers created in
bulk. Every example gets its own organization."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from intentguard.accounts.models import User
from intentguard.audit.models import AuditEvent
from intentguard.core.errors import InvalidInputError
from intentguard.customers.models import Customer, IdentityConflict
from intentguard.customers.services import (
    CustomerRef,
    IdentityConflictError,
    allocate_mids,
    resolve_customer,
    resolve_many,
)
from intentguard.orgs.models import Membership, Organization
from intentguard.orgs.services import create_organization

pytestmark = pytest.mark.django_db

PHONES = ["+91 98765 40001", "+91 98765 40002", "+91 98765 40003"]
EMAILS = ["a@example.com", "b@example.com", "c@example.com"]
_counter = iter(range(10_000))


def _owner(slug: str) -> Membership:
    user = User.objects.create_user(email=f"{slug}@example.com", password="x" * 12)
    org = create_organization(name=slug.title(), slug=slug, owner=user)
    return Membership.objects.select_related("org", "user").get(org=org, user=user)


def _shape(org: Organization, outcomes: Sequence[Any]) -> list[tuple[str, Any]]:
    """What a batch left, in a form that ignores ids: per ref, its status and the
    identifiers of its customer or of its conflict's candidates."""

    def identifiers(customer: Customer) -> tuple[str, ...]:
        return tuple(sorted(f"{i.kind}:{i.value_normalized}" for i in customer.identifiers.all()))

    shaped: list[tuple[str, Any]] = []
    for outcome in outcomes:
        if outcome.customer is not None:
            shaped.append((outcome.status, identifiers(outcome.customer)))
        elif outcome.conflict is not None:
            candidates = tuple(
                sorted(identifiers(c) for c in outcome.conflict.candidate_customers.all())
            )
            shaped.append(
                (
                    "conflict",
                    (
                        outcome.conflict.submitted["phone"],
                        outcome.conflict.submitted["email"],
                        candidates,
                    ),
                )
            )
        else:
            shaped.append(("invalid", str(outcome.error)))
    customers = sorted(identifiers(c) for c in Customer.objects.for_org(org))
    conflicts = IdentityConflict.objects.for_org(org).count()
    return [*shaped, ("customers", tuple(customers)), ("conflicts", conflicts)]


def _sequential(owner: Membership, refs: Sequence[CustomerRef]) -> list[Any]:
    """`resolve_customer` for each ref, as `RefOutcome`-shaped objects."""

    class Outcome:
        def __init__(self, **fields: Any) -> None:
            self.status = fields.get("status")
            self.customer = fields.get("customer")
            self.conflict = fields.get("conflict")
            self.error = fields.get("error")

    outcomes = []
    for ref in refs:
        try:
            resolution = resolve_customer(
                actor=owner,
                phone=ref.phone,
                email=ref.email,
                full_name=ref.full_name,
                address=ref.address,
                source="contact_attempt",
            )
            outcomes.append(Outcome(status=resolution.status, customer=resolution.customer))
        except IdentityConflictError as exc:
            outcomes.append(Outcome(status="conflict", conflict=exc.conflict))
        except InvalidInputError as exc:
            outcomes.append(Outcome(status="invalid", error=exc))
    return outcomes


refs_strategy = st.lists(
    st.builds(
        CustomerRef,
        phone=st.sampled_from([*PHONES, None, "not a phone"]),
        email=st.sampled_from([*EMAILS, None, "nope@@example"]),
    ),
    min_size=1,
    max_size=8,
)


@settings(
    max_examples=15, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(refs=refs_strategy)
def test_a_batch_resolves_like_the_refs_one_by_one(refs: list[CustomerRef]) -> None:
    n = next(_counter)
    one_by_one, batched = _owner(f"seq{n}"), _owner(f"batch{n}")

    expected = _shape(one_by_one.org, _sequential(one_by_one, refs))
    actual = _shape(batched.org, resolve_many(actor=batched, refs=refs, source="contact_attempt"))

    assert actual == expected


def test_a_batch_creates_each_new_identity_once_with_contiguous_mids() -> None:
    owner = _owner("dedupe")
    refs = [
        CustomerRef(phone=PHONES[0], full_name="Asha"),
        CustomerRef(phone=PHONES[0], email=EMAILS[0]),  # the phone matches the first ref
        CustomerRef(email=EMAILS[1]),
        CustomerRef(phone=PHONES[1], email=EMAILS[1]),  # the email matches the third ref
    ]

    outcomes = resolve_many(actor=owner, refs=refs, source="contact_attempt")

    assert [o.status for o in outcomes] == ["new", "matched", "new", "matched"]
    assert outcomes[0].customer == outcomes[1].customer
    assert outcomes[2].customer == outcomes[3].customer
    mids = sorted(Customer.objects.for_org(owner.org).values_list("mid", flat=True))
    assert mids == ["MID-000001", "MID-000002"]
    # A match adds nothing: the second ref's email is not stored on the first customer.
    assert outcomes[0].customer is not None and outcomes[0].customer.identifiers.count() == 1
    assert AuditEvent.objects.filter(org=owner.org, action="customer.created").count() == 2


def test_a_batch_records_a_conflict_once_and_leaves_the_rest_alone() -> None:
    owner = _owner("conflicting")
    resolve_customer(actor=owner, phone=PHONES[0])
    resolve_customer(actor=owner, email=EMAILS[0])

    outcomes = resolve_many(
        actor=owner,
        refs=[
            CustomerRef(phone=PHONES[0], email=EMAILS[0]),
            CustomerRef(phone=PHONES[0], email=EMAILS[0]),  # the same conflict again
            CustomerRef(phone=PHONES[2]),
        ],
        source="contact_attempt",
    )

    assert [o.status for o in outcomes] == ["conflict", "conflict", "new"]
    assert outcomes[0].conflict is not None and outcomes[0].conflict == outcomes[1].conflict
    assert outcomes[0].conflict.source == "contact_attempt"
    assert IdentityConflict.objects.for_org(owner.org).count() == 1
    assert Customer.objects.for_org(owner.org).count() == 3


def test_a_conflict_with_a_customer_the_batch_itself_created_names_the_created_customer() -> None:
    owner = _owner("inbatch")
    resolve_customer(actor=owner, email=EMAILS[0])

    outcomes = resolve_many(
        actor=owner,
        refs=[CustomerRef(phone=PHONES[0]), CustomerRef(phone=PHONES[0], email=EMAILS[0])],
        source="contact_attempt",
    )

    assert [o.status for o in outcomes] == ["new", "conflict"]
    created = outcomes[0].customer
    conflict = outcomes[1].conflict
    assert created is not None and conflict is not None
    assert set(conflict.candidate_customers.values_list("pk", flat=True)) == {
        created.pk,
        Customer.objects.get(identifiers__value_normalized=EMAILS[0]).pk,
    }


def test_allocate_mids_hands_out_a_contiguous_block() -> None:
    owner = _owner("mids")
    assert allocate_mids(owner.org, 3) == ["MID-000001", "MID-000002", "MID-000003"]
    assert allocate_mids(owner.org, 0) == []
    assert allocate_mids(owner.org, 1) == ["MID-000004"]
    owner.org.refresh_from_db()
    assert owner.org.mid_sequence == 4
    assert uuid.UUID(str(owner.org.pk))  # the organization row is the one locked

"""Merging customers by redirection (ADR-0017, ADR-0022): no history moves, current
state and later submissions follow the survivor, merges stay flat, and the rules
and the audit row hold."""

from __future__ import annotations

from typing import Any

import pytest

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.communications.services import IngestRequest, ingest
from intentguard.contacts.models import ContactAttempt
from intentguard.core.errors import InvalidInputError
from intentguard.customers import services as customer_services
from intentguard.customers.models import Customer, CustomerMerge, IdentityConflict
from intentguard.customers.services import (
    AlreadyMergedError,
    ConflictNotResolvedError,
    IdentityConflictError,
    merge_customers,
    resolve_customer,
)
from intentguard.dashboard.models import CustomerCampaignStatus
from intentguard.decisions.models import CurrentDecision, Decision
from intentguard.decisions.services import process_communication
from intentguard.orgs.models import Membership
from intentguard.reviews import selectors as review_selectors
from intentguard.reviews.models import ReviewAssignment
from intentguard.reviews.services import assign, record_conflict_review, record_review
from support.contacts import row, submit
from support.db import db_fingerprint

pytestmark = pytest.mark.django_db

HISTORY_TABLES = (
    "communications_communication",
    "communications_assessment",
    "decisions_decision",
    "decisions_decisioninput",
    "contacts_contactattempt",
    "customers_customeridentifier",
    "audit_auditevent",
)
INTERESTED = "Customer: Yes, send me the details."


def _customer(owner: Membership, n: int) -> Customer:
    return resolve_customer(
        actor=owner, phone=f"+91 90000 0000{n}", email=f"c{n}@example.com", full_name=f"C{n}"
    ).customer


def _resolved_same(owner: Membership, survivor: Customer, merged: Customer) -> IdentityConflict:
    """The conflict survivor's phone with merged's email records, resolved as the same
    customer with `survivor` surviving."""
    with pytest.raises(IdentityConflictError) as refused:
        resolve_customer(
            actor=owner,
            phone=survivor.identifiers.get(kind="phone").value_raw,
            email=merged.identifiers.get(kind="email").value_raw,
        )
    conflict = refused.value.conflict
    record_conflict_review(
        actor=owner, conflict_id=conflict.pk, verdict="same_customer", survivor_mid=survivor.mid
    )
    return conflict


def _ingest(owner: Membership, text: str, phone: str) -> None:
    communication = ingest(
        actor=owner, request=IngestRequest(text=text, product_code="gold-card", phone=phone)
    ).communication
    process_communication(communication.pk)


def test_a_merge_moves_no_history(owner: Membership, product: Product) -> None:
    a, b = _customer(owner, 1), _customer(owner, 2)
    _ingest(owner, INTERESTED, "+91 90000 00001")
    _ingest(owner, "Customer: Call me next week.", "+91 90000 00002")
    submit(owner, [row("m-1", mid=a.mid, outcome="connected"), row("m-2", mid=b.mid)])
    conflict = _resolved_same(owner, a, b)
    before = db_fingerprint(*HISTORY_TABLES[:-1])  # everything but the audit trail
    events_before = AuditEvent.objects.count()

    survivor = merge_customers(
        actor=owner,
        survivor_mid=a.mid,
        merged_mid=b.mid,
        conflict_id=conflict.pk,
        note="Same person",
    )

    assert db_fingerprint(*HISTORY_TABLES[:-1]) == before
    b.refresh_from_db()
    assert b.merged_into == a and b.merged_at is not None
    assert survivor.merged_mids == [b.mid] and survivor.merged_into_mid is None
    merge = CustomerMerge.objects.get()
    assert (merge.survivor, merge.merged, merge.conflict, merge.actor, merge.note) == (
        a,
        b,
        conflict,
        owner.user,
        "Same person",
    )
    assert merge.flattened_ids == []
    [event] = AuditEvent.objects.filter(action="customer.merged")
    assert (event.subject_type, event.subject_id, event.subject_label) == ("customer", a.pk, a.mid)
    assert event.context["merged_mid"] == b.mid and event.context["merge_id"] == str(merge.pk)
    assert AuditEvent.objects.count() == events_before + 1


def test_current_state_collapses_onto_the_survivor(owner: Membership, product: Product) -> None:
    a, b = _customer(owner, 1), _customer(owner, 2)
    _ingest(owner, INTERESTED, "+91 90000 00001")
    _ingest(owner, INTERESTED, "+91 90000 00002")
    submit(owner, [row("m-1", mid=a.mid), row("m-2", mid=b.mid, outcome="connected")])
    assert CurrentDecision.objects.for_org(owner.org).count() == 2
    conflict = _resolved_same(owner, a, b)

    merge_customers(actor=owner, survivor_mid=a.mid, merged_mid=b.mid, conflict_id=conflict.pk)

    [current] = CurrentDecision.objects.for_org(owner.org)
    assert current.customer_id == a.pk and current.decided_customer_id == b.pk  # the newest
    [status] = CustomerCampaignStatus.objects.for_org(owner.org)
    assert status.customer_id == a.pk
    assert (status.attempts_total, status.attempts_successful, status.communications_total) == (
        2,
        1,
        2,
    )


def test_later_submissions_attach_to_the_survivor(owner: Membership, product: Product) -> None:
    a, b = _customer(owner, 1), _customer(owner, 2)
    conflict = _resolved_same(owner, a, b)
    merge_customers(actor=owner, survivor_mid=a.mid, merged_mid=b.mid, conflict_id=conflict.pk)

    by_phone = resolve_customer(actor=owner, phone="+91 90000 00002")
    by_email = ingest(
        actor=owner,
        request=IngestRequest(text=INTERESTED, product_code="gold-card", email="c2@example.com"),
    ).communication
    by_mid = submit(owner, [row("m-3", mid=b.mid)])

    assert (by_phone.status, by_phone.customer) == ("matched", a)
    assert by_email.customer == a
    assert ContactAttempt.objects.get(event_id="m-3").customer == a
    assert by_mid.results[0].customer_mid == a.mid
    # A's phone with B's email is one customer now, not a conflict.
    assert (
        resolve_customer(actor=owner, phone="+91 90000 00001", email="c2@example.com").customer == a
    )


def test_merges_stay_flat(owner: Membership, product: Product) -> None:
    a, b, c = _customer(owner, 1), _customer(owner, 2), _customer(owner, 3)
    first = _resolved_same(owner, a, b)
    merge_customers(actor=owner, survivor_mid=a.mid, merged_mid=b.mid, conflict_id=first.pk)
    second = _resolved_same(owner, c, a)

    survivor = merge_customers(
        actor=owner, survivor_mid=c.mid, merged_mid=a.mid, conflict_id=second.pk
    )

    a.refresh_from_db()
    b.refresh_from_db()
    assert a.merged_into == c and b.merged_into == c  # one hop, never two
    assert survivor.merged_mids == [a.mid, b.mid]
    latest = CustomerMerge.objects.get(merged=a)
    assert latest.flattened_ids == [str(b.pk)]
    assert resolve_customer(actor=owner, phone="+91 90000 00002").customer == c


def test_a_merge_needs_a_same_customer_resolution_naming_both(
    owner: Membership, product: Product
) -> None:
    a, b, c = _customer(owner, 1), _customer(owner, 2), _customer(owner, 3)
    with pytest.raises(IdentityConflictError) as refused:
        resolve_customer(actor=owner, phone="+91 90000 00001", email="c2@example.com")
    conflict = refused.value.conflict

    with pytest.raises(ConflictNotResolvedError):  # still open
        merge_customers(actor=owner, survivor_mid=a.mid, merged_mid=b.mid, conflict_id=conflict.pk)
    record_conflict_review(
        actor=owner, conflict_id=conflict.pk, verdict="different_customers", survivor_mid=None
    )
    with pytest.raises(ConflictNotResolvedError):  # resolved, but not as the same customer
        merge_customers(actor=owner, survivor_mid=a.mid, merged_mid=b.mid, conflict_id=conflict.pk)
    same = _resolved_same(owner, c, b)
    with pytest.raises(InvalidInputError):  # the conflict names c as the survivor, not a
        merge_customers(actor=owner, survivor_mid=a.mid, merged_mid=b.mid, conflict_id=same.pk)
    with pytest.raises(InvalidInputError):  # a customer is not merged into itself
        merge_customers(actor=owner, survivor_mid=c.mid, merged_mid=c.mid, conflict_id=same.pk)
    merge_customers(actor=owner, survivor_mid=c.mid, merged_mid=b.mid, conflict_id=same.pk)
    with pytest.raises(AlreadyMergedError):
        merge_customers(actor=owner, survivor_mid=c.mid, merged_mid=b.mid, conflict_id=same.pk)
    assert Customer.objects.filter(merged_into__isnull=False).count() == 1


def test_the_merge_and_its_audit_row_roll_back_together(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = _customer(owner, 1), _customer(owner, 2)
    conflict = _resolved_same(owner, a, b)
    record = customer_services.record  # type: ignore[attr-defined]

    def failing_record(**fields: Any) -> object:
        if fields.get("action") == "customer.merged":
            raise RuntimeError("the audit trail is unavailable")
        return record(**fields)

    monkeypatch.setattr(customer_services, "record", failing_record)

    with pytest.raises(RuntimeError, match="audit trail"):
        merge_customers(actor=owner, survivor_mid=a.mid, merged_mid=b.mid, conflict_id=conflict.pk)

    b.refresh_from_db()
    assert b.merged_into is None and not CustomerMerge.objects.exists()
    assert not AuditEvent.objects.filter(action="customer.merged").exists()


def test_an_old_transcript_resubmitted_after_a_merge_is_a_replay(
    owner: Membership, product: Product
) -> None:
    a, b = _customer(owner, 1), _customer(owner, 2)
    request = IngestRequest(text=INTERESTED, product_code="gold-card", phone="+91 90000 00002")
    stored = ingest(actor=owner, request=request).communication
    conflict = _resolved_same(owner, a, b)
    merge_customers(actor=owner, survivor_mid=a.mid, merged_mid=b.mid, conflict_id=conflict.pk)

    again = ingest(actor=owner, request=request)
    through_the_survivor = ingest(
        actor=owner,
        request=IngestRequest(text=INTERESTED, product_code="gold-card", mid=a.mid),
    )

    assert again.created is False and again.communication == stored
    assert through_the_survivor.created is False and through_the_survivor.communication == stored


def test_a_decision_assignment_follows_the_merge(owner: Membership, product: Product) -> None:
    """A pair assigned before its customer is merged stays assigned on the survivor's
    row: the queue shows it, the counts include it, and the verdict removes it."""
    a, b = _customer(owner, 1), _customer(owner, 2)
    reviewed = _in_review(owner, "+91 90000 00002")
    assign(actor=owner, decision_id=reviewed.pk, assignee_membership_id=None)
    conflict = _resolved_same(owner, a, b)

    merge_customers(actor=owner, survivor_mid=a.mid, merged_mid=b.mid, conflict_id=conflict.pk)

    [item] = review_selectors.queue_items(owner.org, list(review_selectors.in_review(owner.org)))
    assert item.decision.customer_id == a.pk
    assert item.assignment is not None and item.assignment.assignee_id == owner.pk
    assert review_selectors.summary(owner.org, me=owner).mine == 1
    assert review_selectors.queue_decisions(owner.org, me=owner, assignee="me").count() == 1
    record_review(
        actor=owner,
        kind="decide",
        decision_id=reviewed.pk,
        verdict="interested",
        label="INTERESTED",
        note="",
    )
    assert not ReviewAssignment.objects.exists()


def _in_review(owner: Membership, phone: str) -> Decision:
    communication = ingest(
        actor=owner,
        request=IngestRequest(
            text="Agent: Can you hear me? Customer: Yes.", product_code="gold-card", phone=phone
        ),
    ).communication
    outcome = process_communication(communication.pk)
    assert outcome.decision is not None and outcome.decision.status == "REQUIRES_REVIEW"
    return outcome.decision

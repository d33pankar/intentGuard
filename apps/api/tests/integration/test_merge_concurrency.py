"""Two merges of one pair at once (ADR-0022): the customer rows are locked in
primary-key order, so one merge happens and the other finds it and is refused."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from intentguard.audit.models import AuditEvent
from intentguard.customers import selectors as customer_selectors
from intentguard.customers import services as customer_services
from intentguard.customers.models import Customer, CustomerMerge, IdentityConflict
from intentguard.customers.services import (
    AlreadyMergedError,
    ConflictAlreadyResolvedError,
    IdentityConflictError,
    merge_customers,
    resolve_customer,
)
from intentguard.orgs.models import Membership
from intentguard.reviews.models import Review
from intentguard.reviews.services import record_conflict_review

if TYPE_CHECKING:
    from conftest import Race

pytestmark = pytest.mark.django_db(transaction=True)


def _owner(owner: Membership) -> Membership:
    return Membership.objects.select_related("org", "user").get(pk=owner.pk)


def test_two_concurrent_merges_of_one_pair_leave_one(
    owner: Membership, monkeypatch: pytest.MonkeyPatch, race: Race
) -> None:
    a = resolve_customer(actor=owner, phone="+91 90000 00001", email="a@example.com").customer
    b = resolve_customer(actor=owner, phone="+91 90000 00002", email="b@example.com").customer
    with pytest.raises(IdentityConflictError) as refused:
        resolve_customer(actor=owner, phone="+91 90000 00001", email="b@example.com")
    conflict = refused.value.conflict
    record_conflict_review(
        actor=owner, conflict_id=conflict.pk, verdict="same_customer", survivor_mid=a.mid
    )
    flattening_map = customer_services.flattening_map  # type: ignore[attr-defined]

    def hold_with_the_rows_locked(*args: object) -> object:
        race.hold()  # called after both customer rows are locked
        return flattening_map(*args)  # type: ignore[arg-type]

    monkeypatch.setattr(customer_services, "flattening_map", hold_with_the_rows_locked)

    outcomes = race.run(
        lambda: merge_customers(
            actor=_owner(owner), survivor_mid=a.mid, merged_mid=b.mid, conflict_id=conflict.pk
        ),
        lambda: merge_customers(
            actor=_owner(owner), survivor_mid=a.mid, merged_mid=b.mid, conflict_id=conflict.pk
        ),
        in_turn=True,
    )

    merged = [o for o in outcomes if isinstance(o, Customer)]
    refused_merges = [o for o in outcomes if isinstance(o, AlreadyMergedError)]
    assert len(merged) == 1 and len(refused_merges) == 1, outcomes
    assert race.lock_waits == 1  # the second merge waited for the first one's locks
    assert CustomerMerge.objects.count() == 1
    assert Customer.objects.get(pk=b.pk).merged_into_id == a.pk


def _conflict(owner: Membership, phone: str, email: str) -> IdentityConflict:
    with pytest.raises(IdentityConflictError) as refused:
        resolve_customer(actor=owner, phone=phone, email=email)
    return refused.value.conflict


def test_two_reviewers_resolving_one_conflict_leave_one_verdict(
    owner: Membership, monkeypatch: pytest.MonkeyPatch, race: Race
) -> None:
    resolve_customer(actor=owner, phone="+91 90000 00001")
    resolve_customer(actor=owner, email="b@example.com")
    conflict = _conflict(owner, "+91 90000 00001", "b@example.com")
    conflict_or_404 = customer_selectors.conflict_or_404

    def load_then_wait(org: object, conflict_id: object) -> object:
        loaded = conflict_or_404(org, conflict_id)  # type: ignore[arg-type]
        race.hold()  # both reviewers read the conflict open before either locks it
        return loaded

    monkeypatch.setattr(customer_selectors, "conflict_or_404", load_then_wait)

    outcomes = race.run(
        lambda: record_conflict_review(
            actor=_owner(owner),
            conflict_id=conflict.pk,
            verdict="different_customers",
            survivor_mid=None,
        ),
        lambda: record_conflict_review(
            actor=_owner(owner),
            conflict_id=conflict.pk,
            verdict="not_actionable",
            survivor_mid=None,
        ),
        in_turn=True,
    )

    reviews = [o for o in outcomes if isinstance(o, Review)]
    refused = [o for o in outcomes if isinstance(o, ConflictAlreadyResolvedError)]
    assert len(reviews) == 1 and len(refused) == 1, outcomes
    conflict.refresh_from_db()
    assert conflict.verdict == reviews[0].verdict and Review.objects.count() == 1
    assert AuditEvent.objects.filter(action="identity_conflict.resolved").count() == 1


def test_a_verdict_and_a_merge_meeting_on_a_collapsible_conflict_agree(
    owner: Membership, monkeypatch: pytest.MonkeyPatch, race: Race
) -> None:
    """The merge resolves the conflicts it collapses under their locks and only while
    they are open: whichever commits first decides, and the row never contradicts the
    review."""
    a = resolve_customer(actor=owner, phone="+91 90000 00001", email="a@example.com").customer
    b = resolve_customer(actor=owner, phone="+91 90000 00002", email="b@example.com").customer
    first = _conflict(owner, "+91 90000 00001", "b@example.com")
    second = _conflict(owner, "+91 90000 00002", "a@example.com")  # collapsible by the merge
    record_conflict_review(
        actor=owner, conflict_id=first.pk, verdict="same_customer", survivor_mid=a.mid
    )
    conflict_or_404 = customer_selectors.conflict_or_404

    def load_then_wait(org: object, conflict_id: object) -> object:
        loaded = conflict_or_404(org, conflict_id)  # type: ignore[arg-type]
        race.hold()
        return loaded

    monkeypatch.setattr(customer_selectors, "conflict_or_404", load_then_wait)

    outcomes = race.run(
        lambda: record_conflict_review(
            actor=_owner(owner),
            conflict_id=second.pk,
            verdict="different_customers",
            survivor_mid=None,
        ),
        lambda: merge_customers(
            actor=_owner(owner), survivor_mid=a.mid, merged_mid=b.mid, conflict_id=first.pk
        ),
    )

    for outcome in outcomes:
        if isinstance(outcome, BaseException):
            assert isinstance(outcome, ConflictAlreadyResolvedError), outcome
    second.refresh_from_db()
    assert second.status == "resolved"
    reviewed = Review.objects.filter(conflict=second).exists()
    auto = AuditEvent.objects.filter(
        action="identity_conflict.auto_resolved", subject_id=second.pk
    ).exists()
    # Exactly one of the two settled it, and the row says what that one said.
    assert reviewed != auto
    assert second.verdict == ("different_customers" if reviewed else "same_customer")
    assert CustomerMerge.objects.count() == 1  # the merge itself always happens

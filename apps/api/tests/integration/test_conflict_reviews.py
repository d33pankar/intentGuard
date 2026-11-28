"""Identity conflicts resolved by reviewers (ADR-0022): a verdict is a review with its
audit row (EC4b), a `same_customer` verdict names the survivor, a settled disagreement
is remembered, assignments follow the conflict, and a merge resolves the conflicts
it collapses."""

from __future__ import annotations

import pytest
from django.db import connection, transaction

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.core.errors import InvalidInputError
from intentguard.customers.models import IdentityConflict
from intentguard.customers.services import (
    ConflictAlreadyResolvedError,
    IdentityConflictError,
    merge_customers,
    resolve_customer,
)
from intentguard.orgs.models import Membership
from intentguard.reviews import selectors as review_selectors
from intentguard.reviews.models import Review, ReviewAssignment
from intentguard.reviews.services import assign_conflict, record_conflict_review
from support.contacts import row, statuses, submit

pytestmark = pytest.mark.django_db

PHONE_A, EMAIL_A = "+91 90000 00001", "a@example.com"
PHONE_B, EMAIL_B = "+91 90000 00002", "b@example.com"


def _conflict(owner: Membership, phone: str, email: str) -> IdentityConflict:
    with pytest.raises(IdentityConflictError) as refused:
        resolve_customer(actor=owner, phone=phone, email=email)
    return refused.value.conflict


def _pair(owner: Membership) -> tuple[str, str, IdentityConflict]:
    """Customers A (phone A, email A) and B (phone B, email B), and the conflict A's
    phone with B's email records; returns their MIDs."""
    a = resolve_customer(actor=owner, phone=PHONE_A, email=EMAIL_A, full_name="Asha").customer
    b = resolve_customer(actor=owner, phone=PHONE_B, email=EMAIL_B, full_name="Asha V").customer
    return a.mid, b.mid, _conflict(owner, PHONE_A, EMAIL_B)


def _events(action: str) -> list[AuditEvent]:
    return list(AuditEvent.objects.filter(action=action).order_by("created_at"))


def test_a_resolution_is_a_review_with_its_audit_row(owner: Membership) -> None:
    _, _, conflict = _pair(owner)

    with transaction.atomic():
        review = record_conflict_review(
            actor=owner,
            conflict_id=conflict.pk,
            verdict="not_actionable",
            survivor_mid=None,
            note="Cannot tell from the submission",
        )
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")  # the deferred trigger agrees

    conflict.refresh_from_db()
    # The row carries a fixed summary; the reviewer's note stays on the review.
    assert (conflict.status, conflict.verdict, conflict.resolution) == (
        "resolved",
        "not_actionable",
        "not actionable",
    )
    assert review.note == "Cannot tell from the submission"
    assert conflict.resolved_by == owner.user and conflict.resolved_at is not None
    assert conflict.survivor is None
    assert (review.kind, review.verdict, review.conflict_id, review.decision_id) == (
        "conflict",
        "not_actionable",
        conflict.pk,
        None,
    )
    [event] = _events("identity_conflict.resolved")
    assert (event.subject_type, event.subject_id) == ("review", review.pk)
    assert event.context["conflict_id"] == str(conflict.pk) and event.context["verdict"] == (
        "not_actionable"
    )
    assert sorted(event.context["candidate_customer_ids"]) == sorted(
        str(c.pk) for c in conflict.candidate_customers.all()
    )


def test_same_customer_names_one_of_the_candidates(owner: Membership) -> None:
    a_mid, _, conflict = _pair(owner)

    for survivor, field in ((None, "survivor_mid"), ("MID-000099", "survivor_mid")):
        with pytest.raises(InvalidInputError) as refused:
            record_conflict_review(
                actor=owner, conflict_id=conflict.pk, verdict="same_customer", survivor_mid=survivor
            )
        assert [f.field for f in refused.value.fields] == [field]
    with pytest.raises(InvalidInputError) as named:
        record_conflict_review(
            actor=owner, conflict_id=conflict.pk, verdict="different_customers", survivor_mid=a_mid
        )
    assert [f.field for f in named.value.fields] == ["survivor_mid"]
    assert conflict.reviews.count() == 0 and IdentityConflict.objects.get().status == "open"

    review = record_conflict_review(
        actor=owner, conflict_id=conflict.pk, verdict="same_customer", survivor_mid=a_mid
    )

    conflict.refresh_from_db()
    assert conflict.survivor_mid == a_mid and review.survivor_mid == a_mid
    assert conflict.resolution == f"resolved as the same customer; {a_mid} survives"
    with pytest.raises(ConflictAlreadyResolvedError):
        record_conflict_review(
            actor=owner, conflict_id=conflict.pk, verdict="different_customers", survivor_mid=None
        )
    assert Review.objects.count() == 1


@pytest.mark.parametrize(
    ("verdict", "remembered"),
    [("different_customers", True), ("same_customer", True), ("not_actionable", False)],
)
def test_a_settled_disagreement_is_remembered(
    owner: Membership, product: Product, verdict: str, remembered: bool
) -> None:
    """The same phone and email again, after the verdict: a 409 naming the resolved
    conflict and nothing written, unless the verdict left it open for a new try."""
    a_mid, _, conflict = _pair(owner)
    record_conflict_review(
        actor=owner,
        conflict_id=conflict.pk,
        verdict=verdict,
        survivor_mid=a_mid if verdict == "same_customer" else None,
    )
    events_before = AuditEvent.objects.count()

    with pytest.raises(IdentityConflictError) as again:
        resolve_customer(actor=owner, phone=PHONE_A, email=EMAIL_B, full_name="Someone")

    if remembered:
        assert again.value.conflict == conflict
        assert again.value.instance == f"/api/v1/identity-conflicts/{conflict.pk}"
        assert "already reviewed" in str(again.value.detail)
        assert IdentityConflict.objects.count() == 1
        assert AuditEvent.objects.count() == events_before
        # The batch path (a contact import) meets the same answer.
        report = submit(owner, [row("rem-1", phone=PHONE_A, email=EMAIL_B)])
        assert statuses(report) == ["identity_conflict"]
        assert report.results[0].conflict_id == conflict.pk
        assert IdentityConflict.objects.count() == 1
    else:
        assert again.value.conflict != conflict and again.value.conflict.status == "open"
        assert IdentityConflict.objects.count() == 2


def test_assignments_follow_the_conflict(owner: Membership, analyst: Membership) -> None:
    _, _, conflict = _pair(owner)

    assignment = assign_conflict(actor=owner, conflict_id=conflict.pk, assignee_membership_id=None)
    again = assign_conflict(actor=owner, conflict_id=conflict.pk, assignee_membership_id=None)

    assert (assignment.subject_kind, assignment.conflict_id, assignment.assignee_id) == (
        "conflict",
        conflict.pk,
        owner.pk,
    )
    assert again.pk == assignment.pk and len(_events("review.assigned")) == 1
    with pytest.raises(InvalidInputError):  # an analyst may not decide
        assign_conflict(actor=owner, conflict_id=conflict.pk, assignee_membership_id=analyst.pk)
    record_conflict_review(
        actor=owner, conflict_id=conflict.pk, verdict="not_actionable", survivor_mid=None
    )
    assert not ReviewAssignment.objects.filter(conflict=conflict).exists()
    with pytest.raises(ConflictAlreadyResolvedError):
        assign_conflict(actor=owner, conflict_id=conflict.pk, assignee_membership_id=None)


def test_a_merge_resolves_the_conflicts_it_collapses(owner: Membership) -> None:
    """Two disagreements between the same two customers (A's phone with B's email, and
    B's phone with A's email): the reviewer resolves one, the merge settles the other,
    with its own event and no review."""
    a_mid, b_mid, first = _pair(owner)
    second = _conflict(owner, PHONE_B, EMAIL_A)
    assign_conflict(actor=owner, conflict_id=second.pk, assignee_membership_id=None)
    record_conflict_review(
        actor=owner, conflict_id=first.pk, verdict="same_customer", survivor_mid=a_mid
    )

    survivor = merge_customers(
        actor=owner, survivor_mid=a_mid, merged_mid=b_mid, conflict_id=first.pk
    )

    second.refresh_from_db()
    assert survivor.mid == a_mid and survivor.merged_mids == [b_mid]
    assert (second.status, second.verdict, second.survivor_mid) == (
        "resolved",
        "same_customer",
        a_mid,
    )
    assert second.resolution == f"resolved by merge into {a_mid}"
    assert second.reviews.count() == 0
    # Its assignment stays as a row (the merge is the customers slice's, the assignment
    # the reviews slice's) but counts for nothing: the queue and the counts read open
    # conflicts only.
    assert ReviewAssignment.objects.filter(conflict=second).exists()
    assert list(review_selectors.queue_conflicts(owner.org, me=owner)) == []
    counts = review_selectors.summary(owner.org, me=owner)
    assert (counts.conflicts_open, counts.conflicts_mine, counts.conflicts_unassigned) == (0, 0, 0)
    [auto] = _events("identity_conflict.auto_resolved")
    assert (auto.subject_type, auto.subject_id) == ("identity_conflict", second.pk)
    [merged] = _events("customer.merged")
    assert merged.context["auto_resolved_conflict_ids"] == [str(second.pk)]
    # A's phone with B's email is now one customer: no conflict at all.
    assert resolve_customer(actor=owner, phone=PHONE_A, email=EMAIL_B).customer.mid == a_mid


def test_a_conflict_with_a_candidate_outside_the_group_stays_open(owner: Membership) -> None:
    a_mid, b_mid, conflict = _pair(owner)
    resolve_customer(actor=owner, phone="+91 90000 00003", email="c@example.com")
    outside = _conflict(owner, PHONE_B, "c@example.com")  # B with a third customer
    record_conflict_review(
        actor=owner, conflict_id=conflict.pk, verdict="same_customer", survivor_mid=a_mid
    )

    merge_customers(actor=owner, survivor_mid=a_mid, merged_mid=b_mid, conflict_id=conflict.pk)

    outside.refresh_from_db()
    assert outside.status == "open" and outside.effective_candidate_mids == [a_mid, "MID-000003"]
    assert not AuditEvent.objects.filter(action="identity_conflict.auto_resolved").exists()


def test_a_stale_candidate_names_its_survivor(owner: Membership) -> None:
    """Three records of one person: once B is merged into A, the conflict B shares
    with C is about A and C, so A may survive it and the merge of C into A follows."""
    a_mid, b_mid, first = _pair(owner)
    resolve_customer(actor=owner, phone="+91 90000 00003", email="c@example.com")
    second = _conflict(owner, PHONE_B, "c@example.com")
    record_conflict_review(
        actor=owner, conflict_id=first.pk, verdict="same_customer", survivor_mid=a_mid
    )
    merge_customers(actor=owner, survivor_mid=a_mid, merged_mid=b_mid, conflict_id=first.pk)

    second.refresh_from_db()
    assert sorted(second.candidate_mids) == [b_mid, "MID-000003"]  # as recorded
    assert second.effective_candidate_mids == [a_mid, "MID-000003"]  # as judged
    with pytest.raises(InvalidInputError):  # B is no survivor: it was merged away
        record_conflict_review(
            actor=owner, conflict_id=second.pk, verdict="same_customer", survivor_mid=b_mid
        )
    record_conflict_review(
        actor=owner, conflict_id=second.pk, verdict="same_customer", survivor_mid=a_mid
    )
    survivor = merge_customers(
        actor=owner, survivor_mid=a_mid, merged_mid="MID-000003", conflict_id=second.pk
    )
    assert survivor.merged_mids == [b_mid, "MID-000003"]


def test_a_merge_collapses_a_conflict_through_a_flattened_member(owner: Membership) -> None:
    """X was merged into M; a conflict recorded earlier between X and S collapses when
    M is merged into S, because X then points at S too."""
    x = resolve_customer(actor=owner, phone="+91 90000 00011", email="x@example.com").customer
    m = resolve_customer(actor=owner, phone="+91 90000 00012", email="m@example.com").customer
    s_ = resolve_customer(actor=owner, phone="+91 90000 00013", email="s@example.com").customer
    x_with_s = _conflict(owner, "+91 90000 00011", "s@example.com")  # {X, S}
    x_with_m = _conflict(owner, "+91 90000 00011", "m@example.com")  # {X, M}
    record_conflict_review(
        actor=owner, conflict_id=x_with_m.pk, verdict="same_customer", survivor_mid=m.mid
    )
    merge_customers(actor=owner, survivor_mid=m.mid, merged_mid=x.mid, conflict_id=x_with_m.pk)
    x_with_s.refresh_from_db()
    assert x_with_s.status == "open"  # {M, S} today: still two customers
    m_with_s = _conflict(owner, "+91 90000 00012", "s@example.com")
    record_conflict_review(
        actor=owner, conflict_id=m_with_s.pk, verdict="same_customer", survivor_mid=s_.mid
    )

    survivor = merge_customers(
        actor=owner, survivor_mid=s_.mid, merged_mid=m.mid, conflict_id=m_with_s.pk
    )

    x_with_s.refresh_from_db()
    assert survivor.merged_mids == [x.mid, m.mid]
    assert (x_with_s.status, x_with_s.survivor_mid) == ("resolved", s_.mid)

"""EC4b in the database (ADR-0019, `reviews/0003_audit_invariants`): a review commits
only with its audit event, and a human decision version only with its review.

The checks are deferred constraint triggers, so they run at commit, or at `SET
CONSTRAINTS ALL IMMEDIATE`, which a test runs inside a savepoint to see the refusal
without losing its transaction."""

from __future__ import annotations

import pytest
from django.db import IntegrityError, connection, transaction

from intentguard.catalog.models import Product
from intentguard.communications.services import IngestRequest, ingest
from intentguard.core.db import sqlstate
from intentguard.decisions.models import Decision
from intentguard.decisions.services import process_communication
from intentguard.orgs.models import Membership
from intentguard.reviews.models import Review
from intentguard.reviews.services import record_review

pytestmark = pytest.mark.django_db

INTEGRITY_CONSTRAINT_VIOLATION = "23000"
BARE = "Agent: Can you hear me? Customer: Yes."


@pytest.fixture
def reviewed(owner: Membership, product: Product) -> Decision:
    communication = ingest(
        actor=owner, request=IngestRequest(text=BARE, product_code="gold-card", phone="9000000001")
    ).communication
    decision = process_communication(communication.pk).decision
    assert decision is not None
    return decision


def _human_version(reviewed: Decision, owner: Membership) -> Decision:
    return Decision.objects.create(
        org=reviewed.org,
        customer=reviewed.customer,
        campaign=reviewed.campaign,
        window_id=reviewed.window_id,
        version=reviewed.version + 1,
        status="DECIDED",
        engine_resolution="Not interested",
        to_stop=True,
        aggregate_score=reviewed.aggregate_score,
        policy=reviewed.policy,
        reason="test",
        source="review",
        created_by=owner.user,
        supersedes=reviewed,
    )


def _check_now() -> None:
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_a_human_version_without_its_review_is_refused_at_commit(
    reviewed: Decision, owner: Membership
) -> None:
    with pytest.raises(IntegrityError) as refused, transaction.atomic():
        _human_version(reviewed, owner)
        _check_now()
    assert sqlstate(refused.value) == INTEGRITY_CONSTRAINT_VIOLATION
    assert "has no review" in str(refused.value)
    assert Decision.objects.count() == 1


def test_a_review_without_its_audit_event_is_refused_at_commit(
    reviewed: Decision, owner: Membership
) -> None:
    with pytest.raises(IntegrityError) as refused, transaction.atomic():
        resulting = _human_version(reviewed, owner)
        Review.objects.create(
            org=reviewed.org,
            kind="decide",
            decision=reviewed,
            resulting_decision=resulting,
            reviewer=owner.user,
            reviewer_role=owner.role,
            verdict="not_interested",
            label="DISENGAGED",
        )
        _check_now()
    assert sqlstate(refused.value) == INTEGRITY_CONSTRAINT_VIOLATION
    assert "has no audit event" in str(refused.value)
    assert Review.objects.count() == 0 and Decision.objects.count() == 1


def test_a_recorded_review_satisfies_both(reviewed: Decision, owner: Membership) -> None:
    review = record_review(
        actor=owner,
        kind="decide",
        decision_id=reviewed.pk,
        verdict="not_interested",
        label="DISENGAGED",
        note="",
    )
    with transaction.atomic():
        _check_now()  # nothing raised: the event and the review are there
    assert Review.objects.get(pk=review.pk).resulting_decision is not None

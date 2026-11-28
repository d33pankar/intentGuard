"""Two reviewers deciding one decision at once: the customer lock orders them, and the
second finds the version superseded (ADR-0019)."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest

from intentguard.accounts.models import User
from intentguard.catalog.models import Product
from intentguard.communications.services import IngestRequest, ingest
from intentguard.decisions import services as decision_services
from intentguard.decisions.models import Decision
from intentguard.decisions.services import DecisionSupersededError, process_communication
from intentguard.orgs.models import Membership, Organization, Role
from intentguard.reviews.models import Review, ReviewAssignment
from intentguard.reviews.services import assign, record_review

if TYPE_CHECKING:
    from conftest import Race

pytestmark = pytest.mark.django_db(transaction=True)

BARE = "Agent: Can you hear me? Customer: Yes."


def test_two_reviewers_deciding_at_once_one_wins(
    owner: Membership,
    org: Organization,
    product: Product,
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    second_user = User.objects.create_user(email="second@example.com", password="x" * 12)
    second = Membership.objects.create(org=org, user=second_user, role=Role.REVIEWER)
    communication = ingest(
        actor=owner, request=IngestRequest(text=BARE, product_code="gold-card", phone="9000000001")
    ).communication
    reviewed = process_communication(communication.pk).decision
    assert reviewed is not None
    next_version = decision_services._next_version

    def hold_with_the_lock_held(
        customer_id: uuid.UUID, campaign_id: uuid.UUID, window_id: str
    ) -> int:
        race.hold()
        return next_version(customer_id, campaign_id, window_id)

    monkeypatch.setattr(decision_services, "_next_version", hold_with_the_lock_held)

    def decide_as(membership_id: uuid.UUID, verdict: str) -> Review:
        member = Membership.objects.select_related("org", "user").get(pk=membership_id)
        return record_review(
            actor=member,
            kind="decide",
            decision_id=reviewed.pk,
            verdict=verdict,
            label="DISENGAGED" if verdict == "not_interested" else "INTERESTED",
            note="",
        )

    outcomes = race.run(
        lambda: decide_as(owner.pk, "not_interested"),
        lambda: decide_as(second.pk, "interested"),
        in_turn=True,
    )

    assert race.lock_waits == 1  # the second waited for the first's customer lock
    kinds = sorted(type(outcome).__name__ for outcome in outcomes)
    assert kinds == ["DecisionSupersededError", "Review"], outcomes
    assert Review.objects.count() == 1 and Decision.objects.count() == 2
    winner = next(o for o in outcomes if isinstance(o, Review))
    loser = next(o for o in outcomes if isinstance(o, DecisionSupersededError))
    assert winner.resulting_decision is not None and winner.resulting_decision.version == 2
    assert loser.code == "decision_superseded"


def test_an_assignment_waits_for_a_verdict_in_flight_and_finds_the_pair_closed(
    owner: Membership,
    org: Organization,
    product: Product,
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`assign` takes the same customer lock as a verdict, so it cannot slip an
    assignment onto a pair a verdict is closing (the leftover would pre-assign the
    customer's next review to someone who never worked it)."""
    second_user = User.objects.create_user(email="second@example.com", password="x" * 12)
    second = Membership.objects.create(org=org, user=second_user, role=Role.REVIEWER)
    communication = ingest(
        actor=owner, request=IngestRequest(text=BARE, product_code="gold-card", phone="9000000001")
    ).communication
    reviewed = process_communication(communication.pk).decision
    assert reviewed is not None
    next_version = decision_services._next_version

    def hold_with_the_lock_held(
        customer_id: uuid.UUID, campaign_id: uuid.UUID, window_id: str
    ) -> int:
        race.hold()
        return next_version(customer_id, campaign_id, window_id)

    monkeypatch.setattr(decision_services, "_next_version", hold_with_the_lock_held)

    def decide() -> Review:
        member = Membership.objects.select_related("org", "user").get(pk=owner.pk)
        return record_review(
            actor=member,
            kind="decide",
            decision_id=reviewed.pk,
            verdict="not_interested",
            label="DISENGAGED",
            note="",
        )

    def take_it() -> ReviewAssignment:
        member = Membership.objects.select_related("org", "user").get(pk=second.pk)
        return assign(actor=member, decision_id=reviewed.pk, assignee_membership_id=None)

    verdict, assignment = race.run(decide, take_it, in_turn=True)

    assert race.lock_waits == 1  # the assignment waited for the verdict's customer lock
    assert isinstance(verdict, Review), verdict
    assert isinstance(assignment, DecisionSupersededError), assignment
    assert not ReviewAssignment.objects.exists()

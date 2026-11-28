"""The review workflow (ADR-0019): a verdict is one transaction that writes a new
decision version, a labelled example, the review and its audit event; the queue is
derived from current state; assignments only coordinate the work."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from intentguard.accounts.models import User
from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.catalog.services import add_policy_version
from intentguard.communications.models import Communication
from intentguard.communications.services import IngestRequest, ingest
from intentguard.core.errors import ForbiddenError, InvalidInputError, NotFoundError
from intentguard.customers.models import Customer
from intentguard.customers.services import resolve_customer
from intentguard.dashboard import selectors as dashboard_selectors
from intentguard.datasets import selectors as dataset_selectors
from intentguard.datasets.models import LabeledExample
from intentguard.decisions.models import Decision
from intentguard.decisions.selectors import current_decision_for, decision_for_communication
from intentguard.decisions.services import (
    DecisionSupersededError,
    NoChangeError,
    NotInReviewError,
    OptOutLockedError,
    process_communication,
)
from intentguard.orgs.models import Membership, Organization, Role
from intentguard.orgs.services import update_organization
from intentguard.reviews import selectors, services
from intentguard.reviews.models import Review, ReviewAssignment
from support import windows

pytestmark = pytest.mark.django_db

BARE = "Agent: Can you hear me? Customer: Yes."
INTERESTED = "Customer: Yes, I'm very interested! Please sign me up today."
OPT_OUT = "Agent: Hi! Customer: Please put me on your do not call list."
REASON = "The customer called back and asked us to stop."


def _score(owner: Membership, text: str, phone: str) -> tuple[Communication, Decision]:
    communication = ingest(
        actor=owner, request=IngestRequest(text=text, product_code="gold-card", phone=phone)
    ).communication
    outcome = process_communication(communication.pk)
    assert outcome.decision is not None
    return communication, outcome.decision


def _member(org: Organization, email: str, role: str) -> Membership:
    user = User.objects.create_user(email=email, password="correct-horse-battery-staple")
    return Membership.objects.create(org=org, user=user, role=role)


@pytest.fixture
def reviewer(org: Organization) -> Membership:
    return _member(org, "reviewer@example.com", Role.REVIEWER)


def _decide(reviewer: Membership, decision: Decision, **overrides: Any) -> Review:
    fields: dict[str, Any] = {
        "kind": "decide",
        "decision_id": decision.pk,
        "verdict": "not_interested",
        "label": "DISENGAGED",
        "note": "Only confirmed hearing us",
    }
    fields.update(overrides)
    return services.record_review(actor=reviewer, **fields)


def _override(reviewer: Membership, decision: Decision, **overrides: Any) -> Review:
    fields: dict[str, Any] = {
        "kind": "override",
        "decision_id": decision.pk,
        "verdict": "not_interested",
        "label": None,
        "note": REASON,
    }
    fields.update(overrides)
    return services.record_review(actor=reviewer, **fields)


def test_deciding_writes_a_version_an_example_the_review_and_the_event(
    owner: Membership, reviewer: Membership, product: Product
) -> None:
    communication, reviewed = _score(owner, BARE, "9000000001")
    assert reviewed.status == "REQUIRES_REVIEW"
    services.assign(actor=reviewer, decision_id=reviewed.pk, assignee_membership_id=None)

    review = _decide(reviewer, reviewed)

    resulting = review.resulting_decision
    assert resulting is not None
    assert (resulting.version, resulting.source, resulting.supersedes_id) == (
        2,
        "review",
        reviewed.pk,
    )
    assert resulting.created_by == reviewer.user and resulting.author_display == reviewer.user.email
    assert (resulting.status, resulting.engine_resolution, resulting.to_stop) == (
        "DECIDED",
        "Not interested",
        True,
    )
    assert (resulting.policy_id, resulting.aggregate_score) == (
        reviewed.policy_id,
        reviewed.aggregate_score,
    )
    assert [i.assessment_id for i in resulting.inputs.all()] == [
        i.assessment_id for i in reviewed.inputs.all()
    ]
    assert (review.kind, review.verdict, review.label, review.note) == (
        "decide",
        "not_interested",
        "DISENGAGED",
        "Only confirmed hearing us",
    )
    assert review.reviewer == reviewer.user and review.reviewer_role == "reviewer"
    example = review.labeled_example
    assert example is not None
    assessment = reviewed.inputs.get().assessment
    assert (example.label, example.source, example.annotator, example.annotator_role) == (
        "DISENGAGED",
        "review",
        reviewer.user,
        "reviewer",
    )
    assert (example.origin, example.consent) == ("real", "not_granted")
    assert example.communication == communication and example.assessment == assessment
    assert (
        example.text_sha256 == communication.text_sha256 and example.policy_id == reviewed.policy_id
    )
    assert (example.model_version_id, example.model_label, example.model_score) == (
        assessment.model_version_id,
        assessment.label,
        assessment.score,
    )
    # Current state moved on: the pair left the queue, and every reader sees the verdict.
    current = current_decision_for(owner.org, reviewed.customer, reviewed.campaign)
    assert current is not None and current.pk == resulting.pk
    assert not selectors.in_review(owner.org).exists()
    assert decision_for_communication(communication) == resulting
    assert [r.pk for r in dashboard_selectors.results(owner.org)] == [resulting.pk]
    assert not ReviewAssignment.objects.exists()
    event = AuditEvent.objects.get(action="review.recorded")
    assert (event.subject_type, event.subject_id, event.subject_label) == (
        "review",
        review.pk,
        reviewed.customer.mid,
    )
    assert event.actor_user_id == reviewer.user_id and event.actor_role == "reviewer"
    assert event.changes == {
        "status": {"before": "REQUIRES_REVIEW", "after": "DECIDED"},
        "engine_resolution": {"before": None, "after": "Not interested"},
        "to_stop": {"before": None, "after": True},
    }
    assert event.context["resulting_decision_id"] == str(resulting.pk)
    assert event.context["labeled_example_id"] == str(example.pk)
    assert "note" not in event.context and "Only confirmed" not in str(event.context)


def test_a_superseded_or_decided_version_cannot_be_decided(
    owner: Membership, reviewer: Membership, product: Product
) -> None:
    _, reviewed = _score(owner, BARE, "9000000001")
    first = _decide(reviewer, reviewed)

    with pytest.raises(DecisionSupersededError):
        _decide(reviewer, reviewed)
    assert first.resulting_decision is not None
    with pytest.raises(NotInReviewError):
        _decide(reviewer, first.resulting_decision)
    assert Review.objects.count() == 1 and Decision.objects.count() == 2


def test_overriding_a_decided_engine_decision(
    owner: Membership, reviewer: Membership, product: Product
) -> None:
    _, decided = _score(owner, INTERESTED, "9000000001")

    review = _override(reviewer, decided)

    resulting = review.resulting_decision
    assert resulting is not None and resulting.source == "override" and resulting.version == 2
    assert (resulting.engine_resolution, resulting.to_stop) == ("Not interested", True)
    assert review.labeled_example is None  # no label was given
    event = AuditEvent.objects.get(action="decision.overridden")
    assert event.subject_id == review.pk and event.changes["to_stop"] == {
        "before": False,
        "after": True,
    }
    # An override may carry a label; then an example with that source is written.
    again = _override(reviewer, resulting, verdict="interested", label="INTERESTED")
    assert again.labeled_example is not None and again.labeled_example.source == "override"
    assert LabeledExample.objects.count() == 1


def test_an_override_that_changes_nothing_is_refused(
    owner: Membership, reviewer: Membership, product: Product
) -> None:
    _, decided = _score(owner, INTERESTED, "9000000001")
    with pytest.raises(NoChangeError):
        _override(reviewer, decided, verdict="interested")
    assert Review.objects.count() == 0


def test_an_explicit_opt_out_stays_stopped(
    owner: Membership, reviewer: Membership, product: Product
) -> None:
    _, opted_out = _score(owner, OPT_OUT, "9000000001")
    assert opted_out.to_stop is True
    with pytest.raises(OptOutLockedError):
        _override(reviewer, opted_out, verdict="interested")
    with pytest.raises(NoChangeError):
        _override(reviewer, opted_out, verdict="not_interested")
    assert Decision.objects.count() == 1


def test_a_newer_engine_version_supersedes_a_human_one_and_may_reenter_the_queue(
    owner: Membership, reviewer: Membership, product: Product
) -> None:
    _, reviewed = _score(owner, BARE, "9000000001")
    human = _decide(reviewer, reviewed).resulting_decision
    assert human is not None and not selectors.in_review(owner.org).exists()

    _, engine_again = _score(owner, "Agent: Hello? Customer: Yes.", "9000000001")
    assert engine_again.version == 3 and engine_again.status == "REQUIRES_REVIEW"
    assert [row.pk for row in selectors.in_review(owner.org)] == [engine_again.pk]
    # From 4.7 every engine version names the version it supersedes (ADR-0035): the
    # human version is history, superseded like any other.
    assert engine_again.supersedes_id == human.pk

    _, decided = _score(owner, INTERESTED, "9000000001")
    assert decided.version == 4 and not selectors.in_review(owner.org).exists()
    assert decided.supersedes_id == engine_again.pk and Review.objects.count() == 1


def test_a_failure_after_the_review_insert_rolls_everything_back(
    owner: Membership, reviewer: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, reviewed = _score(owner, BARE, "9000000001")
    services.assign(actor=reviewer, decision_id=reviewed.pk, assignee_membership_id=None)
    events_before = AuditEvent.objects.count()

    def explode(**fields: object) -> None:
        raise RuntimeError("audit store down")

    monkeypatch.setattr(services, "record", explode)
    with pytest.raises(RuntimeError, match="audit store down"):
        _decide(reviewer, reviewed)

    assert Review.objects.count() == 0 and LabeledExample.objects.count() == 0
    assert Decision.objects.count() == 1 and AuditEvent.objects.count() == events_before
    assert ReviewAssignment.objects.count() == 1  # still assigned
    assert [row.pk for row in selectors.in_review(owner.org)] == [reviewed.pk]


def test_only_decide_holders_review_or_assign(
    owner: Membership, org: Organization, product: Product
) -> None:
    _, reviewed = _score(owner, BARE, "9000000001")
    for role in (Role.ANALYST, Role.RESEARCHER):
        member = _member(org, f"{role}@example.com", role)
        with pytest.raises(ForbiddenError):
            _decide(member, reviewed)
        with pytest.raises(ForbiddenError):
            services.assign(actor=member, decision_id=reviewed.pk, assignee_membership_id=None)
    admin = _member(org, "admin@example.com", Role.ADMIN)
    assert _decide(admin, reviewed).reviewer_role == "admin"


def test_the_rules_refuse_an_incomplete_review(
    owner: Membership, reviewer: Membership, product: Product
) -> None:
    _, reviewed = _score(owner, BARE, "9000000001")
    with pytest.raises(InvalidInputError) as refused:
        _decide(reviewer, reviewed, label=None)
    assert [f.field for f in refused.value.fields] == ["label"]
    with pytest.raises(InvalidInputError) as refused:
        _override(reviewer, reviewed, note="short")
    assert [f.field for f in refused.value.fields] == ["note"]
    assert Review.objects.count() == 0


def test_assignments_coordinate_the_work(
    owner: Membership, reviewer: Membership, org: Organization, product: Product
) -> None:
    _, reviewed = _score(owner, BARE, "9000000001")
    analyst = _member(org, "analyst2@example.com", Role.ANALYST)

    mine = services.assign(actor=reviewer, decision_id=reviewed.pk, assignee_membership_id=None)
    assert mine.assignee == reviewer and mine.assigned_by == reviewer
    assert mine.customer_id == reviewed.customer_id and mine.campaign_id == reviewed.campaign_id
    # Assigning it to the same member again changes nothing and records nothing.
    same = services.assign(
        actor=reviewer, decision_id=reviewed.pk, assignee_membership_id=reviewer.pk
    )
    assert same.pk == mine.pk and AuditEvent.objects.filter(action="review.assigned").count() == 1
    # Reassigning replaces the assignee; the event names both.
    handed = services.assign(
        actor=reviewer, decision_id=reviewed.pk, assignee_membership_id=owner.pk
    )
    assert handed.pk == mine.pk and handed.assignee == owner
    event = AuditEvent.objects.filter(action="review.assigned").latest("created_at")
    assert event.context["assignee_membership_id"] == str(owner.pk)
    assert event.context["previous_assignee_membership_id"] == str(reviewer.pk)
    with pytest.raises(InvalidInputError):
        services.assign(actor=reviewer, decision_id=reviewed.pk, assignee_membership_id=analyst.pk)
    # The assignment is keyed by the pair, so it survives a new engine version.
    _, newer = _score(owner, "Agent: Hello? Customer: Yes.", "9000000001")
    (item,) = selectors.queue_items(org, list(selectors.in_review(org)))
    assert item.decision.pk == newer.pk and item.assignment is not None
    assert item.assignment.pk == mine.pk

    services.unassign(actor=owner, assignment_id=mine.pk)
    assert not ReviewAssignment.objects.exists()
    assert AuditEvent.objects.filter(action="review.unassigned").count() == 1
    with pytest.raises(NotFoundError):
        services.unassign(actor=owner, assignment_id=mine.pk)


def test_the_queue_filters_and_the_summary(
    owner: Membership, reviewer: Membership, org: Organization, product: Product
) -> None:
    _, first = _score(owner, BARE, "9000000001")
    _, second = _score(owner, BARE, "9000000002")
    _, decided = _score(owner, INTERESTED, "9000000003")
    services.assign(actor=reviewer, decision_id=first.pk, assignee_membership_id=None)
    later = timezone.now() + timedelta(hours=49)

    def ids(**filters: Any) -> list[Any]:
        return [row.pk for row in selectors.queue_decisions(org, me=reviewer, **filters)]

    assert ids() == [first.pk, second.pk] or set(ids()) == {first.pk, second.pk}
    assert ids(assignee="me") == [first.pk] and ids(assignee="unassigned") == [second.pk]
    assert set(ids(campaign_id=first.campaign_id)) == {first.pk, second.pk}
    assert ids(overdue=True) == [] and set(ids(overdue=False)) == {first.pk, second.pk}
    assert set(ids(overdue=True, now=later)) == {first.pk, second.pk}
    assert ids(q=first.customer.mid) == [first.pk]
    assert ids(q="nobody") == []
    assert decided.pk not in ids()

    now = selectors.summary(org, me=reviewer)
    assert (now.open, now.unassigned, now.mine, now.overdue) == (2, 1, 1, 0)
    then = selectors.summary(org, me=reviewer, now=later)
    assert then.overdue == 2
    org.review_sla_hours = None
    org.save(update_fields=["review_sla_hours"])
    assert selectors.summary(org, me=reviewer, now=later).overdue == 0
    assert ids(overdue=True, now=later) == []

    (item, _) = sorted(
        selectors.queue_items(org, list(selectors.in_review(org))), key=lambda i: i.entered_at
    )
    assert item.decision.pk == first.pk and item.assessment is not None
    assert item.assessment.guard == "bare_reply" and item.communication_id is not None
    assert item.entered_at == first.created_at and item.due_at is None and item.overdue is False
    assert item.assignment is not None and item.assignment.assignee == reviewer


def test_only_a_current_version_in_review_can_be_assigned(
    owner: Membership, reviewer: Membership, product: Product
) -> None:
    _, reviewed = _score(owner, BARE, "9000000001")
    _, decided = _score(owner, INTERESTED, "9000000002")

    with pytest.raises(NotInReviewError):
        services.assign(actor=reviewer, decision_id=decided.pk, assignee_membership_id=None)
    _decide(reviewer, reviewed)
    with pytest.raises(DecisionSupersededError):
        services.assign(actor=reviewer, decision_id=reviewed.pk, assignee_membership_id=None)
    assert not ReviewAssignment.objects.exists()
    assert not AuditEvent.objects.filter(action="review.assigned").exists()


def test_the_opt_out_lock_is_per_version(
    owner: Membership, reviewer: Membership, product: Product
) -> None:
    """An opt-out (v1) stays stopped, but a later uncertain call of the same pair (v2, in
    review with the bare-reply guard) can be decided "interested": the lock reads the
    version's own assessment (question 6 of 09; ADR-0019 says so)."""
    _, opted_out = _score(owner, OPT_OUT, "9000000001")
    _, later = _score(owner, BARE, "9000000001")
    assert opted_out.to_stop is True and later.version == 2 and later.status == "REQUIRES_REVIEW"

    review = _decide(reviewer, later, verdict="interested", label="INTERESTED")

    assert review.resulting_decision is not None and review.resulting_decision.to_stop is False


def test_a_merged_customers_item_is_keyed_by_the_survivor(
    owner: Membership, reviewer: Membership, org: Organization, product: Product
) -> None:
    survivor = resolve_customer(actor=owner, phone="+91 90000 00001").customer
    _, reviewed = _score(owner, BARE, "9000000002")
    merged = reviewed.customer
    Customer.objects.filter(pk=merged.pk).update(merged_into=survivor, merged_at=timezone.now())

    (item,) = selectors.queue_items(org, list(selectors.in_review(org)))
    assert item.decision.customer_id == survivor.pk
    assert item.decision.decided_customer_id == merged.pk
    assignment = services.assign(
        actor=reviewer, decision_id=reviewed.pk, assignee_membership_id=None
    )
    assert assignment.customer_id == survivor.pk
    (item,) = selectors.queue_items(org, list(selectors.in_review(org)))
    assert item.assignment is not None and item.assignment.pk == assignment.pk
    assert [row.pk for row in selectors.queue_decisions(org, me=reviewer, assignee="me")] == [
        reviewed.pk
    ]

    review = _decide(reviewer, reviewed)

    resulting = review.resulting_decision
    assert resulting is not None and resulting.customer_id == merged.pk and resulting.version == 2
    assert not ReviewAssignment.objects.exists() and not selectors.in_review(org).exists()
    for mid in (survivor.mid, merged.mid):
        assert [r.pk for r in selectors.reviews_of(org, customer_mid=mid)] == [review.pk], mid


def test_examples_take_their_communications_origin_and_the_consent_as_it_is_now(
    owner: Membership, reviewer: Membership, org: Organization, product: Product
) -> None:
    """The origin is the one ingest stamped on the communication (ADR-0029); consent is
    the organization's when the example is written."""
    update_organization(membership=owner, training_consent=True, data_origin="synthetic")
    _, reviewed = _score(owner, BARE, "9000000001")

    example = _decide(reviewer, reviewed).labeled_example
    assert example is not None and (example.origin, example.consent) == ("synthetic", "granted")

    update_organization(membership=owner, training_consent=False, data_origin="real")
    example.refresh_from_db()
    assert (example.origin, example.consent) == ("synthetic", "granted")  # history stays
    _, another = _score(owner, BARE, "9000000002")
    later = _decide(reviewer, another).labeled_example
    assert later is not None and (later.origin, later.consent) == ("real", "not_granted")
    # A real call reviewed after the flag flips to synthetic stays real.
    _, real_call = _score(owner, BARE, "9000000003")
    update_organization(membership=owner, data_origin="synthetic")
    flipped = _decide(reviewer, real_call).labeled_example
    assert flipped is not None and flipped.origin == "real"


def test_an_override_reason_is_stored_trimmed(
    owner: Membership, reviewer: Membership, product: Product
) -> None:
    _, decided = _score(owner, INTERESTED, "9000000001")
    review = _override(reviewer, decided, note=f"   {REASON}   ")
    assert review.note == REASON


# ---- reviews of a fused decision (ADR-0035) ------------------------------------------------


@pytest.fixture
def scripted(monkeypatch: pytest.MonkeyPatch) -> None:
    windows.script_scores(monkeypatch)
    windows.ticking_clock(monkeypatch)  # received "now": 22 November 2026


@pytest.mark.usefixtures("scripted")
def test_a_verdict_on_the_newest_window_labels_its_case(
    owner: Membership, reviewer: Membership, product: Product
) -> None:
    campaign = windows.windowed_campaign(owner, product)
    windows.decide(owner, campaign, score=0.95, at=windows.day(11, 5))
    email = windows.decide(owner, campaign, channel="email", score=0.35, at=windows.day(11, 6))
    fused = windows.versions(campaign)[-1]
    assert fused.status == "REQUIRES_REVIEW" and fused.inputs.count() == 2
    [item] = selectors.queue_items(owner.org, list(selectors.in_review(owner.org)))
    assert item.decision.pk == fused.pk and item.communication_id == email.pk

    review = _decide(reviewer, fused, verdict="interested", label="INTERESTED")

    resulting = review.resulting_decision
    assert resulting is not None and resulting.window_id == fused.window_id
    assert (resulting.window_start, resulting.window_end) == (fused.window_start, fused.window_end)
    assert sorted(i.channel for i in resulting.inputs.all()) == ["call", "email"]
    example = review.labeled_example
    assert example is not None and example.scope == "case"
    assert example.case_key == f"{fused.customer_id}/{campaign.pk}/2026-11"
    assert example.communication_id == email.pk  # the case's newest input
    # The case's label is not a label of the newest text: no text-level reader takes it.
    assert not dataset_selectors.review_examples(owner.org, start=None, end=None).exists()
    event = AuditEvent.objects.get(action="review.recorded")
    assert event.context["communication_id"] == str(email.pk)


@pytest.mark.usefixtures("scripted")
def test_an_older_windows_version_is_superseded(
    owner: Membership, reviewer: Membership, product: Product
) -> None:
    campaign = windows.windowed_campaign(owner, product)
    windows.decide(owner, campaign, score=0.5, at=windows.day(10, 5))  # October, in review
    october = windows.versions(campaign)[-1]
    windows.decide(owner, campaign, score=0.5, at=windows.day(11, 5))  # November, in review
    november = windows.versions(campaign)[-1]
    assert [row.pk for row in selectors.in_review(owner.org)] == [november.pk]

    with pytest.raises(DecisionSupersededError):
        _decide(reviewer, october)
    with pytest.raises(DecisionSupersededError):
        services.assign(actor=reviewer, decision_id=october.pk, assignee_membership_id=None)
    assert _decide(reviewer, november).resulting_decision is not None


@pytest.mark.usefixtures("scripted")
def test_an_opt_out_in_any_input_locks_the_verdict(
    owner: Membership, reviewer: Membership, product: Product
) -> None:
    """The newest input is an interested email; the call before it opted out."""
    campaign = windows.windowed_campaign(owner, product)
    windows.decide(owner, campaign, text=OPT_OUT, at=windows.day(11, 5))
    windows.decide(owner, campaign, channel="email", score=0.95, at=windows.day(11, 6))
    stopped = windows.versions(campaign)[-1]
    assert stopped.to_stop is True and stopped.inputs.count() == 2

    with pytest.raises(OptOutLockedError):
        _override(reviewer, stopped, verdict="interested")
    assert Decision.objects.filter(campaign=campaign).count() == 2


@pytest.mark.usefixtures("scripted")
def test_a_verdict_stands_while_nothing_new_reaches_its_window(
    owner: Membership, reviewer: Membership, product: Product
) -> None:
    campaign = windows.windowed_campaign(owner, product)
    windows.decide(owner, campaign, score=0.5, at=windows.day(11, 10))
    human = _decide(reviewer, windows.versions(campaign)[-1]).resulting_decision
    assert human is not None

    # An older call: its channel's newest is still the reviewed one, so nothing changes.
    windows.decide(owner, campaign, score=0.9, at=windows.day(11, 2))

    assert windows.versions(campaign)[-1].pk == human.pk
    current = current_decision_for(owner.org, human.customer, human.campaign)
    assert current is not None and current.pk == human.pk


@pytest.mark.usefixtures("scripted")
def test_a_policy_change_alone_never_supersedes_a_verdict(
    owner: Membership, reviewer: Membership, product: Product
) -> None:
    """New evidence does: a new policy version, then a call older than the window's
    newest (no input changes), leaves the verdict current; a newer call replaces it."""
    campaign = windows.windowed_campaign(owner, product)
    windows.decide(owner, campaign, score=0.9, at=windows.day(11, 10))
    human = _override(reviewer, windows.versions(campaign)[-1]).resulting_decision
    assert human is not None and human.to_stop is True
    add_policy_version(campaign=campaign, created_by=owner.user, review_on_conflict=False)

    windows.decide(owner, campaign, score=0.1, at=windows.day(11, 2))

    current = current_decision_for(owner.org, human.customer, human.campaign)
    assert current is not None and current.pk == human.pk and current.source == "override"
    windows.decide(owner, campaign, score=0.9, at=windows.day(11, 12))
    newest = current_decision_for(owner.org, human.customer, human.campaign)
    assert newest is not None and newest.source == "engine" and newest.supersedes_id == human.pk


@pytest.mark.usefixtures("scripted")
def test_a_rolling_verdicts_case_names_its_window_end(
    owner: Membership, reviewer: Membership, product: Product
) -> None:
    """Two verdicts months apart in one rolling series are two cases."""
    campaign = windows.windowed_campaign(owner, product, "rolling_30d")
    windows.decide(owner, campaign, score=0.5, at=windows.day(8, 5))
    first = _decide(reviewer, windows.versions(campaign)[-1]).labeled_example
    windows.decide(owner, campaign, score=0.5, at=windows.day(11, 5))
    second = _decide(reviewer, windows.versions(campaign)[-1]).labeled_example

    assert first is not None and second is not None
    assert first.case_key.endswith("/20260805T090000Z")
    assert second.case_key.endswith("/20261105T090000Z")
    assert len(first.case_key) <= 100 and first.case_key != second.case_key


@pytest.mark.usefixtures("scripted")
def test_the_case_key_goes_with_the_scope_in_the_database(
    owner: Membership, reviewer: Membership, product: Product
) -> None:
    _, decision = _score(owner, BARE, "9000000001")
    example = _decide(reviewer, decision).labeled_example
    assert example is not None and (example.scope, example.case_key) == ("communication", "")
    fields = {
        f.name: getattr(example, f.name)
        for f in LabeledExample._meta.concrete_fields
        if f.name not in ("id", "created_at", "updated_at")
    }
    for scope, key in (("case", ""), ("communication", "a/b/c")):
        with (
            pytest.raises(IntegrityError, match="ck_labeledexample_case_key"),
            transaction.atomic(),
        ):
            LabeledExample.objects.create(**{**fields, "scope": scope, "case_key": key})

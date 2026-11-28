"""The lock order of a windowed campaign's writers, on two connections (ADR-0035).

The scoring transaction locks the communication, then (when the model judged it) the
scoring version's fair queue and row, then the effective customer, as a
per-communication campaign's does. Under the customer's lock it reads the window's other
assessments and decisions, which are append-only, and locks none of them: so two jobs
of one pair take turns on the customer and the second fuses the first's assessment, a
verdict and a job on the same window take turns the same way, and a job deciding a
window never waits for, nor holds, another communication of it."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest
from django.db import OperationalError, transaction

from intentguard.catalog.models import Campaign, Product
from intentguard.communications.models import Communication
from intentguard.core.db import sqlstate
from intentguard.customers import services as customer_services
from intentguard.customers.models import Customer
from intentguard.customers.services import IdentityConflictError, merge_customers, resolve_customer
from intentguard.decisions import services as decision_services
from intentguard.decisions.models import CurrentDecision, Decision
from intentguard.decisions.selectors import decision_for_communication, producing_communication
from intentguard.decisions.services import DecisionSupersededError, process_communication
from intentguard.orgs.models import Membership
from intentguard.reviews.models import Review
from intentguard.reviews.services import record_conflict_review, record_review
from support.windows import (
    OPT_OUT,
    day,
    decide,
    receive,
    script_scores,
    versions,
    windowed_campaign,
)

if TYPE_CHECKING:
    from conftest import Race

pytestmark = pytest.mark.django_db(transaction=True)

LOCK_NOT_AVAILABLE = "55P03"


@pytest.fixture(autouse=True)
def _scripted(monkeypatch: pytest.MonkeyPatch) -> None:
    script_scores(monkeypatch)


def _hold_with_the_lock_held(monkeypatch: pytest.MonkeyPatch, race: Race) -> None:
    """Hold each writer right after its customer lock, before it numbers the version."""
    next_version = decision_services._next_version

    def hold(customer_id: uuid.UUID, campaign_id: uuid.UUID, window_id: str = "default") -> int:
        race.hold()
        return next_version(customer_id, campaign_id, window_id)

    monkeypatch.setattr(decision_services, "_next_version", hold)


def _probe(model: type[Customer] | type[Communication], pk: uuid.UUID) -> str:
    """Whether another connection can lock the row FOR UPDATE now."""
    try:
        with transaction.atomic():
            model.objects.select_for_update(nowait=True).get(pk=pk)
    except OperationalError as exc:
        assert sqlstate(exc) == LOCK_NOT_AVAILABLE
        return "locked"
    return "free"


def test_two_jobs_of_a_pair_take_turns_and_the_second_fuses_the_first(
    owner: Membership, product: Product, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    campaign = windowed_campaign(owner, product)
    call = receive(owner, campaign, score=0.8, at=day(11, 5))
    email = receive(owner, campaign, channel="email", score=0.6, at=day(11, 6))
    _hold_with_the_lock_held(monkeypatch, race)

    outcomes = race.run(
        lambda: process_communication(call.pk),
        lambda: process_communication(email.pk),
        in_turn=True,
    )

    assert race.lock_waits == 1  # the second waited for the first's customer lock
    assert all(getattr(o, "status", None) == "scored" for o in outcomes), outcomes
    v1, v2 = versions(campaign)
    assert (v1.version, v2.version, v2.supersedes_id) == (1, 2, v1.pk)
    assert {i.assessment.communication_id for i in v2.inputs.all()} == {call.pk, email.pk}


@pytest.mark.parametrize("first", ["verdict", "job"])
def test_a_job_and_a_verdict_on_its_window_take_turns(
    owner: Membership,
    product: Product,
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
    first: str,
) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.5, at=day(11, 5))  # in the band: review
    (reviewed,) = versions(campaign)
    email = receive(owner, campaign, channel="email", score=0.1, at=day(11, 6))
    _hold_with_the_lock_held(monkeypatch, race)

    def verdict() -> Review:
        member = Membership.objects.select_related("org", "user").get(pk=owner.pk)
        return record_review(
            actor=member,
            kind="decide",
            decision_id=reviewed.pk,
            verdict="interested",
            label="INTERESTED",
            note="",
        )

    calls = [verdict, lambda: process_communication(email.pk)]
    if first == "job":
        calls.reverse()
    outcomes = race.run(*calls, in_turn=True)

    assert race.lock_waits == 1
    newest = versions(campaign)[-1]
    if first == "verdict":
        assert all(not isinstance(o, BaseException) for o in outcomes), outcomes
        human = Review.objects.get().resulting_decision
        assert human is not None and newest.supersedes_id == human.pk
        assert (newest.source, newest.version) == ("engine", 3)
    else:
        assert any(isinstance(o, DecisionSupersededError) for o in outcomes), outcomes
        assert (newest.source, newest.version, newest.supersedes_id) == ("engine", 2, reviewed.pk)
    assert newest.inputs.count() == 2


def test_a_job_deciding_a_window_holds_no_other_communication_of_it(
    owner: Membership, product: Product, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    campaign = windowed_campaign(owner, product)
    earlier = decide(owner, campaign, score=0.8, at=day(11, 5))
    later = receive(owner, campaign, channel="email", score=0.6, at=day(11, 6))
    customer = Communication.objects.get(pk=later.pk).customer_id
    _hold_with_the_lock_held(monkeypatch, race)

    scored, customer_row, earlier_row, later_row = race.run(
        lambda: process_communication(later.pk),
        lambda: _probe(Customer, customer),
        lambda: _probe(Communication, earlier.pk),
        lambda: _probe(Communication, later.pk),
        in_turn=True,
    )

    assert getattr(scored, "status", None) == "scored", scored
    # It holds its own communication and the customer; the window's other communication
    # stays free for its own writers (a purge, a retry) while the version is decided.
    assert (customer_row, earlier_row, later_row) == ("locked", "free", "locked")
    assert Campaign.objects.get(pk=campaign.pk).window_policy == "monthly"
    assert versions(campaign)[-1].inputs.count() == 2


def _conflict_for(owner: Membership, survivor: Customer, merged: Customer) -> uuid.UUID:
    """A conflict resolved as the same customer, the merge's precondition."""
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
    return conflict.pk


@pytest.mark.parametrize("first", ["merge", "job"])
@pytest.mark.parametrize("whose", ["survivor", "merged"])
def test_a_merge_and_a_scoring_job_of_either_customer_take_turns(  # noqa: PLR0917
    owner: Membership,
    product: Product,
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
    first: str,
    whose: str,
) -> None:
    """The merge holds both customers (in primary-key order) while it fuses again and
    takes no other lock; the job holds its communication, its version's turn, then the
    effective customer. Neither waits for what the other holds after, so whichever goes
    first, the other waits once and both finish, and the pair's current row holds both
    customers' evidence: B's opt-out stops it."""
    campaign = windowed_campaign(owner, product)
    survivor = resolve_customer(
        actor=owner, phone="+91 90000 00001", email="a@example.com", full_name="A"
    ).customer
    merged = resolve_customer(
        actor=owner, phone="+91 90000 00002", email="b@example.com", full_name="B"
    ).customer
    decide(owner, campaign, text=OPT_OUT, at=day(11, 3), phone="+91 90000 00002")
    conflict_id = _conflict_for(owner, survivor, merged)
    phone = "+91 90000 00001" if whose == "survivor" else "+91 90000 00002"
    pending = receive(owner, campaign, score=0.9, at=day(11, 10), phone=phone)
    _hold_with_the_lock_held(monkeypatch, race)
    receivers = list(customer_services._merge_receiver)

    def hold_then_fuse(
        org_id: uuid.UUID, customer: Customer, merged_ids: list[uuid.UUID]
    ) -> list[uuid.UUID]:
        race.hold()
        return [pk for receiver in receivers for pk in receiver(org_id, customer, merged_ids)]

    monkeypatch.setattr(customer_services, "_merge_receiver", [hold_then_fuse])

    def do_merge() -> object:
        member = Membership.objects.select_related("org", "user").get(pk=owner.pk)
        return merge_customers(
            actor=member,
            survivor_mid=survivor.mid,
            merged_mid=merged.mid,
            conflict_id=conflict_id,
        )

    calls = [do_merge, lambda: process_communication(pending.pk)]
    if first == "job":
        calls.reverse()
    outcomes = race.run(*calls, in_turn=True)

    assert all(not isinstance(o, BaseException) for o in outcomes), outcomes
    assert race.lock_waits == 1
    (row,) = CurrentDecision.objects.for_org(owner.org).filter(campaign=campaign)
    assert (row.customer_id, row.to_stop) == (survivor.pk, True)
    fused = Decision.objects.prefetch_related("inputs__assessment").get(pk=row.pk)
    assert {i.assessment.communication_id for i in fused.inputs.all()} >= {pending.pk}


def test_a_version_names_the_communication_whose_job_wrote_it(
    owner: Membership, product: Product, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The email's job records its assessment first and waits before its customer lock;
    the call's job, scored after it, commits first. The email's version then reads both,
    the call's assessment the newer: it names the email all the same, the job's own
    communication, never one read off the inputs' timestamps."""
    campaign = windowed_campaign(owner, product)
    email = receive(owner, campaign, channel="email", score=0.6, at=day(11, 6))
    call = receive(owner, campaign, score=0.8, at=day(11, 5))
    real_lock = decision_services.lock_effective_customer
    calls = []

    def first_waits(org_id: uuid.UUID, customer_id: uuid.UUID) -> Customer:
        calls.append(customer_id)
        if len(calls) == 1:
            race.hold()
        return real_lock(org_id, customer_id)

    monkeypatch.setattr(decision_services, "lock_effective_customer", first_waits)

    outcomes = race.run(
        lambda: process_communication(email.pk),
        lambda: process_communication(call.pk),
        in_turn=True,
    )

    assert all(getattr(o, "status", None) == "scored" for o in outcomes), outcomes
    v1, v2 = versions(campaign)
    by_assessment = {i.assessment.communication_id: i.assessment for i in v2.inputs.all()}
    assert by_assessment[call.pk].created_at > by_assessment[email.pk].created_at
    assert (v1.scored_communication_id, v2.scored_communication_id) == (call.pk, email.pk)
    produced = (
        Decision.objects.filter(pk__in=[v1.pk, v2.pk])
        .annotate(communication_id=producing_communication())
        .values_list("pk", "communication_id")
    )
    assert dict(produced) == {v1.pk: call.pk, v2.pk: email.pk}
    assert decision_for_communication(Communication.objects.get(pk=email.pk)).pk == v2.pk  # type: ignore[union-attr]

"""A merge fuses the merge group's windowed decisions again, in its own transaction
(ADR-0035): there is no moment when the pair's current row reads without the merged
customer's evidence. Only windows whose inputs change get a version, written on the
survivor; per-communication campaigns keep ADR-0017's rule."""

from __future__ import annotations

import pytest

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Campaign, Product
from intentguard.customers.models import Customer
from intentguard.customers.services import (
    IdentityConflictError,
    merge_customers,
    resolve_customer,
)
from intentguard.dashboard.models import CustomerCampaignStatus
from intentguard.decisions import services as decision_services
from intentguard.decisions.models import CurrentDecision, Decision
from intentguard.orgs.models import Membership
from intentguard.reviews.services import record_conflict_review, record_review
from support.windows import (
    OPT_OUT,
    day,
    decide,
    script_scores,
    ticking_clock,
    versions,
    windowed_campaign,
)

pytestmark = pytest.mark.django_db

A, B = "+91 90000 00001", "+91 90000 00002"


@pytest.fixture(autouse=True)
def _scripted(monkeypatch: pytest.MonkeyPatch) -> None:
    script_scores(monkeypatch)
    ticking_clock(monkeypatch)


def _customer(owner: Membership, phone: str, email: str) -> Customer:
    return resolve_customer(actor=owner, phone=phone, email=email, full_name="C").customer


def merge(owner: Membership, survivor: Customer, merged: Customer) -> None:
    """A conflict resolved as the same customer, then the merge: the services' path."""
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
    merge_customers(
        actor=owner, survivor_mid=survivor.mid, merged_mid=merged.mid, conflict_id=conflict.pk
    )


def _current(owner: Membership, campaign: Campaign) -> CurrentDecision:
    (row,) = CurrentDecision.objects.for_org(owner.org).filter(campaign=campaign)
    return row


@pytest.mark.parametrize("policy", ["monthly", "rolling_30d"])
def test_a_merge_brings_the_merged_customers_opt_out_into_the_pair_at_once(
    owner: Membership, product: Product, policy: str
) -> None:
    campaign = windowed_campaign(owner, product, policy)
    a = _customer(owner, A, "a@example.com")
    b = _customer(owner, B, "b@example.com")
    decide(owner, campaign, text=OPT_OUT, at=day(11, 3), phone=B)  # B opts out
    decide(owner, campaign, score=0.9, at=day(11, 10), phone=A)  # A is interested
    assert len(CurrentDecision.objects.for_org(owner.org).filter(campaign=campaign)) == 2

    merge(owner, a, b)

    row = _current(owner, campaign)
    assert (row.customer_id, row.decided_customer_id, row.to_stop) == (a.pk, a.pk, True)
    assert row.reason == "explicit opt-out request in the window (deterministic rule)"
    assert row.scored_communication_id is None  # no communication's job wrote it
    status = CustomerCampaignStatus.objects.for_org(owner.org).get(campaign=campaign)
    assert (status.status, status.resolution) == ("not_interested", "Not interested")
    fused = Decision.objects.prefetch_related("inputs__assessment").get(pk=row.pk)
    customers = {i.assessment.communication.customer_id for i in fused.inputs.all()}
    assert customers == {a.pk, b.pk}


def test_a_merge_writes_only_where_a_windows_inputs_change(
    owner: Membership, product: Product
) -> None:
    """October holds A alone: its inputs stay, and nothing is written there. November
    gains B's email. The default campaign keeps its versions as they were (ADR-0017)."""
    campaign = windowed_campaign(owner, product)
    default = Campaign.objects.get(product=product, is_default=True)
    a = _customer(owner, A, "a@example.com")
    b = _customer(owner, B, "b@example.com")
    decide(owner, campaign, score=0.9, at=day(10, 5), phone=A)
    decide(owner, campaign, score=0.8, at=day(11, 5), phone=A)
    decide(owner, campaign, channel="email", score=0.7, at=day(11, 6), phone=B)
    decide(owner, default, score=0.9, at=day(11, 7), phone=B)
    before = {d.pk for d in versions(campaign)}
    default_before = {d.pk for d in versions(default)}

    merge(owner, a, b)

    added = [d for d in versions(campaign) if d.pk not in before]
    assert [(d.window_id, d.customer_id, d.version) for d in added] == [("2026-11", a.pk, 2)]
    assert sorted(i.channel for i in added[0].inputs.all()) == ["call", "email"]
    assert {d.pk for d in versions(default)} == default_before


def test_a_merge_of_customers_with_nothing_windowed_writes_nothing(
    owner: Membership, product: Product
) -> None:
    campaign = windowed_campaign(owner, product)
    a = _customer(owner, A, "a@example.com")
    b = _customer(owner, B, "b@example.com")
    decide(owner, campaign, score=0.9, at=day(11, 5), phone=A)
    before = list(Decision.objects.values_list("pk", flat=True))

    merge(owner, a, b)

    assert list(Decision.objects.values_list("pk", flat=True)) == before


def test_a_merge_fuses_again_only_the_windows_the_merged_customer_reaches(
    owner: Membership, product: Product
) -> None:
    """The survivor's other months hold none of the merged customer's evidence: they are
    not read. The merge's audit event lists the versions it wrote, by id."""
    campaign = windowed_campaign(owner, product)
    a = _customer(owner, A, "a@example.com")
    b = _customer(owner, B, "b@example.com")
    for month in (8, 9, 10):
        decide(owner, campaign, score=0.9, at=day(month, 5), phone=A)
    decide(owner, campaign, score=0.8, at=day(11, 5), phone=A)
    decide(owner, campaign, channel="email", score=0.7, at=day(11, 6), phone=B)
    read: list[str] = []
    real = decision_services.decide_window

    def counting(*args: object, **kwargs: object) -> object:
        read.append(args[3].id)  # type: ignore[attr-defined]
        return real(*args, **kwargs)  # type: ignore[arg-type]

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(decision_services, "decide_window", counting)
        merge(owner, a, b)

    assert read == ["2026-11"]
    event = AuditEvent.objects.filter(action="customer.merged").latest("created_at")
    (written,) = event.context["fused_decision_ids"]
    newest = Decision.objects.get(pk=written)
    assert (newest.window_id, newest.customer_id, newest.scored_communication_id) == (
        "2026-11",
        a.pk,
        None,
    )


def test_a_merge_whose_evidence_disagrees_with_a_verdict_sends_it_back_to_a_person(
    owner: Membership, product: Product
) -> None:
    """A's reviewer stopped the pair; B, the same person, was interested by email in the
    same month. The merge does not decide over the verdict: back to review."""
    campaign = windowed_campaign(owner, product)
    a = _customer(owner, A, "a@example.com")
    b = _customer(owner, B, "b@example.com")
    decide(owner, campaign, channel="email", score=0.9, at=day(11, 3), phone=B)
    decide(owner, campaign, score=0.5, at=day(11, 10), phone=A)  # in the band: review
    in_review = _current_of(owner, campaign, a)
    record_review(
        actor=owner,
        kind="decide",
        decision_id=in_review.pk,
        verdict="not_interested",
        label="DISENGAGED",
        note="",
    )
    human = _current_of(owner, campaign, a)
    assert (human.source, human.to_stop) == ("review", True)

    merge(owner, a, b)

    row = _current(owner, campaign)
    assert (row.source, row.status, row.to_stop, row.supersedes_id) == (
        "engine",
        "REQUIRES_REVIEW",
        None,
        human.pk,
    )
    contested = Decision.objects.prefetch_related("inputs__assessment").get(pk=row.pk)
    reasons = {
        i.assessment.communication.customer_id: i.review_reason for i in contested.inputs.all()
    }
    assert reasons == {a.pk: "", b.pk: "verdict_contested"}


def _current_of(owner: Membership, campaign: Campaign, customer: Customer) -> CurrentDecision:
    return CurrentDecision.objects.for_org(owner.org).get(campaign=campaign, customer=customer)

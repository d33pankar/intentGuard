"""`customer_campaign_status` (ADR-0021), scenario by scenario: `Not contacted` holds
only for a pair with tries and no contact and no communication (EC3), a connected
attempt alone moves a pair to `contacted` (EC2 at status level), any communication
means a decision is pending, and a current decision outranks the history. From slice
4.8 a window that waits for more channels above the current decision awaits one too."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import create_campaign
from intentguard.communications.models import Communication
from intentguard.communications.services import (
    IngestRequest,
    ingest,
    mark_failed,
    purge_expired,
)
from intentguard.customers.models import Customer
from intentguard.customers.services import resolve_customer
from intentguard.dashboard import selectors
from intentguard.dashboard.models import CustomerCampaignStatus
from intentguard.decisions.models import CurrentDecision, Decision
from intentguard.decisions.services import process_communication
from intentguard.orgs.models import Membership
from intentguard.reviews.services import record_review
from support import windows
from support.contacts import BASE_TIME, at, row, submit

pytestmark = pytest.mark.django_db

INTERESTED = "Customer: Yes, send me the details."
BARE = "Agent: Can you hear me? Customer: Yes."
OPT_OUT = "Customer: No thanks, I'm not interested. Stop calling me."
PHONE = "+91 98765 40001"


def _ingest(owner: Membership, text: str, phone: str = PHONE, **fields: object) -> Communication:
    request = IngestRequest(text=text, product_code="gold-card", phone=phone, **fields)  # type: ignore[arg-type]
    return ingest(actor=owner, request=request).communication


def _score(owner: Membership, text: str, phone: str = PHONE) -> Decision:
    outcome = process_communication(_ingest(owner, text, phone).pk)
    assert outcome.decision is not None
    return outcome.decision


def _rows(owner: Membership) -> list[CustomerCampaignStatus]:
    return list(CustomerCampaignStatus.objects.for_org(owner.org).order_by("customer__mid"))


def _state(owner: Membership, phone: str = PHONE) -> tuple[str, str | None]:
    [status] = [r for r in _rows(owner) if r.customer.identifiers.filter(value_raw=phone).exists()]
    return status.status, status.resolution


def test_only_failed_attempts_are_not_contacted(owner: Membership, product: Product) -> None:
    submit(
        owner, [row("f-1", phone=PHONE), row("f-2", phone=PHONE, outcome="busy", occurred_at=at(1))]
    )

    [status] = _rows(owner)
    assert (status.status, status.resolution) == ("not_contacted", "Not contacted")
    assert (status.attempts_total, status.attempts_successful, status.attempts_failed) == (2, 0, 2)
    assert status.first_contacted_at is None and status.last_contacted_at is None
    assert status.last_outcome == "busy" and status.communications_total == 0
    assert status.decision_id is None and status.product_id == product.pk
    assert status.created_at == BASE_TIME and status.updated_at == status.last_attempt_at


def test_one_connected_attempt_is_contact(owner: Membership, product: Product) -> None:
    submit(
        owner,
        [row("c-1", phone=PHONE), row("c-2", phone=PHONE, outcome="connected", occurred_at=at(1))],
    )

    assert _state(owner) == ("contacted", None)


def test_a_pending_communication_awaits_a_decision(owner: Membership, product: Product) -> None:
    submit(owner, [row("p-1", phone=PHONE)])
    _ingest(owner, INTERESTED)

    assert _state(owner) == ("awaiting_decision", None)
    [status] = _rows(owner)
    assert (status.communications_total, status.last_communication_status) == (1, "pending")


def test_failed_scoring_is_never_not_contacted(owner: Membership, product: Product) -> None:
    submit(owner, [row("x-1", phone=PHONE)])
    communication = _ingest(owner, INTERESTED)
    mark_failed(communication.pk, "TimeoutError: no answer")  # as the worker's final retry does

    assert _state(owner) == ("awaiting_decision", None)
    assert _rows(owner)[0].last_communication_status == "failed"


def test_text_purged_before_scoring_still_awaits(owner: Membership, product: Product) -> None:
    communication = _ingest(owner, INTERESTED)
    owner.org.retention_days = 30
    owner.org.save(update_fields=["retention_days"])
    purge_expired(now=timezone.now() + timedelta(days=31))
    process_communication(communication.pk)
    communication.refresh_from_db()

    assert communication.status == "skipped"
    assert _state(owner) == ("awaiting_decision", None)


def test_a_communication_with_no_attempts_is_a_row(owner: Membership, product: Product) -> None:
    _ingest(owner, INTERESTED)

    [status] = _rows(owner)
    assert (status.attempts_total, status.communications_total, status.status) == (
        0,
        1,
        "awaiting_decision",
    )


def test_a_decision_in_review_needs_review(owner: Membership, product: Product) -> None:
    decision = _score(owner, BARE)

    assert decision.status == "REQUIRES_REVIEW"
    assert _state(owner) == ("needs_review", None)
    [status] = _rows(owner)
    assert (status.decision_id, status.decision_version, status.decision_source) == (
        decision.pk,
        1,
        "engine",
    )


def test_an_opt_out_is_not_interested(owner: Membership, product: Product) -> None:
    submit(owner, [row("o-1", phone=PHONE, outcome="connected")])
    decision = _score(owner, OPT_OUT)

    assert (decision.status, decision.engine_resolution, decision.to_stop) == (
        "DECIDED",
        "Not interested",
        True,
    )
    assert _state(owner) == ("not_interested", "Not interested")
    [status] = _rows(owner)
    assert status.to_stop is True and status.decision_source == "engine"
    assert selectors.status_summary(owner.org).not_interested == 1


def test_a_human_not_interested_verdict_and_an_override_give_their_resolution(
    owner: Membership, product: Product
) -> None:
    reviewed = _score(owner, BARE)
    record_review(
        actor=owner,
        kind="decide",
        decision_id=reviewed.pk,
        verdict="not_interested",
        label="DISENGAGED",
        note="",
    )
    assert _state(owner) == ("not_interested", "Not interested")

    decided = _score(owner, INTERESTED, "+91 98765 40002")
    override = record_review(
        actor=owner,
        kind="override",
        decision_id=decided.pk,
        verdict="not_interested",
        label="",
        note="The customer wrote in afterwards and asked us to stop.",
    )

    assert _state(owner, "+91 98765 40002") == ("not_interested", "Not interested")
    overridden = [r for r in _rows(owner) if r.decision_id == override.resulting_decision_id]
    assert [(r.decision_source, r.decision_version) for r in overridden] == [("override", 2)]
    summary = selectors.status_summary(owner.org)
    assert (summary.not_interested, summary.total) == (2, 2)


def test_a_human_verdict_gives_its_resolution(owner: Membership, product: Product) -> None:
    reviewed = _score(owner, BARE)
    review = record_review(
        actor=owner,
        kind="decide",
        decision_id=reviewed.pk,
        verdict="interested",
        label="INTERESTED",
        note="",
    )

    assert _state(owner) == ("interested", "Interested")
    [status] = _rows(owner)
    assert status.decision_id == review.resulting_decision_id
    assert (status.decision_version, status.decision_source) == (2, "review")


def test_a_later_failed_communication_leaves_the_decision_in_charge(
    owner: Membership, product: Product
) -> None:
    _score(owner, INTERESTED)
    later = _ingest(owner, "Customer: Call me back next week.")
    mark_failed(later.pk, "TimeoutError: no answer")

    assert _state(owner) == ("interested", "Interested")
    [status] = _rows(owner)
    assert status.communications_total == 2 and status.last_communication_status == "failed"


def test_no_history_means_no_row(owner: Membership, product: Product) -> None:
    resolve_customer(actor=owner, phone=PHONE)

    assert _rows(owner) == []
    assert selectors.status_summary(owner.org).total == 0


def test_merged_customers_share_one_row_on_the_survivor(
    owner: Membership, product: Product
) -> None:
    survivor = resolve_customer(actor=owner, phone="+91 90000 00001").customer
    merged = resolve_customer(actor=owner, phone="+91 90000 00002").customer
    submit(
        owner,
        [
            row("m-1", mid=merged.mid, outcome="connected"),
            row("m-2", mid=survivor.mid, occurred_at=at(1)),
        ],
    )
    Customer.objects.filter(pk=merged.pk).update(merged_into=survivor, merged_at=timezone.now())

    [status] = _rows(owner)
    assert status.customer_id == survivor.pk
    assert (status.attempts_total, status.attempts_successful, status.status) == (2, 1, "contacted")
    assert status.last_outcome == "no_answer"
    by_merged_mid = selectors.customer_status_of(owner.org, customer_mid=merged.mid)
    assert [r.pk for r in by_merged_mid] == [status.pk]


def test_a_merged_pair_takes_the_newest_decision_across_the_group(
    owner: Membership, product: Product
) -> None:
    """Decisions and communications follow the merge as attempts do: the row is the
    survivor's, its decision is the newest of the group's series, as in
    `decisions_current`, and its communications count both customers' calls."""
    survivor = resolve_customer(actor=owner, phone="+91 90000 00001").customer
    merged = resolve_customer(actor=owner, phone="+91 90000 00002").customer
    earlier = _score(owner, INTERESTED, "+91 90000 00001")
    later = _score(owner, OPT_OUT, "+91 90000 00002")
    Customer.objects.filter(pk=merged.pk).update(merged_into=survivor, merged_at=timezone.now())

    [status] = _rows(owner)
    current = CurrentDecision.objects.for_org(owner.org).get(
        customer_id=survivor.pk, campaign_id=status.campaign_id, window_id="default"
    )
    assert earlier.created_at < later.created_at
    assert status.customer_id == survivor.pk
    assert (status.decision_id, current.pk, current.decided_customer_id) == (
        later.pk,
        later.pk,
        merged.pk,
    )
    assert (status.status, status.resolution) == ("not_interested", "Not interested")
    assert status.communications_total == 2 and status.updated_at == later.created_at


def test_another_campaign_of_the_product_is_its_own_row(
    owner: Membership, product: Product
) -> None:
    other = create_campaign(actor=owner, product=product, name="Winback")
    submit(
        owner,
        [
            row("w-1", phone=PHONE, outcome="connected"),
            row("w-2", phone=PHONE, campaign_id=str(other.pk), occurred_at=at(1)),
        ],
    )

    rows = {r.campaign_id: r for r in _rows(owner)}
    default = Campaign.objects.get(product=product, is_default=True)
    assert rows[default.pk].status == "contacted" and rows[other.pk].status == "not_contacted"
    assert {r.product_id for r in rows.values()} == {product.pk}
    summary = selectors.status_summary(owner.org)
    assert (summary.total, summary.contacted, summary.not_contacted) == (2, 1, 1)
    assert selectors.status_summary(owner.org, other.pk).not_contacted == 1
    assert [r.pk for r in selectors.customer_status_of(owner.org, status="not_contacted")] == [
        rows[other.pk].pk
    ]
    assert selectors.customer_status_of(owner.org, product_id=product.pk).count() == 2


def test_the_dashboard_summary_counts_the_pairs(owner: Membership, product: Product) -> None:
    submit(
        owner,
        [
            row("d-1", phone="+91 98765 40011"),
            row("d-2", phone="+91 98765 40012", outcome="connected"),
        ],
    )
    _ingest(owner, INTERESTED, phone="+91 98765 40013")

    summary = selectors.summary(owner.org)
    assert (summary.not_contacted, summary.contacted, summary.awaiting_decision) == (1, 1, 1)


# ---- windows that wait (slice 4.8) -------------------------------------------------------


@pytest.fixture
def _scripted(monkeypatch: pytest.MonkeyPatch) -> None:
    windows.script_scores(monkeypatch)
    windows.ticking_clock(monkeypatch)


def _pair(owner: Membership, campaign: Campaign) -> CustomerCampaignStatus:
    (status,) = selectors.customer_status_of(owner.org, campaign_id=campaign.pk, waiting=True)
    return status


@pytest.mark.usefixtures("_scripted")
def test_a_waiting_pair_awaits_a_decision(owner: Membership, product: Product) -> None:
    campaign = windows.windowed_campaign(owner, product, min_channels=2)
    submit(owner, [row("w-1", phone=windows.PHONE, campaign_id=str(campaign.pk))])
    windows.decide(owner, campaign, score=0.9, at=windows.day(11, 5))

    status = _pair(owner, campaign)
    assert (status.status, status.resolution, status.decision_id) == (
        "awaiting_decision",
        None,
        None,
    )
    (waiting,) = status.waiting
    assert waiting.window_id == "2026-11"


@pytest.mark.usefixtures("_scripted")
def test_a_window_waiting_above_the_decision_awaits_one_with_the_older_decision_current(
    owner: Membership, product: Product
) -> None:
    """October was decided; November waits for its second channel. The pair's current
    decision is still October's, which the decision columns show; the status awaits
    November's."""
    campaign = windows.windowed_campaign(owner, product, min_channels=2)
    windows.decide(owner, campaign, score=0.9, at=windows.day(10, 5))
    windows.decide(owner, campaign, channel="email", score=0.8, at=windows.day(10, 6))
    (october,) = windows.versions(campaign)
    assert _pair(owner, campaign).status == "interested"

    windows.decide(owner, campaign, score=0.1, at=windows.day(11, 5))

    status = _pair(owner, campaign)
    assert (status.status, status.resolution) == ("awaiting_decision", None)
    assert (status.decision_id, status.engine_resolution) == (october.pk, "Interested")
    (current,) = CurrentDecision.objects.for_org(owner.org).filter(campaign=campaign)
    assert current.pk == october.pk


@pytest.mark.usefixtures("_scripted")
def test_a_window_waiting_below_the_decision_changes_nothing(
    owner: Membership, product: Product
) -> None:
    """Late data for an earlier month waits there; the pair's newest window decided."""
    campaign = windows.windowed_campaign(owner, product, min_channels=2)
    windows.decide(owner, campaign, score=0.9, at=windows.day(11, 5))
    windows.decide(owner, campaign, channel="email", score=0.8, at=windows.day(11, 6))
    windows.decide(owner, campaign, score=0.1, at=windows.day(9, 5))

    status = _pair(owner, campaign)
    assert (status.status, status.resolution) == ("interested", "Interested")
    assert [w.window_id for w in status.waiting] == ["2026-09"]


@pytest.mark.usefixtures("_scripted")
def test_a_decision_in_review_outranks_a_waiting_window(
    owner: Membership, product: Product
) -> None:
    campaign = windows.windowed_campaign(owner, product, min_channels=2)
    windows.decide(owner, campaign, score=0.5, at=windows.day(10, 5))
    windows.decide(owner, campaign, channel="email", score=0.5, at=windows.day(10, 6))
    windows.decide(owner, campaign, score=0.9, at=windows.day(11, 5))

    assert _pair(owner, campaign).status == "needs_review"


@pytest.mark.usefixtures("_scripted")
def test_a_standing_stop_outranks_a_later_waiting_window(
    owner: Membership, product: Product
) -> None:
    """October's opt-out stands; November's window waits for a second channel. The pair
    reads the stop, never `awaiting_decision`, for as long as the window waits."""
    campaign = windows.windowed_campaign(owner, product, min_channels=2)
    optout = windows.receive(owner, campaign, text=windows.OPT_OUT, at=windows.day(10, 5))
    Communication.objects.filter(pk=optout.pk).update(created_at=windows.day(10, 5))
    windows.run_job(optout)
    windows.decide(owner, campaign, score=0.8, at=windows.day(11, 5))

    status = _pair(owner, campaign)
    assert len(status.waiting) == 1
    assert (status.status, status.resolution, status.to_stop) == (
        "not_interested",
        "Not interested",
        True,
    )

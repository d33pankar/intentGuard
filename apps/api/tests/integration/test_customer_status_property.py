"""`customer_campaign_status` equals the pure rules and the other reads it repeats:
every row's status and resolution are `derive_status` of its own counts, its attempt
columns are `contacts.selectors.metrics_of`, and its decision columns are the
`decisions_current` row of the pair, a windowed campaign's newest window's included
(ADR-0035), whether or not a window waits above it (slice 4.8)."""

from __future__ import annotations

import itertools
from datetime import UTC, datetime

import pytest
from django.db import transaction
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import add_policy_version, create_campaign
from intentguard.communications.services import IngestRequest, ingest
from intentguard.contacts import selectors as contact_selectors
from intentguard.customers.models import Customer
from intentguard.dashboard.models import CustomerCampaignStatus
from intentguard.decisions.models import CurrentDecision, Decision, PendingWindow
from intentguard.decisions.services import process_communication
from intentguard.domain.contacts import ContactOutcome, is_successful
from intentguard.domain.status import CurrentDecisionFacts, derive_status
from intentguard.orgs.models import Membership
from support.contacts import BASE_TIME, at, row, submit

pytestmark = pytest.mark.django_db

TEXTS = {
    "interested": "Customer: Yes, send me the details.",
    "opt_out": "Customer: No thanks, I'm not interested. Stop calling me.",
    "review": "Agent: Can you hear me? Customer: Yes.",
    "pending": "Customer: Call me back next week.",
}
_ids = itertools.count()


# When a pair's communications happened: a windowed campaign decides them in two months.
EVENT_TIMES = (
    datetime(2026, 9, 12, 9, 0, tzinfo=UTC),
    datetime(2026, 10, 3, 9, 0, tzinfo=UTC),
    datetime(2026, 9, 20, 9, 0, tzinfo=UTC),
)
# The default, a second per-communication one, a monthly one, and (slice 4.8) a monthly
# one that waits for two channels: its calls alone wait, unless one opts out.
CAMPAIGNS = 4


@st.composite
def histories(draw: st.DrawFn) -> list[tuple[int, int, list[str], list[str]]]:
    """Per (customer, campaign) pair: its attempt outcomes and its communications, each
    `interested` or `review` (scored) or `pending` (left in the queue)."""
    pairs = []
    for customer in range(draw(st.integers(min_value=1, max_value=3))):
        for campaign in range(CAMPAIGNS):
            outcomes = draw(
                st.lists(st.sampled_from([o.value for o in ContactOutcome]), max_size=3)
            )
            texts = draw(st.lists(st.sampled_from(sorted(TEXTS)), max_size=3))
            if outcomes or texts:
                pairs.append((customer, campaign, outcomes, texts))
    return pairs


def _build(
    owner: Membership, campaigns: list[Campaign], pairs: list[tuple[int, int, list[str], list[str]]]
) -> int:
    """Builds the histories; returns the run number the phones were minted with."""
    n = next(_ids)
    attempts = []
    for customer, campaign, outcomes, texts in pairs:
        phone = f"+91 97{n:03d}0 {customer:05d}"
        for i, outcome in enumerate(outcomes):
            attempts.append(
                row(
                    f"h{n}-{customer}-{campaign}-{i}",
                    phone=phone,
                    outcome=outcome,
                    occurred_at=at(i),
                    campaign_id=str(campaigns[campaign].pk),
                )
            )
        for k, text in enumerate(texts):
            communication = ingest(
                actor=owner,
                request=IngestRequest(
                    text=TEXTS[text],
                    campaign_id=campaigns[campaign].pk,
                    phone=phone,
                    idempotency_key=f"h{n}-{customer}-{campaign}-{k}",
                    event_time=EVENT_TIMES[k % len(EVENT_TIMES)],
                ),
            ).communication
            if text != "pending":
                process_communication(communication.pk)
    if attempts:
        assert submit(owner, attempts).created == len(attempts)
    return n


def _facts(status: CustomerCampaignStatus) -> CurrentDecisionFacts | None:
    if status.decision_id is None:
        return None
    assert status.decision_status is not None
    return CurrentDecisionFacts(status.decision_status, status.engine_resolution, status.to_stop)


@settings(
    max_examples=8, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(pairs=histories())
def test_view_matches_derive_status(
    owner: Membership, product: Product, pairs: list[tuple[int, int, list[str], list[str]]]
) -> None:
    with transaction.atomic():
        campaigns = _campaigns(owner, product)
        n = _build(owner, campaigns, pairs)

        rows = {
            (r.customer.mid, r.campaign_id): r
            for r in CustomerCampaignStatus.objects.for_org(owner.org).select_related("customer")
        }
        assert len(rows) == len(pairs)
        mids = dict(
            Customer.objects.for_org(owner.org).values_list("identifiers__value_raw", "mid")
        )
        current = {
            (d.customer_id, d.campaign_id): d.pk for d in CurrentDecision.objects.for_org(owner.org)
        }
        for customer, campaign, outcomes, texts in pairs:
            status = rows[(mids[f"+91 97{n:03d}0 {customer:05d}"], campaigns[campaign].pk)]
            # The counts come from the history that was generated, not from the view.
            assert (status.attempts_total, status.attempts_successful) == (
                len(outcomes),
                sum(is_successful(o) for o in outcomes),
            )
            assert status.attempts_failed == len(outcomes) - status.attempts_successful
            assert status.communications_total == len(texts)
            expected = derive_status(
                attempts_total=len(outcomes),
                attempts_successful=status.attempts_successful,
                communications_total=len(texts),
                decision=_facts(status),
                waiting=_waits_above(status),
            )
            assert (status.status, status.resolution) == (expected.status, expected.resolution)
            not_contacted = bool(outcomes) and status.attempts_successful == 0 and not texts
            assert (status.status == "not_contacted") is not_contacted
            if not texts:
                assert status.decision_id is None and status.created_at == BASE_TIME
            # The decision is the pair's `decisions_current` row, whatever its windows.
            assert status.decision_id == current.get((status.customer_id, status.campaign_id))
        transaction.set_rollback(True)


def _waits_above(status: CustomerCampaignStatus) -> bool:
    """The rule read independently: a waiting window of the pair that ranks above its
    current decision (a month by its end, the rolling series by the later of its end and
    when it began to wait, a `default` version by when it was decided), or any when the
    pair has none."""
    rows = PendingWindow.objects.filter(
        customer_id=status.customer_id, campaign_id=status.campaign_id
    )
    ranks = [
        max(w.window_end, w.created_at) if w.window_id == "rolling_30d" else w.window_end
        for w in rows
    ]
    if status.decision_id is None:
        return bool(ranks)
    current = Decision.objects.get(pk=status.decision_id)
    if current.window_id == "rolling_30d" and current.window_end is not None:
        decided = max(current.window_end, current.created_at)
    else:
        decided = current.window_end or current.created_at
    return any(rank > decided for rank in ranks)


def _campaigns(owner: Membership, product: Product) -> list[Campaign]:
    waits = create_campaign(actor=owner, product=product, name="Waits", window_policy="monthly")
    add_policy_version(campaign=waits, created_by=owner.user, min_channels=2)
    return [
        Campaign.objects.get(product=product, is_default=True),
        create_campaign(actor=owner, product=product, name="Second"),
        create_campaign(actor=owner, product=product, name="Monthly", window_policy="monthly"),
        waits,
    ]


def test_attempt_columns_match_contact_metrics(owner: Membership, product: Product) -> None:
    campaigns = _campaigns(owner, product)
    _build(
        owner,
        campaigns,
        [
            (0, 0, ["no_answer", "connected", "busy", "voicemail", "unreachable"], []),
            (0, 1, ["declined", "wrong_number"], ["pending"]),
            (1, 0, ["connected", "connected"], ["interested"]),
        ],
    )

    rows = list(CustomerCampaignStatus.objects.for_org(owner.org).select_related("customer"))
    assert len(rows) == 3
    for status in rows:
        [metrics] = contact_selectors.metrics_of(
            owner.org, customer=status.customer, campaign_id=status.campaign_id
        )
        assert (
            status.attempts_total,
            status.attempts_successful,
            status.attempts_failed,
            status.first_contacted_at,
            status.last_contacted_at,
            status.last_attempt_at,
            status.last_outcome,
        ) == (
            metrics.attempts_total,
            metrics.attempts_successful,
            metrics.attempts_failed,
            metrics.first_contacted_at,
            metrics.last_contacted_at,
            metrics.last_attempt_at,
            metrics.last_outcome,
        )


def test_decision_columns_match_decisions_current(owner: Membership, product: Product) -> None:
    campaigns = _campaigns(owner, product)
    _build(
        owner,
        campaigns,
        [
            (0, 0, ["no_answer"], ["interested", "review"]),
            (0, 1, [], ["review"]),
            (1, 0, ["connected"], ["interested"]),
            (2, 1, ["busy"], []),
        ],
    )

    rows = {
        (r.customer_id, r.campaign_id): r for r in CustomerCampaignStatus.objects.for_org(owner.org)
    }
    current = {
        (d.customer_id, d.campaign_id): d
        for d in CurrentDecision.objects.for_org(owner.org).filter(window_id="default")
    }
    assert len(current) == 3 and set(current) <= set(rows)
    for key, decision in current.items():
        status = rows[key]
        assert (
            status.decision_id,
            status.decision_version,
            status.decision_status,
            status.decision_source,
            status.engine_resolution,
            status.to_stop,
            status.aggregate_score,
            status.decided_at,
        ) == (
            decision.pk,
            decision.version,
            decision.status,
            decision.source,
            decision.engine_resolution,
            decision.to_stop,
            decision.aggregate_score,
            decision.created_at,
        )
    undecided = [r for key, r in rows.items() if key not in current]
    assert [r.decision_id for r in undecided] == [None]
    assert Customer.objects.for_org(owner.org).count() == 3


def test_decision_columns_follow_the_newest_window(owner: Membership, product: Product) -> None:
    """A monthly campaign's pair has versions in two windows; its row is the newest
    window's, as its `decisions_current` row is, though September's was decided last."""
    campaigns = _campaigns(owner, product)
    _build(owner, campaigns, [(0, 2, ["connected"], ["interested", "review", "interested"])])

    status = CustomerCampaignStatus.objects.for_org(owner.org).get(campaign=campaigns[2])
    (decision,) = CurrentDecision.objects.for_org(owner.org).filter(campaign=campaigns[2])
    assert decision.window_id == "2026-10"
    assert (
        Decision.objects.filter(campaign=campaigns[2]).latest("created_at").window_id == "2026-09"
    )
    assert (
        status.decision_id,
        status.decision_version,
        status.decision_status,
        status.engine_resolution,
        status.aggregate_score,
        status.decided_at,
    ) == (
        decision.pk,
        decision.version,
        decision.status,
        decision.engine_resolution,
        decision.aggregate_score,
        decision.created_at,
    )

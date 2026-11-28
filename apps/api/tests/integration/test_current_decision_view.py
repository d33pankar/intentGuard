"""`decisions_current` v2 (ADR-0017, ADR-0018) and v3 (ADR-0035): inside a window, the
newest decision across the customer's merge group; per pair, the current version of
its newest window (v3: one row per effective customer and campaign).

A merged customer's decisions stay on its own rows (history never moves); the
view keys them by the survivor (`customer_id`) and names the row's own customer
as `decided_customer_id`. On unmerged data it returns what v1 returned: the
highest version of each series. There is no merge service before slice 2.6, so
these tests redirect a customer directly, as that service will.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from django.utils import timezone

from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import create_product
from intentguard.communications.services import IngestRequest, ingest
from intentguard.customers.models import Customer
from intentguard.dashboard import selectors as dashboard_selectors
from intentguard.dashboard.models import CustomerCampaignStatus
from intentguard.decisions.models import CurrentDecision, Decision
from intentguard.decisions.selectors import current_decision_for
from intentguard.decisions.services import process_communication
from intentguard.orgs.models import Membership
from support.windows import (
    OPT_OUT,
    day,
    decide,
    deciding_per_communication,
    script_scores,
    ticking_clock,
    windowed_campaign,
)

pytestmark = pytest.mark.django_db

INTERESTED = "Customer: Yes, I'm very interested! Please sign me up today."
NOT_INTERESTED = "Customer: No thanks, I'm not interested. Stop calling me."
MAYBE = "Customer: Not now, maybe later in the year."


def _score(owner: Membership, text: str, phone: str) -> Decision:
    communication = ingest(
        actor=owner, request=IngestRequest(text=text, product_code="gold-card", phone=phone)
    ).communication
    outcome = process_communication(communication.pk)
    assert outcome.decision is not None
    return outcome.decision


def _merge(merged: Customer, *, into: Customer) -> None:
    """What the 2.6 service will do, done directly: redirect `merged` to `into`."""
    Customer.objects.filter(pk=merged.pk).update(merged_into=into, merged_at=timezone.now())


def _current(owner: Membership) -> list[CurrentDecision]:
    return list(CurrentDecision.objects.for_org(owner.org).select_related("customer"))


def test_unmerged_series_show_their_highest_version(owner: Membership, product: Product) -> None:
    first = _score(owner, INTERESTED, "9000000001")
    second = _score(owner, NOT_INTERESTED, "9000000001")  # the same customer, version 2
    other = _score(owner, INTERESTED, "9000000002")

    rows = {row.customer_id: row for row in _current(owner)}

    assert set(rows) == {first.customer_id, other.customer_id}
    assert rows[first.customer_id].pk == second.pk and rows[first.customer_id].version == 2
    assert rows[other.customer_id].pk == other.pk
    # Nobody is merged: each row's effective customer is its own.
    assert all(row.decided_customer_id == row.customer_id for row in rows.values())


def test_within_a_series_the_highest_version_wins_whatever_the_clocks_say(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two worker hosts can disagree on the time. The row lock orders a series' writes,
    so within one customer's series the version decides; `created_at` only orders
    versions across a merge group."""
    first = _score(owner, INTERESTED, "9000000001")
    real_now = timezone.now
    monkeypatch.setattr(timezone, "now", lambda: real_now() - timedelta(minutes=5))
    second = _score(owner, NOT_INTERESTED, "9000000001")
    assert second.version == 2 and second.created_at < first.created_at

    (row,) = _current(owner)

    assert row.pk == second.pk and row.version == 2


def test_the_view_carries_the_provenance_columns(owner: Membership, product: Product) -> None:
    decision = _score(owner, INTERESTED, "9000000001")

    (row,) = _current(owner)

    assert row.pk == decision.pk
    assert row.source == "engine" and row.created_by_id is None and row.supersedes_id is None
    assert row.author_display == "Engine" and row.policy_version == 1


def test_a_merge_group_has_one_row_keyed_by_the_survivor(
    owner: Membership, product: Product
) -> None:
    older = _score(owner, INTERESTED, "9000000001")
    newer = _score(owner, NOT_INTERESTED, "9000000002")
    survivor = Customer.objects.get(pk=older.customer_id)
    merged = Customer.objects.get(pk=newer.customer_id)
    assert len(_current(owner)) == 2

    _merge(merged, into=survivor)

    (row,) = _current(owner)
    assert row.pk == newer.pk  # the newest decision in the group
    assert row.customer_id == survivor.pk and row.customer.mid == survivor.mid
    assert row.decided_customer_id == merged.pk
    # The decision itself still belongs to the customer it was decided for.
    assert Decision.objects.get(pk=newer.pk).customer_id == merged.pk


def test_the_newest_decision_wins_across_the_group_not_the_highest_version(
    owner: Membership, product: Product
) -> None:
    _score(owner, INTERESTED, "9000000001")
    survivor_v2 = _score(owner, NOT_INTERESTED, "9000000001")
    merged_v1 = _score(owner, MAYBE, "9000000002")  # decided last
    survivor = Customer.objects.get(pk=survivor_v2.customer_id)
    merged = Customer.objects.get(pk=merged_v1.customer_id)

    _merge(merged, into=survivor)

    (row,) = _current(owner)
    assert row.pk == merged_v1.pk and row.version == 1
    assert row.customer_id == survivor.pk and row.decided_customer_id == merged.pk


def test_the_dashboard_counts_a_merged_pair_once(owner: Membership, product: Product) -> None:
    kept = _score(owner, INTERESTED, "9000000001")
    gone = _score(owner, NOT_INTERESTED, "9000000002")
    survivor = Customer.objects.get(pk=kept.customer_id)
    before = dashboard_selectors.summary(owner.org)
    assert (before.customers_decided, before.interested, before.not_interested) == (2, 1, 1)

    _merge(Customer.objects.get(pk=gone.customer_id), into=survivor)

    after = dashboard_selectors.summary(owner.org)
    assert (after.customers_decided, after.interested, after.not_interested) == (1, 0, 1)
    results = list(dashboard_selectors.results(owner.org))
    assert [(r.customer.mid, r.pk) for r in results] == [(survivor.mid, gone.pk)]
    assert getattr(results[0], "communication_id", None) is not None  # the annotation


def test_current_decision_for_reads_the_view_through_the_merge(
    owner: Membership, product: Product
) -> None:
    kept = _score(owner, INTERESTED, "9000000001")
    gone = _score(owner, NOT_INTERESTED, "9000000002")
    survivor = Customer.objects.get(pk=kept.customer_id)
    merged = Customer.objects.get(pk=gone.customer_id)
    campaign = Campaign.objects.get(pk=kept.campaign_id)
    found = current_decision_for(owner.org, merged, campaign)
    assert found is not None and found.pk == gone.pk

    _merge(merged, into=survivor)

    for customer in (survivor, Customer.objects.get(pk=merged.pk)):
        current = current_decision_for(owner.org, customer, campaign)
        assert current is not None and current.pk == gone.pk, customer.mid
    other = create_product(actor=owner, code="silver", name="Silver").campaigns.get(is_default=True)
    assert current_decision_for(owner.org, survivor, other) is None


# ---- v3 (ADR-0035): one row per pair, its newest window's -------------------------------


def test_a_pair_has_one_row_holding_its_newest_window(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """October decided after November: the row is November's, the later window."""
    script_scores(monkeypatch)
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.9, at=day(11, 5))
    decide(owner, campaign, score=0.1, at=day(10, 5))
    october = Decision.objects.get(campaign=campaign, window_id="2026-10")
    november = Decision.objects.get(campaign=campaign, window_id="2026-11")
    assert october.created_at > november.created_at

    (row,) = [r for r in _current(owner) if r.campaign_id == campaign.pk]

    assert row.pk == november.pk and row.window_id == "2026-11"
    assert (row.window_start, row.window_end) == (november.window_start, november.window_end)


def test_across_windows_a_default_version_ranks_by_when_it_was_decided(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """v4 ranks a pair's windows by `COALESCE(window_end, created_at)`: November's
    window (it ends on 1 December) outranks a `default` stop decided on 22 November, and
    that stop outranks October's window (it ended on 1 November), though October's was
    decided after it (a late message, once the campaign began to fuse)."""
    script_scores(monkeypatch)
    ticking_clock(monkeypatch)  # decided "now": 22 November 2026
    november = windowed_campaign(owner, product)
    decide(owner, november, score=0.9, at=day(11, 5))
    with deciding_per_communication(monkeypatch):
        decide(owner, november, score=0.1, at=day(11, 6))
    october = windowed_campaign(owner, product)
    with deciding_per_communication(monkeypatch):
        decide(owner, october, text=OPT_OUT, at=day(11, 21))  # a stop, decided in `default`
    decide(owner, october, score=0.9, at=day(10, 10))  # October's first windowed version

    rows = {r.campaign_id: r for r in _current(owner)}

    assert (rows[november.pk].window_id, rows[november.pk].to_stop) == ("2026-11", False)
    assert (rows[october.pk].window_id, rows[october.pk].to_stop) == ("default", True)


def test_inside_a_window_the_newest_across_the_merge_group_wins(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    script_scores(monkeypatch)
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.9, at=day(11, 5), phone="+91 98765 47101")
    decide(owner, campaign, score=0.8, at=day(11, 6), phone="+91 98765 47101")
    decide(owner, campaign, score=0.1, at=day(11, 7), phone="+91 98765 47102")  # newest, v1
    survivor = Customer.objects.get(identifiers__value_raw="+91 98765 47101")
    merged = Customer.objects.get(identifiers__value_raw="+91 98765 47102")

    _merge(merged, into=survivor)

    (row,) = [r for r in _current(owner) if r.campaign_id == campaign.pk]
    assert (row.decided_customer_id, row.version) == (merged.pk, 1)
    assert row.customer_id == survivor.pk


@pytest.mark.parametrize("policy", ["rolling_30d", "monthly"])
@pytest.mark.parametrize(
    "sent", [datetime(2026, 11, 22, 9, 50, tzinfo=UTC), datetime(2026, 10, 22, 9, 50, tzinfo=UTC)]
)
def test_an_opt_out_sent_before_the_cutover_stops_the_pair(
    owner: Membership,
    product: Product,
    monkeypatch: pytest.MonkeyPatch,
    policy: str,
    sent: datetime,
) -> None:
    """A campaign decided `default` at 10:00; after the cutover an opt-out email sent at
    09:50 (or a month before) arrives. A rolling version ranks by the later of its
    window's end and when it was decided (its end is an event, which trails the
    clock), so it outranks the `default` continue; a monthly one by its month's end."""
    script_scores(monkeypatch)
    ticking_clock(monkeypatch, datetime(2026, 11, 22, 10, 0, tzinfo=UTC))
    campaign = windowed_campaign(owner, product, policy)
    with deciding_per_communication(monkeypatch):
        decide(owner, campaign, score=0.9, at=datetime(2026, 11, 22, 9, 55, tzinfo=UTC))
    ticking_clock(monkeypatch, datetime(2026, 11, 22, 10, 30, tzinfo=UTC))

    decide(owner, campaign, channel="email", text=OPT_OUT, at=sent)

    (row,) = [r for r in _current(owner) if r.campaign_id == campaign.pk]
    assert row.window_id != "default" and row.to_stop is True
    status = CustomerCampaignStatus.objects.for_org(owner.org).get(campaign=campaign)
    assert (status.decision_id, status.status) == (row.pk, "not_interested")

"""Readiness and cutoff (ADR-0035, slice 4.8), through the worker's job function: a window
with no version waits until it holds an assessment of the policy's `min_channels`
channels (an opt-out never waits), and the `close_windows` sweep decides it at its
cutoff, `cutoff_hours` after its first communication was received, with what it has. A
window whose communications all failed or were skipped is a review with no inputs.

Every communication is received on the test clock, 22 November 2026; the sweep is given
its `now`."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from django.core.serializers.json import DjangoJSONEncoder
from django.db import OperationalError
from django.test import Client
from procrastinate.jobs import Job

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import add_policy_version
from intentguard.communications.models import Communication
from intentguard.customers.models import Customer
from intentguard.customers.services import IdentityConflictError, merge_customers, resolve_customer
from intentguard.dashboard.models import CustomerCampaignStatus
from intentguard.datasets.models import LabeledExample
from intentguard.decisions import services as decision_services
from intentguard.decisions.models import CurrentDecision, PendingWindow
from intentguard.decisions.selectors import communication_detail
from intentguard.decisions.services import CloseReport, close_windows
from intentguard.domain.fusion import NO_SIGNAL_SCORE, NO_VALID_INPUT
from intentguard.modelregistry import services as model_services
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import sync_registry
from intentguard.orgs.models import Membership
from intentguard.reviews.models import Review
from intentguard.reviews.selectors import in_review, queue_items
from intentguard.reviews.services import record_conflict_review
from intentguard.worker import tasks
from support.windows import (
    BARE,
    BREAKS,
    CLOCK_START,
    OPT_OUT,
    day,
    decide,
    receive,
    run_job,
    run_last_job,
    script_scores,
    ticking_clock,
    versions,
    waiting,
    windowed_campaign,
)

if TYPE_CHECKING:
    from conftest import RenderedLogs

pytestmark = pytest.mark.django_db

CUTOFF = timedelta(hours=72)
BEFORE_CUTOFF = CLOCK_START + timedelta(hours=71)
AFTER_CUTOFF = CLOCK_START + timedelta(hours=73)
A, B = "+91 90000 10001", "+91 90000 10002"


@pytest.fixture(autouse=True)
def _scripted(monkeypatch: pytest.MonkeyPatch) -> None:
    script_scores(monkeypatch)
    ticking_clock(monkeypatch)  # received "now": 22 November 2026


def _two_channels(
    owner: Membership, product: Product, policy: str = "monthly", **fields: object
) -> Campaign:
    return windowed_campaign(owner, product, policy, min_channels=2, **fields)


def test_a_window_that_needs_two_channels_waits_on_one(owner: Membership, product: Product) -> None:
    campaign = _two_channels(owner, product)
    call = decide(owner, campaign, score=0.8, at=day(11, 5))

    assert versions(campaign) == []
    (row,) = waiting(campaign)
    assert (row.window_id, row.customer_id) == ("2026-11", call.customer_id)
    assert row.cutoff_at == call.created_at + CUTOFF
    assert Communication.objects.get(pk=call.pk).status == "scored"
    detail = communication_detail(owner.org, call.pk)
    assert detail.decision is None and detail.waiting is not None
    assert detail.waiting.pk == row.pk
    (status,) = CustomerCampaignStatus.objects.for_org(owner.org).filter(campaign=campaign)
    assert (status.status, status.decision_id) == ("awaiting_decision", None)
    assert [w.pk for w in status.waiting] == [row.pk]


def test_the_second_channel_decides_the_window(owner: Membership, product: Product) -> None:
    campaign = _two_channels(owner, product)
    call = decide(owner, campaign, score=0.8, at=day(11, 5))
    email = decide(owner, campaign, channel="email", score=0.7, at=day(11, 6))

    (v1,) = versions(campaign)
    assert {i.assessment.communication_id for i in v1.inputs.all()} == {call.pk, email.pk}
    assert (v1.status, v1.to_stop, v1.scored_communication_id) == ("DECIDED", False, email.pk)
    assert waiting(campaign) == []
    assert communication_detail(owner.org, call.pk).waiting is None


def test_a_thanks_on_a_second_channel_does_not_release_the_wait(
    owner: Membership, product: Product
) -> None:
    """A bare reply is heard but has nothing to count: the window still waits for a
    second channel with a usable score, and the cutoff decides on the call."""
    campaign = _two_channels(owner, product)
    decide(owner, campaign, score=0.8, at=day(11, 5))
    decide(owner, campaign, channel="email", text="Ok, thanks.", at=day(11, 6))

    assert versions(campaign) == []
    assert len(waiting(campaign)) == 1
    assert close_windows(now=AFTER_CUTOFF) == CloseReport(decided=1)
    (v1,) = versions(campaign)
    assert sorted(i.availability for i in v1.inputs.all()) == ["no_signal", "present"]


def test_a_channel_the_policy_weighs_0_does_not_release_the_wait(
    owner: Membership, product: Product
) -> None:
    campaign = _two_channels(owner, product, fusion="weighted", channel_weights={"email": 0})
    decide(owner, campaign, score=0.8, at=day(11, 5))
    decide(owner, campaign, channel="email", score=0.9, at=day(11, 6))

    assert versions(campaign) == []
    decide(owner, campaign, channel="form", score=0.7, at=day(11, 7))
    (v1,) = versions(campaign)
    assert {i.channel: i.availability for i in v1.inputs.all()} == {
        "call": "present",
        "email": "unweighted",
        "form": "present",
    }


def test_a_bare_reply_alone_decides_under_the_default_readiness(
    owner: Membership, product: Product
) -> None:
    """With `min_channels` 1 any assessment decides, as before 4.8."""
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, text=BARE, at=day(11, 5))

    (v1,) = versions(campaign)
    assert v1.status == "REQUIRES_REVIEW" and waiting(campaign) == []


def test_more_of_one_channel_still_waits(owner: Membership, product: Product) -> None:
    campaign = _two_channels(owner, product)
    decide(owner, campaign, score=0.8, at=day(11, 5))
    decide(owner, campaign, score=0.2, at=day(11, 6))

    assert versions(campaign) == []
    assert len(waiting(campaign)) == 1


def test_the_sweep_decides_at_the_cutoff_and_reports_the_missing_channel(
    owner: Membership, product: Product
) -> None:
    campaign = _two_channels(owner, product, expected_channels=["call", "email"])
    call = decide(owner, campaign, score=0.8, at=day(11, 5))

    assert close_windows(now=BEFORE_CUTOFF) == CloseReport()
    assert versions(campaign) == []

    assert close_windows(now=AFTER_CUTOFF) == CloseReport(decided=1)

    (v1,) = versions(campaign)
    assert [i.assessment.communication_id for i in v1.inputs.all()] == [call.pk]
    assert v1.missing_channels == ["email"]
    assert (v1.status, v1.engine_resolution, v1.to_stop) == ("DECIDED", "Interested", False)
    assert (v1.supersedes_id, v1.scored_communication_id, v1.review_reason) == (None, None, "")
    assert waiting(campaign) == []
    # A second run finds nothing to do.
    assert close_windows(now=AFTER_CUTOFF + timedelta(days=30)) == CloseReport()
    assert len(versions(campaign)) == 1


def test_a_window_whose_communications_all_failed_is_a_review_with_no_inputs(
    owner: Membership, product: Product
) -> None:
    """With the default readiness too: a failed communication brings no input, and the
    window must still reach its cutoff (open question 14)."""
    campaign = windowed_campaign(owner, product)
    failed = receive(owner, campaign, text=BREAKS, at=day(11, 5))
    run_last_job(failed)

    assert failed.status == "failed"
    assert versions(campaign) == []
    (row,) = waiting(campaign)
    assert row.cutoff_at == failed.created_at + CUTOFF

    assert close_windows(now=AFTER_CUTOFF) == CloseReport(no_input=1)

    (v1,) = versions(campaign)
    assert (v1.status, v1.engine_resolution, v1.to_stop) == ("REQUIRES_REVIEW", None, None)
    assert v1.aggregate_score == NO_SIGNAL_SCORE
    assert (v1.review_reason, v1.reason) == (NO_VALID_INPUT, "no valid channel assessment")
    assert list(v1.inputs.all()) == []
    (item,) = queue_items(owner.org, list(in_review(owner.org)))
    assert (item.review_reason, item.communication_id, item.assessment) == (
        NO_VALID_INPUT,
        None,
        None,
    )


def test_a_skipped_communication_makes_its_window_wait(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(owner, product)
    purged = receive(owner, campaign, score=0.8, at=day(11, 5))
    Communication.objects.filter(pk=purged.pk).update(text=None)
    run_job(purged)

    assert Communication.objects.get(pk=purged.pk).status == "skipped"
    assert len(waiting(campaign)) == 1
    assert close_windows(now=AFTER_CUTOFF) == CloseReport(no_input=1)


def test_a_job_the_stalled_recovery_gave_up_makes_its_window_wait(
    owner: Membership, product: Product
) -> None:
    campaign = windowed_campaign(owner, product)
    stuck = receive(owner, campaign, score=0.8, at=day(11, 5))
    job = Job(
        id=1,
        queue="scoring",
        lock=None,
        queueing_lock=None,
        task_name="score_communication",
        task_kwargs={"communication_id": str(stuck.pk)},
        attempts=tasks.MAX_RETRIES,
    )

    tasks.settle_abandoned(job)

    assert Communication.objects.get(pk=stuck.pk).status == "failed"
    (row,) = waiting(campaign)
    assert row.cutoff_at == stuck.created_at + CUTOFF


def test_a_failure_settles_whatever_its_window_meets(
    owner: Membership,
    product: Product,
    monkeypatch: pytest.MonkeyPatch,
    rendered_logs: RenderedLogs,
) -> None:
    """A job never poisons a batch: the window's evaluation failing (a lock timeout, a
    merge in flight) leaves the communication `failed` all the same, logged by type."""
    campaign = windowed_campaign(owner, product)
    failed = receive(owner, campaign, text=BREAKS, at=day(11, 5))
    secret = "the row (+91 98765 47001) is locked"

    def timed_out(*_args: object, **_kwargs: object) -> None:
        raise OperationalError(secret)

    monkeypatch.setattr(decision_services, "lock_effective_customer", timed_out)

    run_last_job(failed)

    assert failed.status == "failed"
    assert waiting(campaign) == []
    [logged] = rendered_logs.named("window_wait_failed")
    assert (logged["communication_id"], logged["error_type"]) == (
        str(failed.pk),
        "OperationalError",
    )
    assert rendered_logs.lines and secret not in rendered_logs.text


def test_a_failure_leaves_a_decided_window_as_it_is(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.8, at=day(11, 5))
    add_policy_version(campaign=campaign, created_by=owner.user, threshold=0.55)
    run_last_job(receive(owner, campaign, text=BREAKS, at=day(11, 6)))

    assert len(versions(campaign)) == 1  # a failure is no evidence: the policy change waits
    assert waiting(campaign) == []


def test_a_per_communication_campaign_ignores_readiness(
    owner: Membership, product: Product
) -> None:
    campaign = Campaign.objects.get(product=product, is_default=True)
    add_policy_version(campaign=campaign, created_by=owner.user, min_channels=4)
    decide(owner, campaign, score=0.8, at=day(11, 5))
    run_last_job(receive(owner, campaign, text=BREAKS, at=day(11, 6)))

    (v1,) = versions(campaign)
    assert v1.window_id == "default"
    assert not PendingWindow.objects.exists()


# ---- an opt-out never waits -------------------------------------------------------------


@pytest.mark.parametrize("policy", ["monthly", "rolling_30d"])
def test_an_opt_out_by_event_time_never_waits(
    owner: Membership, product: Product, policy: str
) -> None:
    campaign = windowed_campaign(owner, product, policy, min_channels=4)
    decide(owner, campaign, score=0.9, at=day(11, 4))
    decide(owner, campaign, text=OPT_OUT, at=day(11, 5))

    (v1,) = versions(campaign)
    assert (v1.to_stop, v1.engine_resolution) == (True, "Not interested")
    assert waiting(campaign) == []


def test_an_opt_out_by_receipt_never_waits_in_a_month(owner: Membership, product: Product) -> None:
    """Sent in October, received in November: both months stop at once, the November
    window that waited for a second channel included."""
    campaign = _two_channels(owner, product)
    decide(owner, campaign, score=0.9, at=day(11, 5))
    assert len(waiting(campaign)) == 1

    decide(owner, campaign, text=OPT_OUT, at=day(10, 10))

    by_window = {d.window_id: d for d in versions(campaign)}
    assert set(by_window) == {"2026-10", "2026-11"}
    assert all(d.to_stop for d in by_window.values())
    assert waiting(campaign) == []
    (current,) = CurrentDecision.objects.for_org(owner.org).filter(campaign=campaign)
    assert (current.window_id, current.to_stop) == ("2026-11", True)


def test_an_opt_out_by_receipt_never_waits_in_a_rolling_window(
    owner: Membership, product: Product
) -> None:
    """Its event time is months before the window; received now, the rolling window holds
    it all the same, and it stops the window that waited."""
    campaign = _two_channels(owner, product, "rolling_30d")
    decide(owner, campaign, score=0.9, at=day(11, 20))
    assert len(waiting(campaign)) == 1

    decide(owner, campaign, text=OPT_OUT, at=day(8, 1))

    (v1,) = versions(campaign)
    assert v1.to_stop is True
    assert {i.availability for i in v1.inputs.all()} >= {"opt_out"}
    assert waiting(campaign) == []


# ---- the cutoff --------------------------------------------------------------------------


def test_the_cutoff_counts_from_receipt_not_from_the_event(
    owner: Membership, product: Product
) -> None:
    """A backdated email cannot close a window in the past."""
    campaign = _two_channels(owner, product)
    email = decide(owner, campaign, channel="email", score=0.8, at=day(10, 1))

    (row,) = waiting(campaign)
    assert (row.window_id, row.cutoff_at) == ("2026-10", email.created_at + CUTOFF)
    assert close_windows(now=day(10, 5)) == CloseReport()
    assert close_windows(now=BEFORE_CUTOFF) == CloseReport()
    assert close_windows(now=AFTER_CUTOFF) == CloseReport(decided=1)


def test_a_cutoff_never_moves_later(owner: Membership, product: Product) -> None:
    campaign = _two_channels(owner, product)
    first = decide(owner, campaign, score=0.8, at=day(11, 5))
    add_policy_version(campaign=campaign, created_by=owner.user, min_channels=2, cutoff_hours=168)
    decide(owner, campaign, score=0.7, at=day(11, 6))

    (row,) = waiting(campaign)
    assert row.cutoff_at == first.created_at + CUTOFF  # fixed when it first waited

    add_policy_version(campaign=campaign, created_by=owner.user, min_channels=2, cutoff_hours=24)
    decide(owner, campaign, score=0.6, at=day(11, 7))

    (row,) = waiting(campaign)
    assert row.cutoff_at == first.created_at + timedelta(hours=24)  # earlier is allowed


def test_a_window_received_earlier_moves_its_cutoff_earlier(
    owner: Membership, product: Product
) -> None:
    """A communication received earlier (a batch's) whose job runs later: the window's
    first receipt is the one its cutoff counts from."""
    campaign = _two_channels(owner, product)
    later = decide(owner, campaign, score=0.8, at=day(11, 5))
    earlier = receive(
        owner, campaign, score=0.7, at=day(11, 6), received=CLOCK_START - timedelta(hours=10)
    )
    run_job(earlier)

    (row,) = waiting(campaign)
    assert row.cutoff_at == earlier.created_at + CUTOFF < later.created_at + CUTOFF


# ---- rolling windows ---------------------------------------------------------------------


def test_a_decided_rolling_series_decides_every_new_assessment(
    owner: Membership, product: Product
) -> None:
    campaign = _two_channels(owner, product, "rolling_30d")
    decide(owner, campaign, score=0.8, at=day(11, 1))
    decide(owner, campaign, channel="email", score=0.7, at=day(11, 2))
    decide(owner, campaign, score=0.9, at=day(11, 10))

    v1, v2 = versions(campaign)
    assert v2.supersedes_id == v1.pk
    assert waiting(campaign) == []


def test_a_rolling_series_silent_for_30_days_waits_again(
    owner: Membership, product: Product
) -> None:
    """Its version read nothing the new window holds: the new evidence waits for its
    channels as a new month would, and the old version stays current meanwhile."""
    campaign = _two_channels(owner, product, "rolling_30d")
    decide(owner, campaign, score=0.8, at=day(9, 1))
    decide(owner, campaign, channel="email", score=0.7, at=day(9, 2))
    call = decide(owner, campaign, score=0.2, at=day(11, 20))

    (v1,) = versions(campaign)
    (row,) = waiting(campaign)
    assert (row.window_id, row.window_end) == ("rolling_30d", day(11, 20))
    (status,) = CustomerCampaignStatus.objects.for_org(owner.org).filter(campaign=campaign)
    assert (status.status, status.decision_id) == ("awaiting_decision", v1.pk)

    # Meanwhile the call's page shows the old window's version beside the new wait: the
    # series' current version, and the window it begins again in (ADR-0035).
    detail = communication_detail(owner.org, call.pk)
    assert detail.decision is not None and detail.decision.pk == v1.pk
    assert detail.waiting is not None and detail.waiting.pk == row.pk

    email = decide(owner, campaign, channel="email", score=0.1, at=day(11, 21))

    v1, v2 = versions(campaign)
    assert v2.supersedes_id == v1.pk
    assert {i.assessment.communication_id for i in v2.inputs.all()} == {call.pk, email.pk}
    assert waiting(campaign) == []


def test_a_rolling_window_of_a_failed_communication_ends_at_its_event(
    owner: Membership, product: Product
) -> None:
    """The failed call is the pair's newest event: the window that waits, and the version
    the cutoff writes, run up to it, as a scored call's would."""
    campaign = _two_channels(owner, product, "rolling_30d")
    call = decide(owner, campaign, score=0.8, at=day(11, 1))
    run_last_job(receive(owner, campaign, text=BREAKS, at=day(11, 20)))

    (row,) = waiting(campaign)
    assert row.window_end == day(11, 20)
    assert close_windows(now=AFTER_CUTOFF) == CloseReport(decided=1)
    (v1,) = versions(campaign)
    assert (v1.window_start, v1.window_end) == (day(10, 21), day(11, 20))
    assert [i.assessment.communication_id for i in v1.inputs.all()] == [call.pk]


# ---- merges -----------------------------------------------------------------------------


def _customer(owner: Membership, phone: str, email: str) -> Customer:
    return resolve_customer(actor=owner, phone=phone, email=email, full_name="M").customer


def _merge(owner: Membership, survivor: Customer, merged: Customer) -> None:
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


def test_a_merge_of_two_waiting_windows_keeps_the_earlier_cutoff(
    owner: Membership, product: Product
) -> None:
    campaign = _two_channels(owner, product)
    a = _customer(owner, A, "a@example.com")
    b = _customer(owner, B, "b@example.com")
    decide(owner, campaign, score=0.8, at=day(11, 5), phone=A)
    early = receive(
        owner,
        campaign,
        score=0.7,
        at=day(11, 6),
        phone=B,
        received=CLOCK_START - timedelta(hours=5),
    )
    run_job(early)
    assert len(waiting(campaign)) == 2

    _merge(owner, a, b)

    (row,) = waiting(campaign)
    assert (row.customer_id, row.cutoff_at) == (a.pk, early.created_at + CUTOFF)
    assert versions(campaign) == []  # two calls: still one channel
    assert close_windows(now=early.created_at + CUTOFF) == CloseReport(decided=1)
    (v1,) = versions(campaign)
    assert v1.customer_id == a.pk and v1.inputs.count() == 1  # the call channel's newest


def test_a_merge_that_brings_the_missing_channel_decides_the_window(
    owner: Membership, product: Product
) -> None:
    campaign = _two_channels(owner, product)
    a = _customer(owner, A, "a@example.com")
    b = _customer(owner, B, "b@example.com")
    decide(owner, campaign, score=0.8, at=day(11, 5), phone=A)
    decide(owner, campaign, channel="email", score=0.7, at=day(11, 6), phone=B)

    _merge(owner, a, b)

    (v1,) = versions(campaign)
    assert (v1.customer_id, v1.inputs.count(), v1.scored_communication_id) == (a.pk, 2, None)
    assert waiting(campaign) == []


def test_a_merge_into_a_decided_window_ends_the_merged_customers_wait(
    owner: Membership, product: Product
) -> None:
    """A decided November on the survivor; the merged customer's November waited on a
    failed call alone. Merged, the window is decided and nothing waits."""
    campaign = _two_channels(owner, product)
    a = _customer(owner, A, "a@example.com")
    b = _customer(owner, B, "b@example.com")
    decide(owner, campaign, score=0.8, at=day(11, 5), phone=A)
    decide(owner, campaign, channel="email", score=0.7, at=day(11, 6), phone=A)
    run_last_job(receive(owner, campaign, text=BREAKS, at=day(11, 7), phone=B))
    assert [w.customer_id for w in waiting(campaign)] == [b.pk]

    _merge(owner, a, b)

    assert waiting(campaign) == []
    assert len(versions(campaign)) == 1


# ---- the sweep's failures ---------------------------------------------------------------


def test_one_windows_failure_never_stops_the_others_and_quotes_nothing(
    owner: Membership,
    product: Product,
    monkeypatch: pytest.MonkeyPatch,
    rendered_logs: RenderedLogs,
) -> None:
    campaign = _two_channels(owner, product)
    decide(owner, campaign, score=0.8, at=day(11, 5), phone=A)
    decide(owner, campaign, score=0.8, at=day(11, 5), phone=B)
    first, _ = waiting(campaign)
    real = decision_services.decide_window
    secret = "Customer: my card number is 4111"

    def failing_once(*args: object, **kwargs: object) -> object:
        group = args[1]
        if first.customer_id in group:  # type: ignore[operator]
            raise RuntimeError(secret)
        return real(*args, **kwargs)  # type: ignore[arg-type]

    with monkeypatch.context() as patched:
        patched.setattr(decision_services, "decide_window", failing_once)
        assert close_windows(now=AFTER_CUTOFF) == CloseReport(decided=1, failed=1)

    [logged] = rendered_logs.named("window_not_closed")
    assert (logged["pending_window_id"], logged["error_type"]) == (str(first.pk), "RuntimeError")
    assert rendered_logs.lines and secret not in rendered_logs.text
    assert [w.pk for w in waiting(campaign)] == [first.pk]
    assert close_windows(now=AFTER_CUTOFF) == CloseReport(decided=1)
    assert waiting(campaign) == []


def test_the_sweep_reads_in_batches(owner: Membership, product: Product) -> None:
    campaign = _two_channels(owner, product)
    for i in range(5):
        decide(owner, campaign, score=0.8, at=day(11, 5), phone=f"+91 90000 2000{i}")

    assert close_windows(now=AFTER_CUTOFF, batch_size=2) == CloseReport(decided=5)
    assert waiting(campaign) == []


# ---- the payloads ---------------------------------------------------------------------


def test_the_payloads_say_a_window_waits_and_until_when(
    owner: Membership, owner_client: Client, product: Product
) -> None:
    campaign = _two_channels(owner, product)
    call = decide(owner, campaign, score=0.8, at=day(11, 5))
    (row,) = waiting(campaign)
    expected = {
        "window_id": "2026-11",
        "window_start": "2026-11-01T00:00:00Z",
        "window_end": "2026-12-01T00:00:00Z",
        "cutoff_at": DjangoJSONEncoder().default(row.cutoff_at),
    }

    detail = owner_client.get(f"/api/v1/communications/{call.pk}").json()["data"]
    (status,) = owner_client.get(f"/api/v1/customer-status?campaign_id={campaign.pk}").json()[
        "data"
    ]["items"]

    assert (detail["decision"], detail["waiting"]) == (None, expected)
    assert (status["status"], status["waiting"]) == ("awaiting_decision", [expected])

    close_windows(now=AFTER_CUTOFF)
    detail = owner_client.get(f"/api/v1/communications/{call.pk}").json()["data"]
    assert detail["waiting"] is None and detail["decision"]["review_reason"] == ""


def test_a_version_with_no_input_says_why_it_is_in_review(
    owner: Membership, owner_client: Client, product: Product
) -> None:
    campaign = windowed_campaign(owner, product)
    run_last_job(receive(owner, campaign, text=BREAKS, at=day(11, 5)))
    close_windows(now=AFTER_CUTOFF)
    (v1,) = versions(campaign)

    decision = owner_client.get(f"/api/v1/decisions/{v1.pk}").json()["data"]
    (item,) = owner_client.get("/api/v1/reviews/queue/decisions").json()["data"]["items"]

    assert (decision["review_reason"], decision["inputs"], decision["aggregate_score"]) == (
        "no_valid_input",
        [],
        0.5,
    )
    assert (decision["to_stop"], decision["reason"]) == (None, "no valid channel assessment")
    assert (item["review_reason"], item["communication_id"], item["assessment"]) == (
        "no_valid_input",
        None,
        None,
    )


# ---- the policy's model before the customer ---------------------------------------------


def test_the_sweep_holds_the_policys_model_before_the_customer(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The scoring job's order, under a policy that names a model: its fair queue and row
    first, then the effective customer."""
    sync_registry()
    baseline = ModelVersion.objects.owned_by(None).get(name="baseline")
    campaign = _two_channels(owner, product, model_version_id=baseline.pk)
    decide(owner, campaign, score=0.8, at=day(11, 5))
    taken: list[object] = []
    real_hold, real_lock = model_services.hold_active, decision_services.lock_effective_customer

    def hold(model: ModelVersion) -> None:
        taken.append(model.pk)
        real_hold(model)

    def lock(org_id: uuid.UUID, customer_id: uuid.UUID) -> object:
        taken.append("customer")
        return real_lock(org_id, customer_id)

    monkeypatch.setattr(model_services, "hold_active", hold)
    monkeypatch.setattr(decision_services, "lock_effective_customer", lock)

    assert close_windows(now=AFTER_CUTOFF) == CloseReport(decided=1)

    assert taken == [baseline.pk, "customer"]


# ---- the backstop -------------------------------------------------------------------------


def _fail_with_no_window_step(
    owner: Membership, campaign: Campaign, monkeypatch: pytest.MonkeyPatch, **fields: object
) -> Communication:
    """A communication whose scoring failed for good and whose window step failed too
    (`window_wait_failed`): failed, and no pending row."""
    failed = receive(owner, campaign, text=BREAKS, **fields)  # type: ignore[arg-type]
    real_wait = decision_services.unscored.wait_unscored

    def timed_out(*_args: object, **_kwargs: object) -> None:
        raise OperationalError("lock timeout")

    with monkeypatch.context() as patched:
        patched.setattr(decision_services.unscored, "wait_unscored", timed_out)
        run_last_job(failed)
    assert decision_services.unscored.wait_unscored is real_wait
    assert failed.status == "failed"
    return failed


def test_the_backstop_adopts_a_window_nothing_would_decide(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    campaign = windowed_campaign(owner, product)
    failed = _fail_with_no_window_step(owner, campaign, monkeypatch, at=day(11, 5))
    assert waiting(campaign) == []

    assert close_windows(now=BEFORE_CUTOFF) == CloseReport(adopted=1)

    (row,) = waiting(campaign)
    assert row.cutoff_at == failed.created_at + CUTOFF  # counted from receipt
    (status,) = CustomerCampaignStatus.objects.for_org(owner.org).filter(campaign=campaign)
    assert [w.pk for w in status.waiting] == [row.pk]
    assert close_windows(now=BEFORE_CUTOFF) == CloseReport()  # nothing more to adopt
    assert close_windows(now=AFTER_CUTOFF) == CloseReport(no_input=1)
    (v1,) = versions(campaign)
    assert v1.review_reason == NO_VALID_INPUT


def test_the_backstop_decides_in_one_run_a_window_past_its_cutoff(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    campaign = windowed_campaign(owner, product)
    _fail_with_no_window_step(owner, campaign, monkeypatch, at=day(11, 5))

    assert close_windows(now=AFTER_CUTOFF) == CloseReport(adopted=1, no_input=1)
    assert waiting(campaign) == []


def test_the_sweep_heals_a_guard_step_and_a_window_step_that_both_failed(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The opt-out could not be recorded (the guard step raised) and its window could
    not wait: the sweep's guard pass runs the guard again and the stop is decided, so the
    backstop has nothing left to adopt."""
    campaign = windowed_campaign(owner, product)
    optout = receive(owner, campaign, text=OPT_OUT, at=day(11, 5))

    def refused(*_args: object, **_kwargs: object) -> None:
        raise OperationalError("lock timeout")

    with monkeypatch.context() as patched:
        patched.setattr(decision_services.unscored, "_record_guarded_stop", refused)
        patched.setattr(decision_services.unscored, "wait_unscored", refused)
        decision_services.fail_scoring(optout.pk, "RuntimeError: gone")
    assert Communication.objects.get(pk=optout.pk).status == "failed" and waiting(campaign) == []

    assert close_windows(now=BEFORE_CUTOFF) == CloseReport(guard_retried=1)
    (v1,) = versions(campaign)
    assert v1.to_stop is True and waiting(campaign) == []


def test_the_backstop_leaves_what_something_decides(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A decided month, a window that waits already, a per-communication campaign, a
    scored communication and one received before the backstop's reach are left as they
    are: an empty pass reads nothing it would adopt."""
    decided = windowed_campaign(owner, product)
    decide(owner, decided, score=0.8, at=day(11, 5), phone=A)
    _fail_with_no_window_step(owner, decided, monkeypatch, at=day(11, 6), phone=A)
    already = windowed_campaign(owner, product)
    run_last_job(receive(owner, already, text=BREAKS, at=day(11, 5), phone=B))
    assert len(waiting(already)) == 1
    default = Campaign.objects.get(product=product, is_default=True)
    _fail_with_no_window_step(owner, default, monkeypatch, at=day(11, 5), phone=B)
    old = windowed_campaign(owner, product)
    _fail_with_no_window_step(
        owner, old, monkeypatch, at=day(9, 5), received=CLOCK_START - timedelta(days=40)
    )

    assert close_windows(now=BEFORE_CUTOFF) == CloseReport()
    assert waiting(decided) == [] and waiting(old) == [] and len(waiting(already)) == 1


def test_the_backstop_adopts_a_rolling_series_whose_version_is_out_of_reach(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The series' version ended months before the failed call: the window it belongs to
    has no version that decides it."""
    campaign = windowed_campaign(owner, product, "rolling_30d")
    decide(owner, campaign, score=0.8, at=day(8, 1))
    recent = windowed_campaign(owner, product, "rolling_30d")
    decide(owner, recent, score=0.8, at=day(11, 1), phone=B)
    _fail_with_no_window_step(owner, campaign, monkeypatch, at=day(11, 20))
    _fail_with_no_window_step(owner, recent, monkeypatch, at=day(11, 20), phone=B)

    assert close_windows(now=BEFORE_CUTOFF) == CloseReport(adopted=1)
    assert [w.window_end for w in waiting(campaign)] == [day(11, 20)]
    assert waiting(recent) == []


def test_the_backstop_reads_in_batches(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    campaign = windowed_campaign(owner, product)
    for i in range(5):
        _fail_with_no_window_step(
            owner, campaign, monkeypatch, at=day(11, 5), phone=f"+91 90000 3000{i}"
        )

    assert close_windows(now=BEFORE_CUTOFF, batch_size=2) == CloseReport(adopted=5)
    assert len(waiting(campaign)) == 5


# ---- the page of a communication that will not be scored -----------------------------------


def test_a_failed_communication_shows_the_review_its_window_got(
    owner: Membership, owner_client: Client, product: Product
) -> None:
    """After a `no_valid_input` cutoff the failed call's page shows its window's review,
    never "no decision yet"; while the window waits it shows the wait."""
    campaign = windowed_campaign(owner, product)
    failed = receive(owner, campaign, text=BREAKS, at=day(11, 5))
    run_last_job(failed)
    waiting_detail = communication_detail(owner.org, failed.pk)
    assert waiting_detail.decision is None and waiting_detail.waiting is not None

    close_windows(now=AFTER_CUTOFF)

    (v1,) = versions(campaign)
    detail = owner_client.get(f"/api/v1/communications/{failed.pk}").json()["data"]
    assert (detail["decision"]["id"], detail["decision"]["review_reason"]) == (
        str(v1.pk),
        NO_VALID_INPUT,
    )
    assert detail["waiting"] is None and detail["communication"]["status"] == "failed"


def test_a_pending_communication_shows_no_decision_yet(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.8, at=day(11, 5))
    queued = receive(owner, campaign, channel="email", score=0.7, at=day(11, 6))

    assert communication_detail(owner.org, queued.pk).decision is None


def test_a_verdict_on_a_review_with_no_input_records_without_an_example(
    owner: Membership, owner_client: Client, product: Product
) -> None:
    """There is no scored text to label: the verdict, its review and its audit event are
    written, and no labelled example is (ADR-0035)."""
    campaign = windowed_campaign(owner, product)
    run_last_job(receive(owner, campaign, text=BREAKS, at=day(11, 5)))
    close_windows(now=AFTER_CUTOFF)
    (v1,) = versions(campaign)
    body = {
        "kind": "decide",
        "decision_id": str(v1.pk),
        "verdict": "not_interested",
        "label": "DISENGAGED",
        "note": "",
    }

    response = owner_client.post("/api/v1/reviews", body, content_type="application/json")

    assert response.status_code == 201, response.content
    review = response.json()["data"]
    assert review["labeled_example_id"] is None
    assert review["resulting_decision"]["inputs"] == []
    assert not LabeledExample.objects.exists()
    (stored,) = Review.objects.filter(decision_id=v1.pk)
    assert AuditEvent.objects.filter(action="review.recorded", subject_id=stored.pk).exists()
    _, human = versions(campaign)
    assert (human.source, human.to_stop, human.supersedes_id) == ("review", True, v1.pk)


def test_the_backstop_reads_a_window_decided_on_a_merged_customers_series(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The version is on the merged customer's own series; the survivor's failed call is
    in the same window: decided, so left as it is."""
    campaign = windowed_campaign(owner, product)
    a = _customer(owner, A, "a@example.com")
    b = _customer(owner, B, "b@example.com")
    decide(owner, campaign, score=0.8, at=day(11, 5), phone=B)
    _merge(owner, a, b)
    assert [d.customer_id for d in versions(campaign)] == [b.pk]
    _fail_with_no_window_step(owner, campaign, monkeypatch, at=day(11, 6), phone=A)

    assert close_windows(now=BEFORE_CUTOFF) == CloseReport()

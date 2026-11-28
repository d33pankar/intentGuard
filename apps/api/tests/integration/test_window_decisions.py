"""Windowed campaigns decide over every channel of a window (ADR-0035), end to end
through the worker's scoring job: monthly and rolling windows, the fusion rules, the
merge group, and `decisions_current` v3 with one row per pair.

The scores are scripted (`support.windows`): each text says what the model gives it,
and the guards run on the real text first."""

from __future__ import annotations

import math
from datetime import timedelta
from pathlib import Path

import pytest
from django.db import connection
from django.test import Client
from django.utils import timezone

from intentguard.accounts.models import User
from intentguard.catalog.models import Campaign, Policy, Product
from intentguard.catalog.services import create_product
from intentguard.communications.models import Assessment, Communication
from intentguard.customers.models import Customer
from intentguard.dashboard.models import CustomerCampaignStatus
from intentguard.decisions.models import CurrentDecision, Decision, DecisionInput
from intentguard.decisions.selectors import current_decision_for, decision_for_communication
from intentguard.domain.fusion import MEAN_INPUTS_PER_CHANNEL
from intentguard.exports import selectors as export_selectors
from intentguard.modelregistry.services import demote
from intentguard.orgs.models import Membership
from intentguard.orgs.services import create_organization
from support.models import candidate, promoted
from support.shadow import model_cache
from support.windows import (
    BARE,
    OPT_OUT,
    day,
    decide,
    deciding_per_communication,
    receive,
    run_job,
    script_scores,
    ticking_clock,
    versions,
    windowed_campaign,
)

pytestmark = pytest.mark.django_db

PHONE = "+91 98765 47001"


@pytest.fixture(autouse=True)
def _scripted(monkeypatch: pytest.MonkeyPatch) -> None:
    script_scores(monkeypatch)
    ticking_clock(monkeypatch)  # received "now": 22 November 2026


def _outcome(decision: Decision) -> tuple[str, str | None, bool | None]:
    return (decision.status, decision.engine_resolution, decision.to_stop)


def _inputs(decision: Decision) -> list[tuple[str, float, float, str]]:
    return sorted(
        (i.channel, i.score_used, round(i.weight_used, 6), i.availability)
        for i in decision.inputs.all()
    )


def _current(owner: Membership, campaign: Campaign) -> CurrentDecision:
    (row,) = CurrentDecision.objects.for_org(owner.org).filter(campaign=campaign)
    return row


CONTINUE = ("DECIDED", "Interested", False)
STOP = ("DECIDED", "Not interested", True)
REVIEW = ("REQUIRES_REVIEW", None, None)


def test_single_call_decides_its_month(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(owner, product)
    call = decide(owner, campaign, score=0.8, at=day(11, 5))

    (v1,) = versions(campaign)
    assert _outcome(v1) == CONTINUE and v1.version == 1 and v1.supersedes_id is None
    assert (v1.window_id, v1.window_start, v1.window_end) == (
        "2026-11",
        day(11, 1, 0),
        day(12, 1, 0),
    )
    assert _inputs(v1) == [("call", 0.8, 1.0, "present")]
    assert v1.aggregate_score == 0.8 and v1.fusion == "average" and v1.missing_channels == []
    assert v1.reason.startswith("average of call at 0.80")
    assert Communication.objects.get(pk=call.pk).status == "scored"
    found = decision_for_communication(call)
    assert found is not None and found.pk == v1.pk
    assert _current(owner, campaign).pk == v1.pk


def test_call_plus_email_makes_version_2_over_both(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(owner, product)
    call = decide(owner, campaign, score=0.8, at=day(11, 5))
    email = decide(owner, campaign, channel="email", score=0.6, at=day(11, 9))

    v1, v2 = versions(campaign)
    assert (v2.version, v2.supersedes_id, v2.window_id) == (2, v1.pk, "2026-11")
    assert _inputs(v2) == [("call", 0.8, 0.5, "present"), ("email", 0.6, 0.5, "present")]
    assert v2.aggregate_score == pytest.approx(0.7) and _outcome(v2) == CONTINUE
    # Each communication names the version it produced: the newest input's.
    assert decision_for_communication(call).pk == v1.pk  # type: ignore[union-attr]
    assert decision_for_communication(email).pk == v2.pk  # type: ignore[union-attr]
    assert _current(owner, campaign).pk == v2.pk


def test_all_three_channels(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.9, at=day(11, 5))
    decide(owner, campaign, channel="email", score=0.7, at=day(11, 6))
    decide(owner, campaign, channel="form", score=0.8, at=day(11, 7))

    *_, v3 = versions(campaign)
    assert v3.version == 3 and sorted(i.channel for i in v3.inputs.all()) == [
        "call",
        "email",
        "form",
    ]
    assert v3.aggregate_score == pytest.approx(0.8) and _outcome(v3) == CONTINUE


def test_missing_email_and_feedback_are_reported_not_counted(
    owner: Membership, owner_client: Client, product: Product
) -> None:
    campaign = windowed_campaign(owner, product, expected_channels=["call", "email", "form"])
    call = decide(owner, campaign, score=0.8, at=day(11, 5))

    (v1,) = versions(campaign)
    assert v1.missing_channels == ["email", "form"] and v1.aggregate_score == 0.8
    assert _outcome(v1) == CONTINUE
    got = owner_client.get(f"/api/v1/decisions/{v1.pk}").json()["data"]
    assert got["missing_channels"] == ["email", "form"] and got["fusion"] == "average"
    assert (got["window_start"], got["window_end"]) == (
        "2026-11-01T00:00:00Z",
        "2026-12-01T00:00:00Z",
    )
    assert got["inputs"][0]["communication_id"] == str(call.pk)
    assert got["inputs"][0]["availability"] == "present"


def test_conflicting_channels_go_to_review(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.95, at=day(11, 5))
    decide(owner, campaign, channel="email", score=0.35, at=day(11, 6))

    _, v2 = versions(campaign)
    assert v2.aggregate_score == pytest.approx(0.65)  # would continue on its own
    assert _outcome(v2) == REVIEW
    assert v2.reason == "an interested and a disengaged channel in the window: review"


def test_conflicts_may_be_allowed(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(owner, product, review_on_conflict=False)
    decide(owner, campaign, score=0.95, at=day(11, 5))
    decide(owner, campaign, channel="email", score=0.35, at=day(11, 6))

    assert _outcome(versions(campaign)[-1]) == CONTINUE


def test_threshold_boundary(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(owner, product, threshold=0.625, review_low=0.4, review_high=0.625)
    decide(owner, campaign, score=0.5, at=day(11, 5))
    decide(owner, campaign, channel="email", score=0.75, at=day(11, 6))
    decide(owner, campaign, score=0.5, at=day(10, 5))  # October: its own window
    decide(owner, campaign, channel="email", score=0.74, at=day(10, 6))

    by_window = {d.window_id: d for d in versions(campaign) if d.version == 2}
    assert (
        by_window["2026-11"].aggregate_score == 0.625 and _outcome(by_window["2026-11"]) == CONTINUE
    )
    assert _outcome(by_window["2026-10"]) == REVIEW


def test_review_band(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.45, at=day(11, 5))
    decide(owner, campaign, channel="email", score=0.55, at=day(11, 6))

    _, v2 = versions(campaign)
    assert v2.aggregate_score == pytest.approx(0.5) and _outcome(v2) == REVIEW
    assert v2.reason.startswith("average of call+email at 0.50")


def test_an_opt_out_stops_the_window_and_holds_inside_it(
    owner: Membership, product: Product
) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, channel="email", score=0.95, at=day(10, 5))
    opt_out = decide(owner, campaign, text=OPT_OUT, at=day(10, 6), received=day(10, 6, 10))
    decide(owner, campaign, score=0.9, at=day(10, 7))  # a newer call, interested
    decide(owner, campaign, score=0.9, at=day(11, 2))  # November: a window of its own

    october = [d for d in versions(campaign) if d.window_id == "2026-10"]
    assert [_outcome(d) for d in october] == [CONTINUE, STOP, STOP]
    last = october[-1]
    assert last.reason == "explicit opt-out request in the window (deterministic rule)"
    kept = {i.assessment.communication_id: i.availability for i in last.inputs.all()}
    assert kept[opt_out.pk] == "opt_out"
    november = _current(owner, campaign)
    assert november.window_id == "2026-11" and november.to_stop is False


def test_a_bare_reply_leaves_its_channel_present_without_a_score(
    owner: Membership, product: Product
) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, text=BARE, at=day(11, 5))

    (v1,) = versions(campaign)
    assert _outcome(v1) == REVIEW and v1.aggregate_score == 0.5
    assert v1.reason == "no channel with a usable score in the window: review"
    assert _inputs(v1) == [("call", 0.5, 0.0, "no_signal")]


def test_weighted_fusion_reads_the_policys_weights(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(
        owner, product, fusion="weighted", channel_weights={"call": 3.0, "email": 1.0}
    )
    decide(owner, campaign, score=0.8, at=day(11, 5))
    decide(owner, campaign, channel="email", score=0.4, at=day(11, 6))

    _, v2 = versions(campaign)
    assert _inputs(v2) == [("call", 0.8, 0.75, "present"), ("email", 0.4, 0.25, "present")]
    assert v2.aggregate_score == pytest.approx(0.7) and v2.fusion == "weighted"


def test_a_rolling_window_reads_the_30_days_up_to_the_newest_event(
    owner: Membership, product: Product
) -> None:
    campaign = windowed_campaign(owner, product, "rolling_30d")
    decide(owner, campaign, score=0.9, at=day(9, 1))
    decide(owner, campaign, channel="email", score=0.7, at=day(9, 20))
    decide(owner, campaign, channel="form", score=0.2, at=day(10, 15))  # 25 days later

    v1, v2, v3 = versions(campaign)
    assert {d.window_id for d in (v1, v2, v3)} == {"rolling_30d"}
    assert (v3.window_start, v3.window_end) == (day(10, 15) - timedelta(days=30), day(10, 15))
    # The September 1 call is more than 30 days before October 15: out of the window.
    assert sorted(i.channel for i in v3.inputs.all()) == ["email", "form"]
    assert v3.supersedes_id == v2.pk and v3.aggregate_score == pytest.approx(0.45)


def test_a_communication_outside_the_rolling_window_changes_nothing(
    owner: Membership, product: Product
) -> None:
    campaign = windowed_campaign(owner, product, "rolling_30d")
    decide(owner, campaign, score=0.9, at=day(10, 15))
    old = decide(owner, campaign, channel="email", score=0.1, at=day(9, 1))  # 44 days older

    (v1,) = versions(campaign)
    scored = Communication.objects.get(pk=old.pk)
    assert scored.status == "scored" and _outcome(v1) == CONTINUE
    # Its page shows the version that covers it, its window's current one; the inputs
    # say it is not one of them.
    covering = decision_for_communication(scored)
    assert covering is not None and covering.pk == v1.pk
    assert old.pk not in {i.communication_id for i in covering.inputs.all()}


def test_a_merge_group_fuses_as_one_pair(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.9, at=day(11, 5), phone="+91 98765 47011")
    decide(owner, campaign, channel="email", score=0.1, at=day(11, 6), phone="+91 98765 47012")
    survivor = Customer.objects.get(identifiers__value_raw="+91 98765 47011")
    merged = Customer.objects.get(identifiers__value_raw="+91 98765 47012")
    assert CurrentDecision.objects.for_org(owner.org).filter(campaign=campaign).count() == 2
    Customer.objects.filter(pk=merged.pk).update(merged_into=survivor, merged_at=timezone.now())

    (row,) = CurrentDecision.objects.for_org(owner.org).filter(campaign=campaign)
    assert row.customer_id == survivor.pk  # the newest of the group's windows
    decide(owner, campaign, channel="form", score=0.7, at=day(11, 7), phone="+91 98765 47012")

    newest = versions(campaign)[-1]
    # Ingest names the merged customer's phone's survivor: the version is written on it.
    assert newest.customer_id == survivor.pk
    assert sorted(i.channel for i in newest.inputs.all()) == ["call", "email", "form"]
    assert _outcome(newest) == REVIEW  # the call and the email disagree
    # It supersedes the window's current version across the group: the email's, newest.
    assert newest.supersedes_id == row.pk
    current = current_decision_for(owner.org, survivor, campaign)
    assert current is not None and current.pk == newest.pk


def test_the_pairs_current_decision_is_its_newest_windows(
    owner: Membership, product: Product
) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.9, at=day(11, 5))
    decide(owner, campaign, score=0.1, at=day(10, 5))  # an older month, decided after

    row = _current(owner, campaign)
    assert row.window_id == "2026-11" and row.to_stop is False
    status = CustomerCampaignStatus.objects.for_org(owner.org).get(campaign=campaign)
    assert (status.decision_id, status.status) == (row.pk, "interested")


def test_a_campaign_that_starts_fusing_keeps_its_default_versions(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A campaign created windowed before 4.7 decided per communication in `default`;
    its next scored communication fuses, and the windowed version is current."""
    campaign = windowed_campaign(owner, product)
    with deciding_per_communication(monkeypatch):
        decide(owner, campaign, score=0.2, at=day(11, 5))
    decide(owner, campaign, channel="email", score=0.9, at=day(11, 6))

    default, windowed = versions(campaign)
    assert (default.window_id, windowed.window_id) == ("default", "2026-11")
    assert windowed.version == 1 and windowed.supersedes_id is None
    # Only the window's own scored communications: both, as the default one is November's.
    assert sorted(i.channel for i in windowed.inputs.all()) == ["call", "email"]
    assert _current(owner, campaign).pk == windowed.pk


def test_a_per_communication_campaign_is_unchanged_but_names_what_it_supersedes(
    owner: Membership, product: Product
) -> None:
    default = Campaign.objects.get(product=product, is_default=True)
    first = decide(owner, default, score=0.9, at=day(11, 5))
    second = decide(owner, default, channel="email", score=0.1, at=day(11, 6))

    v1, v2 = versions(default)
    assert (v1.window_id, v2.window_id) == ("default", "default")
    assert (v1.window_start, v1.window_end, v2.window_start) == (None, None, None)
    assert v2.supersedes_id == v1.pk and v1.supersedes_id is None
    assert [i.assessment.communication_id for i in v2.inputs.all()] == [second.pk]
    assert _outcome(v2) == STOP and v2.fusion is None and v2.missing_channels == []
    assert decision_for_communication(first).pk == v1.pk  # type: ignore[union-attr]


def test_a_retried_job_writes_nothing_twice(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(owner, product)
    call = receive(owner, campaign, score=0.8, at=day(11, 5))
    run_job(call)
    run_job(call)  # a duplicate delivery: already scored

    assert len(versions(campaign)) == 1
    assert DecisionInput.objects.filter(decision__campaign=campaign).count() == 1


def test_no_text_reaches_the_reason_or_the_logs(
    owner: Membership, product: Product, rendered_logs: object
) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.95, at=day(11, 5))
    decide(owner, campaign, channel="email", score=0.35, at=day(11, 6))

    lines = rendered_logs.text  # type: ignore[attr-defined]
    assert rendered_logs.named("scoring_done")  # type: ignore[attr-defined]
    for decision in versions(campaign):
        assert "offer" not in decision.reason
    assert "my answer is" not in lines and "read your offer" not in lines
    with connection.cursor() as cursor:
        cursor.execute("SELECT reason FROM decisions_decision")
        assert all("offer" not in reason for (reason,) in cursor.fetchall())


def test_a_score_of_a_model_no_longer_active_counts_for_nothing(
    owner: Membership, product: Product, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-0030: an inactive version never decides. The call was judged by a version
    demoted since; the email's window reads the email alone (no conflict with the
    call's 0.1), and the call stays an input that counts for nothing."""
    model_cache(monkeypatch, tmp_path)
    acme = promoted(owner, candidate(owner, tmp_path, name="acme-tfidf"))
    campaign = windowed_campaign(owner, product)
    call = receive(owner, campaign, score=0.1, at=day(11, 5))
    Communication.objects.filter(pk=call.pk).update(
        requested_model_version=acme, requested_model=acme.name
    )
    run_job(call)
    demote(actor=owner, model_version_id=acme.pk, reason="Replaced by a better model now.")

    decide(owner, campaign, channel="email", score=0.9, at=day(11, 6))

    newest = versions(campaign)[-1]
    assert _inputs(newest) == [("call", 0.1, 0.0, "model_inactive"), ("email", 0.9, 1.0, "present")]
    assert _outcome(newest) == CONTINUE and newest.aggregate_score == 0.9


def test_a_newer_bare_reply_leaves_its_channels_signal(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.9, at=day(11, 5))
    negative = decide(owner, campaign, channel="email", score=0.1, at=day(11, 6))
    bare = decide(owner, campaign, channel="email", text="Ok, thanks.", at=day(11, 7))

    assert Assessment.objects.get(communication=bare).insufficient_signal
    newest = versions(campaign)[-1]
    assert _inputs(newest) == [("call", 0.9, 0.5, "present"), ("email", 0.1, 0.5, "present")]
    assert negative.pk in {i.communication_id for i in newest.inputs.all()}
    assert _outcome(newest) == REVIEW  # the interested call and the disengaged email


@pytest.mark.parametrize("within", ["latest", "mean"])
def test_a_windows_inputs_stay_bounded_however_many_arrive(
    owner: Membership, product: Product, within: str
) -> None:
    """At most `MEAN_INPUTS_PER_CHANNEL` per channel under `mean`, one under `latest`,
    and one opt-out witness, however many communications and opt-outs the window holds."""
    campaign = windowed_campaign(owner, product, within_channel=within)
    for i in range(MEAN_INPUTS_PER_CHANNEL + 6):
        at = day(11, 1) + timedelta(hours=i)
        if i % 3:
            decide(owner, campaign, score=0.6 + (i % 3) / 10, at=at)
        else:
            decide(owner, campaign, text=f"{OPT_OUT} Number {i}.", at=at)

    cap = 1 if within == "latest" else MEAN_INPUTS_PER_CHANNEL
    for decision in versions(campaign):
        given = list(decision.inputs.all())
        assert len([i for i in given if i.availability != "opt_out"]) <= cap
        assert len([i for i in given if i.availability == "opt_out"]) <= 1
    assert versions(campaign)[-1].to_stop is True


def test_two_organizations_never_share_a_window(owner: Membership, product: Product) -> None:
    """The same phone, product code and month in another organization: no input,
    current row or export row crosses."""
    other_user = User.objects.create_user(email="other@example.com", password="x-correct-horse-1")
    other_org = create_organization(name="Other", slug="other", owner=other_user)
    other = Membership.objects.get(org=other_org, user=other_user)
    create_product(actor=other, code="gold-card", name="Gold Card")
    mine = windowed_campaign(owner, product)
    theirs = windowed_campaign(other, Product.objects.get(org=other_org, code="gold-card"))
    decide(owner, mine, score=0.9, at=day(11, 5))
    decide(other, theirs, text=OPT_OUT, at=day(11, 6))
    decide(owner, mine, channel="email", score=0.8, at=day(11, 7))

    (row,) = CurrentDecision.objects.for_org(owner.org).filter(campaign=mine)
    assert row.to_stop is False
    inputs = DecisionInput.objects.filter(decision__org=owner.org)
    assert not inputs.exclude(assessment__org=owner.org).exists()
    rows = export_selectors.decisions(owner.org).rows
    assert {r["campaign_id"] for r in rows} <= {
        str(c) for c in Campaign.objects.for_org(owner.org).values_list("pk", flat=True)
    }


def test_a_version_records_the_fusion_it_applied(owner: Membership, product: Product) -> None:
    """A version stored with `learned` before 4.9, with no numbers, fuses as `average`,
    and the decision says `average`, never the policy's word for it."""
    campaign = windowed_campaign(owner, product)
    current = Policy.objects.filter(campaign=campaign).latest("version")
    fields = {
        f.name: getattr(current, f.name)
        for f in Policy._meta.concrete_fields
        if f.name not in ("id", "created_at", "updated_at", "version", "fusion")
    }
    Policy.objects.create(**fields, version=current.version + 1, fusion="learned")
    decide(owner, campaign, score=0.8, at=day(11, 5))

    (decision,) = versions(campaign)
    assert (decision.fusion_method, decision.fusion) == ("average", "average")


# ---- learned fusion (slice 4.9) ----------------------------------------------------------

LEARNED = {
    "schema": 1,
    "channels": ["call", "email", "form"],
    "intercept": -4.3,
    "score": {"call": 1.0, "email": 6.0, "form": 0.5},
    "presence": {"call": 0.5, "email": 0.0, "form": 0.0},
    "fitted_by": "",
}


def _learned_score(scores: dict[str, float]) -> float:
    terms = [LEARNED["intercept"]]
    for channel in ("call", "email", "form"):
        terms.append(LEARNED["score"][channel] * scores.get(channel, 0.5))  # type: ignore[index]
        terms.append(LEARNED["presence"][channel] * (channel in scores))  # type: ignore[index]
    logit = sum(terms)  # type: ignore[arg-type]
    return 1 / (1 + math.exp(-logit))


def test_a_learned_policy_decides_through_the_worker(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(owner, product, fusion="learned", config={"learned": LEARNED})

    decide(owner, campaign, score=0.55, at=day(11, 5))
    decide(owner, campaign, channel="email", score=0.41, at=day(11, 6))
    decide(owner, campaign, channel="chat", score=0.95, at=day(11, 7))

    v1, v2, v3 = versions(campaign)
    alone = _learned_score({"call": 0.55})
    both = _learned_score({"call": 0.55, "email": 0.41})
    assert (v1.fusion_method, v1.fusion) == ("learned", "learned")
    assert v1.aggregate_score == pytest.approx(alone)
    assert _outcome(v1) == (CONTINUE if alone >= 0.6 else REVIEW if alone >= 0.4 else STOP)
    # The email pulls the learned score down past the band: a stop, where the average of
    # the two (0.48) is a review.
    assert both < 0.4 and _outcome(v2) == STOP and v2.aggregate_score == pytest.approx(both)
    assert v2.reason.startswith("learned of call+email at")
    assert _inputs(v2) == [("call", 0.55, 0.5, "present"), ("email", 0.41, 0.5, "present")]
    # A chat the numbers do not name takes no part: the inputs changed, the score did not.
    assert _inputs(v3)[1] == ("chat", 0.95, 0.0, "unweighted")
    assert v3.aggregate_score == pytest.approx(both) and _outcome(v3) == STOP
    assert _current(owner, campaign).pk == v3.pk


def test_an_opt_out_still_stops_a_learned_window(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(owner, product, fusion="learned", config={"learned": LEARNED})

    decide(owner, campaign, channel="email", score=0.95, at=day(11, 5))
    decide(owner, campaign, text=OPT_OUT, at=day(11, 6))

    *_, last = versions(campaign)
    assert _outcome(last) == STOP and last.fusion_method == "learned"
    assert last.reason.startswith("explicit opt-out")

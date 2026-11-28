"""Late data in a windowed campaign (ADR-0035): what arrives after a window was decided
makes the window's next version, which names the one it supersedes; a replay changes
nothing; and a communication for an older month decides that month without touching
the pair's current decision, which is its newest window's. From slice 4.8, evidence that
arrives after a window was decided at its cutoff makes its next version too."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from intentguard.catalog.models import Product
from intentguard.communications.models import Communication
from intentguard.communications.services import IngestRequest, ingest, read_email, with_email
from intentguard.core.errors import InvalidInputError
from intentguard.customers.services import resolve_customer
from intentguard.decisions.models import CurrentDecision, Decision
from intentguard.decisions.selectors import decision_for_communication
from intentguard.decisions.services import CloseReport, close_windows
from intentguard.orgs.models import Membership
from intentguard.reviews.selectors import in_review, queue_items
from intentguard.reviews.services import record_review
from intentguard.scoring.protocol import ScoreResult
from support.emails import SENDER, eml
from support.windows import (
    BREAKS,
    CLOCK_START,
    OPT_OUT,
    Scripted,
    day,
    decide,
    receive,
    run_job,
    run_last_job,
    said,
    script_scores,
    ticking_clock,
    versions,
    windowed_campaign,
)

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _scripted(monkeypatch: pytest.MonkeyPatch) -> None:
    script_scores(monkeypatch)
    ticking_clock(monkeypatch)  # received "now": 22 November 2026


def test_a_later_email_makes_a_new_version_that_supersedes_the_calls(
    owner: Membership, product: Product
) -> None:
    campaign = windowed_campaign(owner, product)
    call = decide(owner, campaign, score=0.8, at=day(11, 10))
    # Sent before the call, it arrives after it: the same window, a new version.
    email = decide(owner, campaign, channel="email", score=0.2, at=day(11, 3))

    v1, v2 = versions(campaign)
    assert (v2.version, v2.supersedes_id, v2.window_id) == (2, v1.pk, v1.window_id)
    assert {i.assessment.communication_id for i in v1.inputs.all()} == {call.pk}
    assert {i.assessment.communication_id for i in v2.inputs.all()} == {call.pk, email.pk}
    assert (v1.to_stop, v2.status) == (False, "REQUIRES_REVIEW")  # interested vs disengaged
    (current,) = CurrentDecision.objects.for_org(owner.org).filter(campaign=campaign)
    assert current.pk == v2.pk


def test_a_replayed_email_changes_nothing(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.8, at=day(11, 5))
    email = decide(owner, campaign, channel="email", score=0.6, at=day(11, 6), key="mail-1")
    before = [(d.pk, d.version) for d in versions(campaign)]

    # The same record again, by its key: the stored one comes back.
    again = ingest(
        actor=owner,
        request=IngestRequest(
            text=said(0.6),
            channel="email",
            campaign_id=campaign.pk,
            event_time=day(11, 6),
            phone="+91 98765 47001",
            idempotency_key="mail-1",
        ),
    )
    run_job(email)  # and its job, delivered twice

    assert not again.created and again.communication.pk == email.pk
    assert [(d.pk, d.version) for d in versions(campaign)] == before


def test_an_older_call_changes_nothing_while_its_channel_has_a_newer_one(
    owner: Membership, product: Product
) -> None:
    """Within a window a channel's score is its newest communication's: an older call
    scored later leaves the inputs, and so the version, as they were."""
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.8, at=day(11, 10))
    older = decide(owner, campaign, score=0.1, at=day(11, 2))

    (v1,) = versions(campaign)
    assert older.pk not in {i.assessment.communication_id for i in v1.inputs.all()}
    assert v1.to_stop is False
    covering = decision_for_communication(Communication.objects.get(pk=older.pk))
    assert covering is not None and covering.pk == v1.pk


def test_an_email_for_an_older_month_decides_that_month_and_leaves_the_pair_alone(
    owner: Membership, product: Product
) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.8, at=day(10, 20))
    decide(owner, campaign, score=0.9, at=day(11, 5))
    (current_before,) = CurrentDecision.objects.for_org(owner.org).filter(campaign=campaign)
    assert current_before.window_id == "2026-11"

    decide(owner, campaign, channel="email", score=0.1, at=day(10, 2))

    october = Decision.objects.filter(campaign=campaign, window_id="2026-10").order_by("version")
    assert [d.version for d in october] == [1, 2]
    assert october[1].supersedes_id == october[0].pk
    assert october[1].status == "REQUIRES_REVIEW"  # 0.8 and 0.1 disagree
    (current_after,) = CurrentDecision.objects.for_org(owner.org).filter(campaign=campaign)
    assert current_after.pk == current_before.pk and current_after.to_stop is False


@pytest.mark.parametrize("policy", ["monthly", "rolling_30d"])
def test_an_opt_out_sent_long_before_it_arrives_stops_the_pair_on_receipt(
    owner: Membership, product: Product, policy: str
) -> None:
    """An opt-out is effective on receipt (ADR-0035): dated in September (a delayed
    email, a wrong clock), received on 22 November, it decides its own window and, for
    a monthly campaign, the month it arrived in; a rolling window holds it as received
    after the window's start. Either way the pair's current decision stops now."""
    campaign = windowed_campaign(owner, product, policy)
    decide(owner, campaign, score=0.9, at=day(11, 5))
    stop = decide(owner, campaign, channel="email", text=OPT_OUT, at=day(9, 20))

    (current,) = CurrentDecision.objects.for_org(owner.org).filter(campaign=campaign)
    assert current.to_stop is True
    assert current.reason == "explicit opt-out request in the window (deterministic rule)"
    if policy == "monthly":
        assert current.window_id == "2026-11"
        windows = set(
            Decision.objects.filter(campaign=campaign).values_list("window_id", flat=True)
        )
        assert windows == {"2026-09", "2026-11"}
        november = Decision.objects.prefetch_related("inputs").get(pk=current.pk)
        assert {(i.channel, i.availability) for i in november.inputs.all()} == {
            ("call", "present"),
            ("email", "opt_out"),  # its witness by receipt, not its channel's representative
        }
    found = decision_for_communication(stop)
    assert found is not None and found.to_stop is True


def test_an_opt_out_received_in_its_own_month_holds_there_only(
    owner: Membership, product: Product
) -> None:
    """Question 16's expiry, counted from receipt: an October opt-out received in
    October does not reach November's window."""
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, text=OPT_OUT, at=day(10, 2), received=day(10, 2, 11))
    decide(owner, campaign, score=0.9, at=day(11, 5))

    (current,) = CurrentDecision.objects.for_org(owner.org).filter(campaign=campaign)
    assert (current.window_id, current.to_stop) == ("2026-11", False)


def test_an_opt_out_emailed_with_an_old_date_stops_the_pair(
    owner: Membership, product: Product
) -> None:
    """The `.eml` path: the sender writes the `Date`, which may be months old."""
    campaign = windowed_campaign(owner, product)
    resolve_customer(actor=owner, phone="+91 98765 47001", email=SENDER, full_name="Asha")
    decide(owner, campaign, score=0.9, at=day(11, 20))
    data = eml(
        "Please stop emailing me. Do not contact me again.",
        date="Tue, 20 Oct 2026 12:00:00 +0000",
        message_id="<late-opt-out@mail.example.com>",
    )
    request = with_email(
        IngestRequest(campaign_id=campaign.pk, filename="reply.eml"),
        read_email(filename="reply.eml", data=data),
    )
    run_job(ingest(actor=owner, request=request).communication)

    (current,) = CurrentDecision.objects.for_org(owner.org).filter(campaign=campaign)
    assert (current.window_id, current.to_stop) == ("2026-11", True)


@pytest.mark.parametrize(
    "fields",
    [
        {"event_time": datetime(1970, 1, 1, tzinfo=UTC)},
        {"event_time": datetime(1, 1, 1, tzinfo=UTC)},
        {"event_time": datetime(1989, 12, 31, 23, 59, tzinfo=UTC)},
        {"date_of_call": "1989-12-31"},
        {"date_of_call": "0001-01-05"},
    ],
)
def test_a_sentinel_event_time_is_refused_at_ingest(
    owner: Membership, product: Product, fields: dict[str, object]
) -> None:
    """No communication happened before 1990: a sentinel (the epoch, .NET's MinValue)
    would decide a window no one reads, an opt-out included. A fixed 422 on every
    channel; nothing is stored."""
    campaign = windowed_campaign(owner, product, "rolling_30d")
    for channel in ("call", "email"):
        with pytest.raises(InvalidInputError) as refused:
            ingest(
                actor=owner,
                request=IngestRequest(
                    text=OPT_OUT,
                    channel=channel,
                    campaign_id=campaign.pk,
                    phone="+91 98765 47009",
                    **fields,  # type: ignore[arg-type]
                ),
            )
        if "event_time" in fields:
            assert str(refused.value) == "The communication cannot be dated before 1990"
    assert not Communication.objects.filter(campaign=campaign).exists()
    accepted = receive(owner, campaign, score=0.8, at=datetime(1990, 1, 1, tzinfo=UTC))
    run_job(accepted)
    assert versions(campaign)[0].window_start is not None


def _verdict(owner: Membership, campaign: object, verdict: str = "interested") -> Decision:
    """A person decides the window's version in review."""
    (engine,) = versions(campaign)  # type: ignore[arg-type]
    review = record_review(
        actor=owner,
        kind="decide",
        decision_id=engine.pk,
        verdict=verdict,
        label="INTERESTED" if verdict == "interested" else "DISENGAGED",
        note="",
    )
    human = review.resulting_decision
    assert human is not None and human.window_id == "2026-11"
    assert (human.window_start, human.window_end) == (engine.window_start, engine.window_end)
    return human


def test_late_evidence_that_disagrees_with_a_verdict_goes_back_to_a_person(
    owner: Membership, product: Product
) -> None:
    """A person decided the window "interested"; an email since fuses to stop. The
    engine does not decide over the verdict: the version goes back to review, its new
    input marked `verdict_contested`, and the queue says why."""
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.5, at=day(11, 5))  # in the band: review
    human = _verdict(owner, campaign)

    late = decide(owner, campaign, channel="email", score=0.1, at=day(11, 6))

    newest = versions(campaign)[-1]
    assert (newest.source, newest.supersedes_id, newest.version) == ("engine", human.pk, 3)
    assert (newest.status, newest.engine_resolution, newest.to_stop) == (
        "REQUIRES_REVIEW",
        None,
        None,
    )
    assert newest.reason == "new evidence disagrees with a person's verdict in the window: review"
    reasons = {i.assessment.communication_id: i.review_reason for i in newest.inputs.all()}
    assert reasons[late.pk] == "verdict_contested" and set(reasons.values()) == {
        "",
        "verdict_contested",
    }
    [item] = queue_items(owner.org, list(in_review(owner.org)))
    assert (item.decision.pk, item.review_reason) == (newest.pk, "verdict_contested")


def test_late_evidence_that_agrees_with_a_verdict_is_the_engines(
    owner: Membership, product: Product
) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.5, at=day(11, 5))
    human = _verdict(owner, campaign)

    decide(owner, campaign, channel="email", score=0.9, at=day(11, 6))

    newest = versions(campaign)[-1]
    assert (newest.source, newest.supersedes_id, newest.to_stop) == ("engine", human.pk, False)
    assert all(i.review_reason == "" for i in newest.inputs.all())


def test_an_opt_out_stops_whatever_a_verdict_said(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.5, at=day(11, 5))
    human = _verdict(owner, campaign)

    decide(owner, campaign, channel="email", text=OPT_OUT, at=day(11, 6))

    newest = versions(campaign)[-1]
    assert (newest.source, newest.supersedes_id, newest.to_stop) == ("engine", human.pk, True)


# ---- after a cutoff (slice 4.8) ------------------------------------------------------------


def test_data_after_a_cutoff_makes_a_version_that_supersedes_the_cutoffs(
    owner: Membership, product: Product
) -> None:
    """The window waited for a second channel and was decided at its cutoff with the
    call alone; the email that arrives later is new evidence: the next version, over
    both, supersedes the cutoff's."""
    campaign = windowed_campaign(
        owner, product, min_channels=2, expected_channels=["call", "email"]
    )
    call = decide(owner, campaign, score=0.8, at=day(11, 5))
    assert close_windows(now=CLOCK_START + timedelta(hours=73)) == CloseReport(decided=1)
    (at_cutoff,) = versions(campaign)
    assert at_cutoff.missing_channels == ["email"]

    email = decide(owner, campaign, channel="email", score=0.1, at=day(11, 4))

    v1, v2 = versions(campaign)
    assert v1.pk == at_cutoff.pk
    assert (v2.version, v2.supersedes_id, v2.scored_communication_id) == (2, v1.pk, email.pk)
    assert {i.assessment.communication_id for i in v2.inputs.all()} == {call.pk, email.pk}
    assert v2.missing_channels == []
    (current,) = CurrentDecision.objects.for_org(owner.org).filter(campaign=campaign)
    assert current.pk == v2.pk


def test_a_failure_decided_at_its_cutoff_is_replaced_by_its_retry(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The window's one communication failed: at the cutoff it is a review with no
    inputs. Scored again once the cause is fixed, it supersedes that review."""
    campaign = windowed_campaign(owner, product)
    failed = receive(owner, campaign, text=BREAKS, at=day(11, 5))
    run_last_job(failed)
    assert close_windows(now=CLOCK_START + timedelta(hours=73)) == CloseReport(no_input=1)
    (empty,) = versions(campaign)

    # The model is fixed, and the call is scored again as an operator's retry would.
    monkeypatch.setattr(Scripted, "score", lambda _self, _text: ScoreResult(0.9, "fixed"))
    Communication.objects.filter(pk=failed.pk).update(status="pending", error="")
    run_job(failed)

    v1, v2 = versions(campaign)
    assert (v1.pk, v1.review_reason, v2.review_reason) == (empty.pk, "no_valid_input", "")
    assert (v2.supersedes_id, v2.to_stop) == (empty.pk, False)
    assert [i.assessment.communication_id for i in v2.inputs.all()] == [failed.pk]

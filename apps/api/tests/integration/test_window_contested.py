"""A person's verdict on a window, and the evidence after it (ADR-0035): evidence that
fuses to another outcome goes back to a person, and stays with one until a person
decides. The verdict holds the window while every version after it is a contested
review: unchanged inputs write nothing, changed inputs that still disagree write the
next contested review, and inputs that agree write the engine version that agrees. An
opt-out always stops. From the security reviewer's probes 23 and 26."""

from __future__ import annotations

import itertools

import pytest

from intentguard.catalog.models import Campaign, Product
from intentguard.communications.models import Communication
from intentguard.decisions.models import CurrentDecision, Decision
from intentguard.orgs.models import Membership
from intentguard.reviews import selectors as review_selectors
from intentguard.reviews.models import Review
from intentguard.reviews.services import record_review
from support.windows import (
    OPT_OUT,
    day,
    decide,
    receive,
    run_job,
    script_scores,
    ticking_clock,
    versions,
    windowed_campaign,
)

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _scripted(monkeypatch: pytest.MonkeyPatch) -> None:
    script_scores(monkeypatch)
    ticking_clock(monkeypatch)


def _current(owner: Membership, campaign: Campaign) -> CurrentDecision:
    (row,) = CurrentDecision.objects.for_org(owner.org).filter(campaign=campaign)
    return row


def _person(owner: Membership, campaign: Campaign, verdict: str) -> Review:
    """A person decides the pair's current version (an override when it is decided)."""
    row = _current(owner, campaign)
    kind = "decide" if row.status == "REQUIRES_REVIEW" else "override"
    return record_review(
        actor=owner,
        kind=kind,
        decision_id=row.pk,
        verdict=verdict,
        label="INTERESTED" if verdict == "interested" else "DISENGAGED",
        note="" if kind == "decide" else "The customer asked us to stop.",
    )


def _queued(owner: Membership, campaign: Campaign) -> int:
    return review_selectors.in_review(owner.org).filter(campaign=campaign).count()


def _contested(decision: Decision) -> bool:
    return decision.status == "REQUIRES_REVIEW" and any(
        i.review_reason == "verdict_contested" for i in decision.inputs.all()
    )


def _stopped_then_contested(owner: Membership, campaign: Campaign) -> Decision:
    """A person stops the pair; a positive email then contests the verdict."""
    decide(owner, campaign, score=0.5, at=day(11, 3))  # in the band: review
    _person(owner, campaign, "not_interested")
    decide(owner, campaign, channel="email", score=0.9, at=day(11, 5))
    contested = versions(campaign)[-1]
    assert _contested(contested) and _queued(owner, campaign) == 1
    return contested


@pytest.mark.parametrize(
    "noop",
    [
        {"channel": "email", "text": "Ok, thanks.", "at": day(11, 7)},  # a bare reply
        {"channel": "call", "score": 0.2, "at": day(11, 1)},  # older than the window's call
    ],
    ids=["bare-reply", "older-call"],
)
@pytest.mark.parametrize("policy", ["monthly", "rolling_30d"])
def test_a_communication_that_changes_no_input_leaves_the_contest_with_a_person(
    owner: Membership, product: Product, policy: str, noop: dict[str, object]
) -> None:
    campaign = windowed_campaign(owner, product, policy)
    contested = _stopped_then_contested(owner, campaign)

    decide(owner, campaign, **noop)

    assert versions(campaign)[-1].pk == contested.pk
    row = _current(owner, campaign)
    assert (row.pk, row.status, row.to_stop) == (contested.pk, "REQUIRES_REVIEW", None)
    assert _queued(owner, campaign) == 1


def test_disagreeing_evidence_keeps_writing_contested_reviews(
    owner: Membership, product: Product
) -> None:
    """A stop, then six positive arrivals: each changes the inputs and still disagrees
    with the stop, so each is a contested review; the queue holds the pair once."""
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.5, at=day(11, 3))
    human = _person(owner, campaign, "not_interested").resulting_decision
    assert human is not None
    for i, channel in enumerate(["email", "form", "email", "form", "email", "form"]):
        decide(owner, campaign, channel=channel, score=0.9, at=day(11, 4 + i))

    after = [d for d in versions(campaign) if d.created_at > human.created_at]
    assert len(after) == 6 and all(_contested(d) for d in after)
    assert after[0].supersedes_id == human.pk
    assert all(later.supersedes_id == earlier.pk for earlier, later in itertools.pairwise(after))
    assert _queued(owner, campaign) == 1


def test_negative_evidence_contests_a_continue_too(owner: Membership, product: Product) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.5, at=day(11, 3))
    _person(owner, campaign, "interested")
    decide(owner, campaign, channel="email", score=0.1, at=day(11, 5))
    decide(owner, campaign, channel="form", score=0.1, at=day(11, 6))

    first, second = versions(campaign)[-2:]
    assert _contested(first) and _contested(second)


def test_evidence_that_agrees_with_the_verdict_ends_the_contest(
    owner: Membership, product: Product
) -> None:
    """A stop contested by a positive email; then a disengaged call newer than both:
    the window fuses to stop, the verdict's outcome, and the engine writes it."""
    campaign = windowed_campaign(owner, product)
    _stopped_then_contested(owner, campaign)

    decide(owner, campaign, score=0.05, at=day(11, 8))
    decide(owner, campaign, channel="email", score=0.05, at=day(11, 9))

    row = _current(owner, campaign)
    assert (row.source, row.status, row.to_stop) == ("engine", "DECIDED", True)
    assert _queued(owner, campaign) == 0


@pytest.mark.parametrize("when", [day(11, 6), day(9, 2)], ids=["same-month", "backdated"])
@pytest.mark.parametrize("contest_first", [False, True])
def test_an_opt_out_stops_whatever_a_verdict_or_a_contest_says(
    owner: Membership, product: Product, when: object, contest_first: bool
) -> None:
    campaign = windowed_campaign(owner, product)
    if contest_first:
        _stopped_then_contested(owner, campaign)
    else:
        decide(owner, campaign, score=0.5, at=day(11, 3))
        _person(owner, campaign, "interested")

    decide(owner, campaign, channel="email", text=OPT_OUT, at=when)

    row = _current(owner, campaign)
    assert (row.source, row.to_stop) == ("engine", True)


def test_a_person_deciding_the_contest_holds_the_window_again(
    owner: Membership, product: Product
) -> None:
    """The person re-affirms the stop; a replayed email, an older call and a bare reply
    then add nothing, and nothing is written."""
    campaign = windowed_campaign(owner, product)
    _stopped_then_contested(owner, campaign)
    affirmed = _person(owner, campaign, "not_interested").resulting_decision
    assert affirmed is not None and affirmed.to_stop is True
    count = len(versions(campaign))

    email = Communication.objects.get(campaign=campaign, channel="email")
    replay = receive(
        owner, campaign, channel="email", score=0.9, at=day(11, 5), key=email.idempotency_key
    )
    assert replay.pk == email.pk  # the stored one comes back
    run_job(replay)
    decide(owner, campaign, score=0.2, at=day(11, 1))
    decide(owner, campaign, channel="email", text="Ok, thanks.", at=day(11, 7))

    assert len(versions(campaign)) == count
    assert _current(owner, campaign).pk == affirmed.pk and _queued(owner, campaign) == 0

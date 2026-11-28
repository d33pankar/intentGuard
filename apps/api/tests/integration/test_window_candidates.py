"""The SQL that chooses a window's candidates (`communications.selectors.
window_assessments`) equals its pure specification (ADR-0035) over generated histories:
each channel's representatives are `domain.fusion.representatives` (the usable rule,
`domain.fusion.usable`: a signal, and a guard's or an active model version's score), and
the window's one opt-out witness is the newest opt-out it holds by its event time or by
its receipt (`domain.windows.holds_receipt`). Histories mix channels, guards, a model
demoted after it scored, and receipts long after the event."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from django.db import transaction
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.selectors import current_policy
from intentguard.communications.models import Assessment, Communication
from intentguard.communications.selectors import window_assessments
from intentguard.customers.models import Customer
from intentguard.decisions.services import fusion_input_of
from intentguard.domain import fusion
from intentguard.domain.windows import Window, holds_receipt, monthly_window, rolling_window
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import demote
from intentguard.orgs.models import Membership
from support.models import candidate, promoted
from support.shadow import model_cache
from support.windows import BARE, OPT_OUT, receive, run_job, script_scores, ticking_clock
from support.windows import windowed_campaign as campaign_of

pytestmark = pytest.mark.django_db

START = datetime(2026, 8, 1, 9, tzinfo=UTC)
PHONE = "+91 98765 47801"

histories = st.lists(
    st.tuples(
        st.sampled_from(["call", "email", "form"]),
        st.integers(min_value=0, max_value=90),  # the event, days after START
        st.sampled_from(["score", "optout", "bare", "inactive"]),
        st.integers(min_value=0, max_value=70),  # its receipt, days after the event
    ),
    min_size=1,
    max_size=7,
    unique_by=lambda c: c[1],  # one event per day: no tie for "newest"
)


@pytest.fixture
def acme(owner: Membership, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModelVersion:
    """An active model of the organization, which each history demotes after scoring
    with it (the demotion rolls back with the history)."""
    script_scores(monkeypatch)
    ticking_clock(monkeypatch)
    model_cache(monkeypatch, tmp_path)
    return promoted(owner, candidate(owner, tmp_path, name="acme-tfidf"))


def _expected(window: Window, campaign_pk: uuid.UUID, within: str) -> set[tuple[str, bool]]:
    """The pure rules over every scored communication of the pair."""
    found = list(
        Assessment.objects.filter(communication__campaign_id=campaign_pk).select_related(
            "communication", "model_version"
        )
    )
    policy = current_policy(Campaign.objects.get(pk=campaign_pk))
    facts = [(a, fusion_input_of(a, policy)) for a in found]
    in_window = [(a, f) for a, f in facts if window.contains(a.communication.event_time)]
    by_channel: dict[str, list[fusion.FusionInput]] = {}
    for _, f in sorted(in_window, key=lambda pair: pair[1].event_time, reverse=True):
        by_channel.setdefault(f.channel, []).append(f)
    chosen = {
        (f.key, False)
        for found_ in by_channel.values()
        for f in fusion.representatives(found_, within)
    }
    held = [
        (a, f)
        for a, f in facts
        if f.opt_out
        and (
            window.contains(a.communication.event_time)
            or holds_receipt(window, a.communication.created_at)
        )
    ]
    if held:
        a, f = max(held, key=lambda pair: pair[1].event_time)
        witness_only = not window.contains(a.communication.event_time)
        if (f.key, False) not in chosen or witness_only:
            chosen.add((f.key, witness_only))
    return chosen


@settings(
    max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(
    history=histories,
    policy=st.sampled_from(["monthly", "rolling_30d"]),
    within=st.sampled_from(["latest", "mean"]),
)
def test_the_sql_choice_of_candidates_is_the_pure_rules(  # noqa: PLR0917
    owner: Membership,
    product: Product,
    acme: ModelVersion,
    history: list[tuple[str, int, str, int]],
    policy: str,
    within: str,
) -> None:
    with transaction.atomic():
        campaign = campaign_of(owner, product, policy, within_channel=within)
        for drawn, offset, kind, lag in history:
            at = START + timedelta(days=offset)
            text = OPT_OUT if kind == "optout" else BARE if kind == "bare" else None
            channel = "call" if text is not None else drawn  # a form carries no guard text
            sent = receive(
                owner,
                campaign,
                channel=channel,
                text=text,
                score=0.4 + (offset % 5) / 10,
                at=at,
                phone=PHONE,
                received=at + timedelta(days=lag, hours=1),
            )
            if kind == "inactive":
                Communication.objects.filter(pk=sent.pk).update(
                    requested_model_version=acme, requested_model=acme.name
                )
            run_job(sent)
        demote(actor=owner, model_version_id=acme.pk, reason="Replaced by a better model now.")
        group = [c.pk for c in Customer.objects.for_org(owner.org)]
        events = [START + timedelta(days=offset) for _, offset, _, _ in history]
        windows = (
            {monthly_window(at).id: monthly_window(at) for at in events}.values()
            if policy == "monthly"
            else [rolling_window(max(events))]
        )
        per_channel = 1 if within == "latest" else fusion.MEAN_INPUTS_PER_CHANNEL
        for window in windows:
            got = window_assessments(
                owner.org,
                group,
                campaign.pk,
                start=window.start,
                end=window.end,
                end_inclusive=window.end_inclusive,
                per_channel=per_channel,
                receipt_until=None if policy == "rolling_30d" else window.end,
                including=None,
            )
            assert {(str(c.assessment.pk), c.witness_only) for c in got} == _expected(
                window, campaign.pk, within
            ), (window.id, history)
        transaction.set_rollback(True)

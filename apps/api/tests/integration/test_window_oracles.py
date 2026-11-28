"""Oracles for windowed decisions (ADR-0035), from the code review's probes, over random
histories scored through the worker's job function:

- the pair's final decision does not depend on the order its communications arrive in;
- each window's current version equals a fresh pure fusion of what the window holds
  (its communications by event time, and the opt-outs it holds by receipt);
- `decisions_current` and `current_in_window` equal an independent reading of the rule
  over the stored versions, with merges, verdicts, `default` versions and policy
  versions mixed in.

Readiness (slice 4.8) is part of the first two: under a policy that needs two channels,
a window is decided as soon as what it holds is ready (an opt-out always is) and waits
otherwise, and once the `close_windows` sweep has decided every waiting window, the
final decision and each window's current version are what they are with one channel.

Every communication is received on the test clock, 22 November 2026, after its event."""

from __future__ import annotations

import random
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from django.db import transaction
from django.utils import timezone
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.selectors import current_policy
from intentguard.catalog.services import add_policy_version
from intentguard.core.errors import ConflictError
from intentguard.customers import selectors as customer_selectors
from intentguard.customers.models import Customer
from intentguard.customers.services import IdentityConflictError, merge_customers, resolve_customer
from intentguard.decisions import services as decision_services
from intentguard.decisions.models import CurrentDecision, Decision, PendingWindow
from intentguard.decisions.selectors import current_in_window
from intentguard.decisions.services import close_windows
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.fusion import Fused, FusionInput, FusionPolicy, fuse
from intentguard.domain.windows import monthly_window, rolling_window
from intentguard.orgs.models import Membership
from intentguard.reviews.services import record_conflict_review, record_review
from support.windows import (
    BARE,
    CLOCK_START,
    OPT_OUT,
    decide,
    deciding_per_communication,
    script_scores,
    ticking_clock,
    windowed_campaign,
)

pytestmark = pytest.mark.django_db

START = datetime(2026, 8, 1, 9, tzinfo=UTC)
AFTER_EVERY_CUTOFF = datetime(2027, 6, 1, tzinfo=UTC)  # the sweep's `now`: past them all
FAST = settings(
    max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)


@pytest.fixture(autouse=True)
def _scripted(monkeypatch: pytest.MonkeyPatch) -> None:
    script_scores(monkeypatch)
    ticking_clock(monkeypatch)


def _send(  # noqa: PLR0917 - a communication's five facts
    owner: Membership, campaign: Campaign, channel: str, at: datetime, what: object, phone: str
) -> None:
    """An opt-out or a bare reply is a call (a form cannot carry one); a score any
    channel's."""
    if what == "optout":
        decide(owner, campaign, channel="call", text=OPT_OUT, at=at, phone=phone)
    elif what == "bare":
        decide(owner, campaign, channel="call", text=BARE, at=at, phone=phone)
    else:
        decide(owner, campaign, channel=channel, score=float(what), at=at, phone=phone)  # type: ignore[arg-type]


communications = st.lists(
    st.tuples(
        st.sampled_from(["call", "email", "form"]),
        st.integers(min_value=0, max_value=80),
        st.sampled_from([0.1, 0.3, 0.5, 0.7, 0.9, "optout", "bare"]),
    ),
    min_size=1,
    max_size=6,
    unique_by=lambda c: ("call" if c[2] in ("optout", "bare") else c[0], c[1]),
)


def _signature(owner: Membership, campaign: Campaign) -> tuple[object, ...] | None:
    rows = list(CurrentDecision.objects.for_org(owner.org).filter(campaign=campaign))
    if not rows:  # every window of the pair waits
        return None
    (row,) = rows
    decision = Decision.objects.prefetch_related("inputs__assessment__communication").get(pk=row.pk)
    inputs = sorted(
        (
            i.channel,
            i.assessment.communication.event_time.isoformat(),
            i.availability,
            round(i.weight_used, 9),
        )
        for i in decision.inputs.all()
    )
    return (
        decision.window_id,
        decision.status,
        decision.engine_resolution,
        decision.to_stop,
        round(decision.aggregate_score, 9),
        inputs,
    )


@FAST
@given(
    items=communications,
    seed=st.randoms(use_true_random=False),
    policy=st.sampled_from(["monthly", "rolling_30d"]),
    within=st.sampled_from(["latest", "mean"]),
    method=st.sampled_from(["average", "weighted"]),
    min_channels=st.sampled_from([1, 2]),
)
def test_the_final_decision_does_not_depend_on_the_arrival_order(  # noqa: PLR0917
    owner: Membership,
    product: Product,
    items: list[tuple[str, int, object]],
    seed: random.Random,
    policy: str,
    within: str,
    method: str,
    min_channels: int,
) -> None:
    """A month's readiness only grows with what it holds, so which months are decided
    and which wait does not depend on the order either; a rolling series may have
    decided an earlier stretch on the way, so it is compared once the sweep has decided
    what waits."""
    with transaction.atomic():
        fusion: dict[str, object] = {
            "within_channel": within,
            "fusion": method,
            "min_channels": min_channels,
        }
        if method == "weighted":
            fusion["channel_weights"] = {"call": 2.0, "email": 1.0}
        a = windowed_campaign(owner, product, policy, **fusion)
        b = windowed_campaign(owner, product, policy, **fusion)
        shuffled = list(items)
        seed.shuffle(shuffled)
        for campaign, order in ((a, items), (b, shuffled)):
            for channel, offset, what in order:
                _send(
                    owner,
                    campaign,
                    channel,
                    START + timedelta(days=offset),
                    what,
                    "+91 98765 47301",
                )
        waiting_first = (_signature(owner, a), _waiting_ids(a))
        waiting_second = (_signature(owner, b), _waiting_ids(b))
        close_windows(now=AFTER_EVERY_CUTOFF)
        first, second = _signature(owner, a), _signature(owner, b)
        transaction.set_rollback(True)
    if policy == "monthly":
        assert waiting_first == waiting_second, (within, method, min_channels, items, shuffled)
    assert first is not None
    assert first == second, (policy, within, method, min_channels, items, shuffled)


def _waiting_ids(campaign: Campaign) -> list[str]:
    return sorted(
        PendingWindow.objects.filter(campaign=campaign).values_list("window_id", flat=True)
    )


def _ready(members: list[FusionInput], min_channels: int) -> bool:
    """The readiness rule read independently: an opt-out; with one channel needed, any
    assessment; otherwise enough channels with a usable score (a bare reply is heard,
    and counts for nothing)."""
    if any(fi.opt_out for fi in members):
        return True
    if min_channels == 1:
        return any(not fi.witness_only for fi in members)
    counted = {fi.channel for fi in members if not (fi.witness_only or fi.no_signal)}
    return len(counted) >= min_channels


def _intended(key: str, channel: str, at: datetime, what: object) -> FusionInput:
    if what == "optout":
        return FusionInput(key, "call", at, 0.1, 0.1, opt_out=True)
    if what == "bare":
        return FusionInput(key, "call", at, 0.5, 0.5, no_signal=True)
    return FusionInput(key, channel, at, float(what), float(what))  # type: ignore[arg-type]


@FAST
@given(
    items=communications,
    seed=st.randoms(use_true_random=False),
    policy=st.sampled_from(["monthly", "rolling_30d"]),
    within=st.sampled_from(["latest", "mean"]),
    min_channels=st.sampled_from([1, 2]),
)
def test_each_windows_current_version_is_a_fresh_fusion_of_what_it_holds(  # noqa: PLR0917
    owner: Membership,
    product: Product,
    items: list[tuple[str, int, object]],
    seed: random.Random,
    policy: str,
    within: str,
    min_channels: int,
) -> None:
    """A window whose contents are ready is their fresh fusion at once; one that is not
    waits (a month with no version; a rolling series on its last version or none) and
    is their fresh fusion once the sweep decides it."""
    made = [
        (
            START + timedelta(days=offset),
            channel,
            what,
            _intended(f"k{i:03d}", channel, START + timedelta(days=offset), what),
        )
        for i, (channel, offset, what) in enumerate(items)
    ]
    with transaction.atomic():
        campaign = windowed_campaign(
            owner, product, policy, within_channel=within, min_channels=min_channels
        )
        order = list(made)
        seed.shuffle(order)
        for at, channel, what, _ in order:
            _send(owner, campaign, channel, at, what, "+91 98765 47601")
        expected: dict[str, list[FusionInput]] = {}
        if policy == "monthly":
            for at, _, _, given_input in made:
                expected.setdefault(monthly_window(at).id, []).append(given_input)
            # Every opt-out arrived on 22 November: that month holds them all by receipt.
            received = [fi for *_, fi in made if fi.opt_out]
            if received:
                expected[monthly_window(CLOCK_START).id] = [
                    FusionInput(
                        fi.key,
                        fi.channel,
                        fi.event_time,
                        fi.score,
                        fi.score_used,
                        opt_out=True,
                        witness_only=True,
                    )
                    for fi in received
                ]
        else:
            window = rolling_window(max(at for at, *_ in made))
            # A rolling window holds each opt-out received after its start: all of them.
            expected["rolling_30d"] = [
                fi
                if window.contains(at)
                else FusionInput(
                    fi.key,
                    fi.channel,
                    fi.event_time,
                    fi.score,
                    fi.score_used,
                    opt_out=True,
                    witness_only=True,
                )
                for at, _, _, fi in made
                if window.contains(at) or fi.opt_out
            ]
        group = list(Customer.objects.for_org(owner.org).values_list("pk", flat=True))
        fusion_policy = FusionPolicy(params=PolicyParams(), within_channel=within)
        waits = set(
            PendingWindow.objects.filter(campaign=campaign).values_list("window_id", flat=True)
        )
        for window_id, members in expected.items():
            got = current_in_window(owner.org, group, campaign.pk, window_id)
            if _ready(members, min_channels):
                _assert_fresh(got, fuse(members, fusion_policy), (window_id, made, order))
                assert window_id not in waits, (window_id, made, order)
            elif policy == "monthly":
                assert got is None and window_id in waits, (window_id, made, order)
        close_windows(now=AFTER_EVERY_CUTOFF)
        assert not PendingWindow.objects.filter(campaign=campaign).exists()
        for window_id, members in expected.items():
            got = current_in_window(owner.org, group, campaign.pk, window_id)
            _assert_fresh(got, fuse(members, fusion_policy), (window_id, made, order))
        transaction.set_rollback(True)


def _assert_fresh(got: Decision | None, fused: Fused, context: object) -> None:
    assert got is not None, context
    decision = fused.decision
    assert (got.status, got.engine_resolution, got.to_stop) == (
        decision.status,
        decision.engine_resolution,
        decision.to_stop,
    ), context
    assert got.aggregate_score == pytest.approx(fused.aggregate_score, abs=1e-9)


steps = st.lists(
    st.one_of(
        st.tuples(
            st.just("comm"),
            st.integers(0, 2),
            st.sampled_from(["call", "email", "form"]),
            st.integers(0, 80),
            st.sampled_from([0.1, 0.5, 0.9, "optout", "bare"]),
            st.booleans(),
        ),
        st.tuples(st.just("merge"), st.integers(0, 2), st.integers(0, 2)),
        st.tuples(st.just("verdict")),
        st.tuples(st.just("policy")),
    ),
    min_size=3,
    max_size=16,
)


def _oracle(
    campaign: Campaign,
) -> tuple[dict[tuple[uuid.UUID, str], Decision], dict[uuid.UUID, Decision]]:
    """The documented rule over the stored versions, in Python: each series' highest
    version; each window's newest across the merge group; each pair's window ranked by
    `window_end` (a month), `created_at` (`default`) or the later of the two (rolling),
    then the newest."""
    effective = {c.pk: (c.merged_into_id or c.pk) for c in Customer.objects.all()}
    series: dict[tuple[uuid.UUID, str], Decision] = {}
    for d in Decision.objects.filter(campaign=campaign):
        key = (d.customer_id, d.window_id)
        if key not in series or d.version > series[key].version:
            series[key] = d
    per_window: dict[tuple[uuid.UUID, str], Decision] = {}
    for (customer, window_id), d in series.items():
        key = (effective[customer], window_id)
        held = per_window.get(key)
        if held is None or (d.created_at, d.version, d.pk) > (
            held.created_at,
            held.version,
            held.pk,
        ):
            per_window[key] = d

    def rank(d: Decision) -> tuple[datetime, datetime, int, uuid.UUID]:
        # A rolling window ends at an event, which trails the clock: the later of the two.
        if d.window_id == "rolling_30d" and d.window_end is not None:
            moment = max(d.window_end, d.created_at)
        else:
            moment = d.window_end or d.created_at
        return (moment, d.created_at, d.version, d.pk)

    per_pair: dict[uuid.UUID, Decision] = {}
    for (pair, _), d in per_window.items():
        if pair not in per_pair or rank(d) > rank(per_pair[pair]):
            per_pair[pair] = d
    return per_window, per_pair


@FAST
@given(history=steps, policy=st.sampled_from(["monthly", "rolling_30d"]))
def test_the_views_and_the_selector_match_an_independent_reading(
    owner: Membership,
    product: Product,
    monkeypatch: pytest.MonkeyPatch,
    history: list[tuple[object, ...]],
    policy: str,
) -> None:
    phones = [f"+91 98765 4750{i}" for i in range(3)]
    with transaction.atomic():
        campaign = windowed_campaign(owner, product, policy)
        for kind, *args in history:
            if kind == "comm":
                index, channel, offset, what, per_communication = args
                at = START + timedelta(days=int(str(offset)), hours=int(str(index)))
                phone = phones[int(str(index))]
                if per_communication:  # a campaign that decided per communication before 4.7
                    with deciding_per_communication(monkeypatch):
                        _send(owner, campaign, str(channel), at, what, phone)
                else:
                    _send(owner, campaign, str(channel), at, what, phone)
            elif kind == "merge":
                a, b = (
                    Customer.objects.filter(identifiers__value_raw=phones[int(str(i))]).first()
                    for i in args
                )
                if a and b and a.pk != b.pk and not (a.merged_into_id or b.merged_into_id):
                    Customer.objects.filter(merged_into_id=b.pk).update(
                        merged_into=a, merged_at=timezone.now()
                    )
                    Customer.objects.filter(pk=b.pk).update(merged_into=a, merged_at=timezone.now())
            elif kind == "verdict":
                in_review = CurrentDecision.objects.for_org(owner.org).filter(
                    campaign=campaign, status="REQUIRES_REVIEW"
                )
                for row in in_review[:1]:
                    record_review(
                        actor=owner,
                        kind="decide",
                        decision_id=row.pk,
                        verdict="interested",
                        label="INTERESTED",
                        note="",
                    )
            else:
                add_policy_version(campaign=campaign, created_by=owner.user)
        per_window, per_pair = _oracle(campaign)
        view = {
            r.customer_id: r
            for r in CurrentDecision.objects.for_org(owner.org).filter(campaign=campaign)
        }
        assert set(view) == set(per_pair), history
        assert all(view[pair].pk == d.pk for pair, d in per_pair.items()), history
        for (pair, window_id), d in per_window.items():
            group = [c.pk for c in Customer.objects.all() if (c.merged_into_id or c.pk) == pair]
            got = current_in_window(owner.org, group, campaign.pk, window_id)
            assert got is not None and got.pk == d.pk, (window_id, history)
        transaction.set_rollback(True)


class _Clock:
    """A clock the history moves forward (receipts fall in later months), a millisecond
    at every read."""

    def __init__(self) -> None:
        self.at = datetime(2026, 11, 1, 8, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.at += timedelta(milliseconds=1)
        return self.at


fixpoint_steps = st.lists(
    st.one_of(
        st.tuples(
            st.just("comm"),
            st.integers(0, 2),
            st.sampled_from(["call", "email"]),
            st.integers(0, 75),
            st.sampled_from([0.1, 0.5, 0.9, "optout", "bare"]),
        ),
        st.tuples(st.just("tick"), st.integers(0, 28)),
        st.tuples(st.just("merge"), st.integers(0, 2), st.integers(0, 2)),
        st.tuples(st.just("verdict")),
    ),
    min_size=4,
    max_size=12,
)


def _effective(phone: str) -> Customer:
    customer = Customer.objects.get(identifiers__value_raw=phone)
    return Customer.objects.get(pk=customer.merged_into_id) if customer.merged_into_id else customer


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


def _would_change(owner: Membership, campaign: Campaign) -> list[tuple[str, str]]:
    """Every window of every pair fused again by inputs alone (the merge's own rule), in
    a savepoint: a window that would change is one a scoring job or a merge missed."""
    policy = current_policy(campaign)
    misses = []
    for effective in {c.merged_into_id or c.pk for c in Customer.objects.for_org(owner.org)}:
        group = customer_selectors.merge_group_ids(Customer.objects.get(pk=effective))
        held = (
            Decision.objects.filter(customer_id__in=group, campaign=campaign)
            .exclude(window_id="default")
            .values_list("window_id", flat=True)
        )
        # A waiting window that is ready is one a job missed too (slice 4.8).
        waits = PendingWindow.objects.filter(customer_id=effective, campaign=campaign)
        for window_id in sorted({*held, *waits.values_list("window_id", flat=True)}):
            window = decision_services._series_window(owner.org_id, group, campaign, window_id)
            if window is None:
                continue
            with transaction.atomic():
                written = decision_services.decide_window(
                    owner.org_id,
                    group,
                    campaign.pk,
                    window,
                    policy,
                    writer=effective,
                    inputs_only=True,
                )
                transaction.set_rollback(True)
            if written is not None:
                misses.append((str(effective), window_id))
    return misses


@FAST
@given(
    history=fixpoint_steps,
    policy=st.sampled_from(["monthly", "rolling_30d"]),
    within=st.sampled_from(["latest", "mean"]),
    min_channels=st.sampled_from([1, 2]),
)
def test_every_step_leaves_every_window_a_fixpoint(  # noqa: PLR0917
    owner: Membership,
    product: Product,
    monkeypatch: pytest.MonkeyPatch,
    history: list[tuple[object, ...]],
    policy: str,
    within: str,
    min_channels: int,
) -> None:
    """Communications dated anywhere (opt-outs and bare replies among them), clock ticks
    (receipts in later months), real merges (`merge_customers`, chains included) and
    verdicts: after each step no window would change if fused again."""
    clock = _Clock()
    monkeypatch.setattr(timezone, "now", clock)
    with transaction.atomic():
        campaign = windowed_campaign(
            owner, product, policy, within_channel=within, min_channels=min_channels
        )
        phones = []
        for i in range(3):
            customer = resolve_customer(
                actor=owner, phone=f"+91 93000 0000{i}", email=f"fx{i}@example.com", full_name="F"
            ).customer
            phones.append(customer.identifiers.get(kind="phone").value_raw)
        done: list[tuple[object, ...]] = []
        for kind, *args in history:
            done.append((kind, *args))
            if kind == "tick":
                clock.at += timedelta(days=int(str(args[0])))
            elif kind == "comm":
                index, channel, back, what = args
                at = clock.at - timedelta(days=int(str(back)), minutes=int(str(index)) + 1)
                phone = phones[int(str(index))]
                if what == "bare":
                    text = BARE if channel == "call" else "Ok, thanks."
                    decide(owner, campaign, channel=str(channel), text=text, at=at, phone=phone)
                elif what == "optout":
                    decide(owner, campaign, channel=str(channel), text=OPT_OUT, at=at, phone=phone)
                else:
                    decide(
                        owner,
                        campaign,
                        channel=str(channel),
                        score=float(str(what)),
                        at=at,
                        phone=phone,
                    )
            elif kind == "merge":
                a, b = (_effective(phones[int(str(i))]) for i in args)
                if a.pk != b.pk:
                    _merge(owner, a, b)
            else:
                in_review = CurrentDecision.objects.for_org(owner.org).filter(
                    campaign=campaign, status="REQUIRES_REVIEW"
                )
                for row in in_review[:1]:
                    try:
                        with transaction.atomic():
                            record_review(
                                actor=owner,
                                kind="decide",
                                decision_id=row.pk,
                                verdict="interested",
                                label="INTERESTED",
                                note="",
                            )
                    except ConflictError:
                        pass
            missed = _would_change(owner, campaign)
            assert not missed, (policy, within, done, missed)
        transaction.set_rollback(True)

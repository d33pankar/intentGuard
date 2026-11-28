"""The lock order of the writers of a waiting window (ADR-0035, slice 4.8), on two
connections.

The pending state is a `decisions_pendingwindow` row keyed by the effective customer and
written only under that customer's lock, never a flag on the window's communications: a
writer holding the customer never updates another communication's row. So every writer
keeps the scoring job's order (its communication, the version's fair queue and row,
then the effective customer): two jobs of one pair, a job and the `close_windows` sweep,
the sweep and a merge, and a recompute and a job take turns on the customer row, never
deadlock, and the second reads what the first committed. The sweep locks no
communication at all."""

from __future__ import annotations

import time
import uuid
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from django.db import OperationalError, transaction
from procrastinate.jobs import Job

from intentguard.catalog.models import Product
from intentguard.catalog.services import add_policy_version
from intentguard.communications import services as communication_services
from intentguard.communications.models import Assessment, Communication
from intentguard.core.db import sqlstate
from intentguard.core.errors import ConflictError
from intentguard.customers import services as customer_services
from intentguard.customers.models import Customer
from intentguard.customers.services import IdentityConflictError, merge_customers, resolve_customer
from intentguard.decisions import services as decision_services
from intentguard.decisions.models import Decision, PendingWindow
from intentguard.decisions.services import (
    CloseReport,
    DecisionSupersededError,
    close_windows,
    process_communication,
    recompute,
    retry_guard,
)
from intentguard.decisions.services import pending as pending_services
from intentguard.modelregistry.services import demote, sync_registry
from intentguard.orgs.models import Membership
from intentguard.reviews.services import record_conflict_review
from intentguard.scoring import artifacts, registry
from intentguard.worker import tasks
from support.models import candidate, promoted
from support.windows import (
    OPT_OUT,
    day,
    decide,
    receive,
    script_scores,
    versions,
    waiting,
    windowed_campaign,
)

if TYPE_CHECKING:
    from conftest import Race

pytestmark = pytest.mark.django_db(transaction=True)

LOCK_NOT_AVAILABLE = "55P03"
RACE_BUDGET_SECONDS = 5.0  # a circle would wait for `deadlock_timeout`, then fail one
FAR = timedelta(days=60)  # a sweep's `now` past every cutoff the test makes


@pytest.fixture(autouse=True)
def _scripted(monkeypatch: pytest.MonkeyPatch) -> None:
    script_scores(monkeypatch)


def _hold_after_the_customer_lock(monkeypatch: pytest.MonkeyPatch, race: Race) -> None:
    """Hold each writer as it starts deciding a window: after its customer lock, before
    it reads the window or writes anything."""
    real = decision_services.decide_window

    def held(*args: object, **kwargs: object) -> object:
        race.hold()
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(decision_services, "decide_window", held)


def _probe(model: type[Customer] | type[Communication] | type[PendingWindow], pk: uuid.UUID) -> str:
    """Whether another connection can lock the row FOR UPDATE now."""
    try:
        with transaction.atomic():
            model.objects.select_for_update(nowait=True).get(pk=pk)
    except OperationalError as exc:
        assert sqlstate(exc) == LOCK_NOT_AVAILABLE
        return "locked"
    return "free"


def _sweep() -> CloseReport:
    return close_windows(now=day(11, 22) + FAR)


def test_two_jobs_of_a_waiting_pair_take_turns_and_the_second_decides(
    owner: Membership, product: Product, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first job finds one channel and waits (it writes the pending row); the second
    waited for the customer, then reads the first's assessment and row: two channels, so
    it decides and the window stops waiting. Neither touched the other's communication."""
    campaign = windowed_campaign(owner, product, min_channels=2)
    call = receive(owner, campaign, score=0.8, at=day(11, 5))
    email = receive(owner, campaign, channel="email", score=0.7, at=day(11, 6))
    _hold_after_the_customer_lock(monkeypatch, race)

    outcomes = race.run(
        lambda: process_communication(call.pk),
        lambda: process_communication(email.pk),
        in_turn=True,
    )

    assert race.lock_waits == 1
    assert all(getattr(o, "status", None) == "scored" for o in outcomes), outcomes
    assert getattr(outcomes[0], "decision", True) is None  # the call's job waited
    (v1,) = versions(campaign)
    assert {i.assessment.communication_id for i in v1.inputs.all()} == {call.pk, email.pk}
    assert waiting(campaign) == []


@pytest.mark.parametrize("first", ["sweep", "job"])
def test_a_job_and_the_sweep_take_turns(
    owner: Membership,
    product: Product,
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
    first: str,
) -> None:
    """The sweep first: it decides the call alone at the cutoff, and the email's job,
    which waited for the customer, makes the next version (late data). The job first: it
    decides with both channels, and the sweep, which waited, finds the window decided."""
    campaign = windowed_campaign(owner, product, min_channels=2)
    call = decide(owner, campaign, score=0.8, at=day(11, 5))
    email = receive(owner, campaign, channel="email", score=0.7, at=day(11, 6))
    _hold_after_the_customer_lock(monkeypatch, race)

    calls = [_sweep, lambda: process_communication(email.pk)]
    if first == "job":
        calls.reverse()
    outcomes = race.run(*calls, in_turn=True)

    assert race.lock_waits == 1
    assert all(not isinstance(o, BaseException) for o in outcomes), outcomes
    found = versions(campaign)
    if first == "sweep":
        v1, v2 = found
        assert [i.assessment.communication_id for i in v1.inputs.all()] == [call.pk]
        assert (v2.supersedes_id, v2.inputs.count()) == (v1.pk, 2)
        assert outcomes[0] == CloseReport(decided=1)
    else:
        (v1,) = found
        assert v1.inputs.count() == 2
        assert outcomes[1] == CloseReport(skipped=1)
    assert waiting(campaign) == []


def test_the_sweep_holds_the_customer_and_no_communication(
    owner: Membership, product: Product, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    campaign = windowed_campaign(owner, product, min_channels=2)
    call = decide(owner, campaign, score=0.8, at=day(11, 5))
    customer = Communication.objects.get(pk=call.pk).customer_id
    _hold_after_the_customer_lock(monkeypatch, race)

    report, customer_row, call_row = race.run(
        _sweep,
        lambda: _probe(Customer, customer),
        lambda: _probe(Communication, call.pk),
        in_turn=True,
    )

    assert report == CloseReport(decided=1)
    assert (customer_row, call_row) == ("locked", "free")


def _conflict_for(owner: Membership, survivor: Customer, merged: Customer) -> uuid.UUID:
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
    return conflict.pk


@pytest.mark.parametrize("first", ["merge", "sweep"])
def test_the_sweep_and_a_merge_take_turns(
    owner: Membership,
    product: Product,
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
    first: str,
) -> None:
    """B's window waits past its cutoff. The merge holds both customers (in primary-key
    order) while it moves B's pending row to A and fuses again; the sweep holds nothing
    before B's customer row. Whichever goes first, the other waits once, both finish,
    and the window is decided once, on the effective customer of its time."""
    campaign = windowed_campaign(owner, product, min_channels=2)
    survivor = resolve_customer(
        actor=owner, phone="+91 90000 30001", email="a@example.com", full_name="A"
    ).customer
    merged = resolve_customer(
        actor=owner, phone="+91 90000 30002", email="b@example.com", full_name="B"
    ).customer
    decide(owner, campaign, score=0.8, at=day(11, 5), phone="+91 90000 30002")
    conflict_id = _conflict_for(owner, survivor, merged)
    receivers = list(customer_services._merge_receiver)
    real = decision_services.decide_window

    def hold_then_fuse(
        org_id: uuid.UUID, customer: Customer, merged_ids: list[uuid.UUID]
    ) -> list[uuid.UUID]:
        race.hold()
        return [pk for receiver in receivers for pk in receiver(org_id, customer, merged_ids)]

    def sweep_held(*args: object, **kwargs: object) -> object:
        if kwargs.get("force"):
            race.hold()
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(customer_services, "_merge_receiver", [hold_then_fuse])
    monkeypatch.setattr(decision_services, "decide_window", sweep_held)

    def do_merge() -> object:
        member = Membership.objects.select_related("org", "user").get(pk=owner.pk)
        return merge_customers(
            actor=member, survivor_mid=survivor.mid, merged_mid=merged.mid, conflict_id=conflict_id
        )

    calls = [do_merge, _sweep]
    if first == "sweep":
        calls.reverse()
    outcomes = race.run(*calls, in_turn=True)

    assert all(not isinstance(o, BaseException) for o in outcomes), outcomes
    assert race.lock_waits == 1
    (v1,) = versions(campaign)
    assert v1.customer_id == (survivor.pk if first == "merge" else merged.pk)
    assert waiting(campaign) == []


@pytest.mark.parametrize("first", ["recompute", "job"])
def test_a_recompute_and_a_job_take_turns(
    owner: Membership,
    product: Product,
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
    first: str,
) -> None:
    """The recompute holds the policy's model before the customer, as a job holds its
    version: neither waits for what the other holds after. The recompute first: its
    version, then the job's on top. The job first: its version supersedes the one the
    recompute was asked for, which is refused."""
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.65, at=day(11, 5))
    (v1,) = versions(campaign)
    add_policy_version(campaign=campaign, created_by=owner.user, threshold=0.7, review_high=0.8)
    email = receive(owner, campaign, channel="email", score=0.9, at=day(11, 6))
    _hold_after_the_customer_lock(monkeypatch, race)

    def do_recompute() -> Decision:
        member = Membership.objects.select_related("org", "user").get(pk=owner.pk)
        return recompute(
            member, Decision.objects.select_related("customer", "campaign").get(pk=v1.pk)
        )

    calls = [do_recompute, lambda: process_communication(email.pk)]
    if first == "job":
        calls.reverse()
    outcomes = race.run(*calls, in_turn=True)

    assert race.lock_waits == 1
    found = versions(campaign)
    if first == "recompute":
        assert all(not isinstance(o, BaseException) for o in outcomes), outcomes
        _, v2, v3 = found
        assert (v2.supersedes_id, v2.scored_communication_id) == (v1.pk, None)
        assert (v3.supersedes_id, v3.scored_communication_id) == (v2.pk, email.pk)
    else:
        assert isinstance(outcomes[1], DecisionSupersededError), outcomes
        _, v2 = found
        assert (v2.supersedes_id, v2.scored_communication_id) == (v1.pk, email.pk)


def test_a_job_that_ends_a_wait_holds_no_other_communication_of_the_window(
    owner: Membership, product: Product, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The trap a `decision_pending` flag would set: clearing it on the call's row would
    update another communication under the customer's lock, and two jobs of the pair,
    each holding its own communication, would deadlock. Held right after it ends the
    window's wait, the email's job holds its own communication, the customer and the
    pending row it deleted, and the call's row stays free."""
    campaign = windowed_campaign(owner, product, min_channels=2)
    call = decide(owner, campaign, score=0.8, at=day(11, 5))
    email = receive(owner, campaign, channel="email", score=0.7, at=day(11, 6))
    (row,) = waiting(campaign)
    customer = Communication.objects.get(pk=call.pk).customer_id
    real = pending_services.stop_waiting

    def stop_then_hold(*args: object, **kwargs: object) -> None:
        real(*args, **kwargs)  # type: ignore[arg-type]
        race.hold()

    monkeypatch.setattr(pending_services, "stop_waiting", stop_then_hold)

    scored, customer_row, call_row, email_row, pending_row = race.run(
        lambda: process_communication(email.pk),
        lambda: _probe(Customer, customer),
        lambda: _probe(Communication, call.pk),
        lambda: _probe(Communication, email.pk),
        lambda: _probe(PendingWindow, row.pk),
        in_turn=True,
    )

    assert getattr(scored, "status", None) == "scored", scored
    assert (customer_row, call_row, email_row, pending_row) == (
        "locked",
        "free",
        "locked",
        "locked",
    )
    assert waiting(campaign) == [] and len(versions(campaign)) == 1


def test_the_sweep_never_decides_again_a_window_a_job_decided_while_it_waited(
    owner: Membership, product: Product, race: Race, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The email's job read policy 2 and decides the window with both channels; policy 3
    arrives; the sweep, which read the due row and policy 3, waits for the customer. Under
    the lock the row is gone: the sweep writes nothing (it would otherwise decide the
    window again under policy 3, a recompute nobody asked for)."""
    campaign = windowed_campaign(owner, product, min_channels=2)
    decide(owner, campaign, score=0.8, at=day(11, 5))
    email = receive(owner, campaign, channel="email", score=0.7, at=day(11, 6))
    _hold_after_the_customer_lock(monkeypatch, race)

    def new_policy() -> object:
        return add_policy_version(
            campaign=campaign, created_by=None, min_channels=2, threshold=0.55, review_high=0.9
        )

    outcomes = race.run(lambda: process_communication(email.pk), new_policy, _sweep, in_turn=True)

    assert all(not isinstance(o, BaseException) for o in outcomes), outcomes
    assert outcomes[2] == CloseReport(skipped=1)
    (v1,) = versions(campaign)
    assert v1.policy.version == 2 and v1.inputs.count() == 2


@pytest.mark.parametrize("first", ["recovery", "job"])
def test_the_stalled_recovery_and_a_live_job_of_the_pair_take_turns(
    owner: Membership,
    product: Product,
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
    first: str,
) -> None:
    """The recovery gives up an opt-out's job and records the opt-out by its guard (the
    communication's row, then the customer; no version held), while a live job of the
    same pair scores an email (its row, its version, then the customer). Whichever goes
    first, the other waits once on the customer, both finish, and the pair stops."""
    campaign = windowed_campaign(owner, product)
    stuck = receive(owner, campaign, text=OPT_OUT, at=day(11, 5))
    live = receive(owner, campaign, channel="email", score=0.9, at=day(11, 6))
    _hold_after_the_customer_lock(monkeypatch, race)
    given_up = Job(
        id=1,
        queue="scoring",
        lock=None,
        queueing_lock=None,
        task_name="score_communication",
        task_kwargs={"communication_id": str(stuck.pk)},
        attempts=tasks.MAX_RETRIES,
    )

    calls = [lambda: tasks.settle_abandoned(given_up), lambda: process_communication(live.pk)]
    if first == "job":
        calls.reverse()
    outcomes = race.run(*calls, in_turn=True)

    assert race.lock_waits == 1
    assert all(not isinstance(o, BaseException) for o in outcomes), outcomes
    assert Communication.objects.get(pk=stuck.pk).status == "scored"
    newest = versions(campaign)[-1]
    assert newest.to_stop is True
    assert {i.assessment.communication_id for i in newest.inputs.all()} == {stuck.pk, live.pk}


@pytest.mark.usefixtures("clean_queue")
def test_the_sweep_a_queued_demotion_and_a_job_never_wait_in_a_circle(
    owner: Membership,
    product: Product,
    tmp_path: Path,
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The sweep holds the policy's model (shared) and the customer; a demotion of that
    model queues for its exclusive turn behind it; a job of the same pair, scored by that
    model, holds its communication and queues for the model's shared turn behind the
    demotion (the queue is fair). Nothing waits for what another holds after it: the
    sweep decides, the demotion is refused (the campaign's policy names the model), and
    the job decides the next version."""
    monkeypatch.setattr(artifacts, "_cache_dir", tmp_path / "model-cache")
    registry.forget_bundle_scorers()
    sync_registry()
    model = promoted(owner, candidate(owner, tmp_path))
    campaign = windowed_campaign(owner, product, min_channels=2, model_version_id=model.pk)
    decide(owner, campaign, score=0.8, at=day(11, 5))
    email = receive(owner, campaign, channel="email", score=0.7, at=day(11, 6))
    assert Communication.objects.get(pk=email.pk).requested_model_version_id == model.pk
    _hold_after_the_customer_lock(monkeypatch, race)
    started = time.monotonic()

    def do_demote() -> object:
        member = Membership.objects.select_related("org", "user").get(pk=owner.pk)
        return demote(actor=member, model_version_id=model.pk, reason="Rolled back for a test.")

    swept, demoted, scored = race.run(
        _sweep, do_demote, lambda: process_communication(email.pk), in_turn=True
    )

    assert time.monotonic() - started < RACE_BUDGET_SECONDS
    assert race.lock_waits == 2  # the demotion, then the job behind it
    assert swept == CloseReport(decided=1)
    assert isinstance(demoted, ConflictError) and demoted.code == "model_in_use"
    assert getattr(scored, "status", None) == "scored", scored
    v1, v2 = versions(campaign)
    assert (v1.inputs.count(), v2.inputs.count(), v2.supersedes_id) == (1, 2, v1.pk)


@pytest.mark.parametrize("first", ["retry", "job"])
def test_the_guard_retry_and_a_live_job_of_the_communication_never_decide_twice(
    owner: Membership,
    product: Product,
    race: Race,
    monkeypatch: pytest.MonkeyPatch,
    first: str,
) -> None:
    """An unguarded opt-out whose scoring job runs again (a second delivery) while the
    sweep's guard pass retries it. Both take its row first: the retry with `SKIP LOCKED`,
    so with the job first it leaves the row to the job and waits for nothing; with the
    retry first the job waits for the row, then finds it scored. One assessment, one
    stop."""
    campaign = windowed_campaign(owner, product)
    optout = receive(owner, campaign, text=OPT_OUT, at=day(11, 5))

    def transient(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("transient")

    with monkeypatch.context() as patched:
        patched.setattr(communication_services, "record_assessment", transient)
        decision_services.fail_scoring(optout.pk, "RuntimeError: gone")
    _hold_after_the_customer_lock(monkeypatch, race)

    calls = [lambda: retry_guard(optout.pk), lambda: process_communication(optout.pk)]
    if first == "job":
        calls.reverse()
    outcomes = race.run(*calls, in_turn=True)

    assert all(not isinstance(o, BaseException) for o in outcomes), outcomes
    retried = outcomes[0] if first == "retry" else outcomes[1]
    scored = outcomes[1] if first == "retry" else outcomes[0]
    if first == "retry":
        assert race.lock_waits == 1  # the job waited for the row
        assert (retried, getattr(scored, "status", None)) == ("stopped", "already_scored")
    else:
        assert (retried, getattr(scored, "status", None)) == ("skipped", "scored")
    assert Assessment.objects.filter(communication_id=optout.pk).count() == 1
    (v1,) = versions(campaign)
    assert v1.to_stop is True
    assert Communication.objects.get(pk=optout.pk).status == "scored"

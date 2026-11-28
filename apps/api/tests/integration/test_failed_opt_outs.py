"""A stop is never lost to a failure (ADR-0035, slice 4.8, fix round 1): a communication
whose scoring fails for good (the job's last run, or the stalled recovery giving it up)
still meets the opt-out guard over its stored text. The rule is deterministic and needs
no model, so an opt-out is recorded (its assessment, its decision, `scored`) instead of
`failed`, in a per-communication campaign and in a windowed one, decided or waiting.
Anything else settles `failed` as before; a purged text, or a guard step that raises,
settles `failed` and is logged by ids and type."""

from __future__ import annotations

import contextlib
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from django.db import OperationalError
from procrastinate.jobs import Job

from intentguard.catalog.models import Campaign, Product
from intentguard.communications import selectors as communication_selectors
from intentguard.communications import services as communication_services
from intentguard.communications.models import (
    UNGUARDED_ERROR_PREFIX,
    Assessment,
    Batch,
    Communication,
)
from intentguard.communications.services import BatchDefaults, create_batch, ingest_record
from intentguard.dashboard.models import CustomerCampaignStatus
from intentguard.decisions import services as decision_services
from intentguard.decisions.models import CurrentDecision
from intentguard.decisions.services import CloseReport, close_windows
from intentguard.domain.batch_files import RecordFields
from intentguard.orgs.models import Membership
from intentguard.scoring.pipeline import GUARD_OPT_OUT, OPT_OUT_SCORE_CAP
from intentguard.worker import tasks
from support.batches import record
from support.windows import (
    CLOCK_START,
    OPT_OUT,
    day,
    decide,
    receive,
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


@pytest.fixture(autouse=True)
def _scripted(monkeypatch: pytest.MonkeyPatch) -> None:
    script_scores(monkeypatch)
    ticking_clock(monkeypatch)


def _break_scoring(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every scoring run fails, whatever the text, before its write transaction."""

    def broken(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("the database went away")

    monkeypatch.setattr(decision_services, "calibration_of", broken)


def _fail_for_good(communication: Communication, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as patched:
        _break_scoring(patched)
        with contextlib.suppress(RuntimeError):  # the job raises its error after settling
            run_last_job(communication)
    communication.refresh_from_db()


def _current(owner: Membership, campaign: Campaign) -> CurrentDecision:
    (row,) = CurrentDecision.objects.for_org(owner.org).filter(campaign=campaign)
    return row


def test_an_opt_out_that_fails_for_good_is_a_stop_in_a_decided_window(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    campaign = windowed_campaign(owner, product)
    decide(owner, campaign, score=0.8, at=day(11, 5))  # decided: continue
    optout = receive(owner, campaign, text=OPT_OUT, at=day(11, 6), channel="email")

    _fail_for_good(optout, monkeypatch)

    assert optout.status == "scored"
    (assessment,) = Assessment.objects.filter(communication=optout)
    assert (assessment.guard, assessment.opt_out_detected) == (GUARD_OPT_OUT, True)
    assert assessment.score == OPT_OUT_SCORE_CAP
    current = _current(owner, campaign)
    assert (current.to_stop, current.scored_communication_id) == (True, optout.pk)
    status = CustomerCampaignStatus.objects.for_org(owner.org).get(campaign=campaign)
    assert status.status == "not_interested"


def test_the_cutoff_never_decides_continue_over_a_failed_opt_out(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The window waited for a second channel; the opt-out that failed stops it at once
    (an opt-out never waits), so no cutoff ever writes `continue` over it."""
    campaign = windowed_campaign(owner, product, min_channels=2)
    decide(owner, campaign, score=0.8, at=day(11, 5))
    assert len(waiting(campaign)) == 1
    optout = receive(owner, campaign, text=OPT_OUT, at=day(11, 6), channel="email")

    _fail_for_good(optout, monkeypatch)

    (v1,) = versions(campaign)
    assert (v1.status, v1.to_stop) == ("DECIDED", True)
    assert optout.pk in {i.assessment.communication_id for i in v1.inputs.all()}
    assert waiting(campaign) == []


def test_a_failed_opt_out_stops_a_per_communication_campaign(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    campaign = Campaign.objects.get(product=product, is_default=True)
    decide(owner, campaign, score=0.8, at=day(11, 5))
    optout = receive(owner, campaign, text=OPT_OUT, at=day(11, 6))

    _fail_for_good(optout, monkeypatch)

    _, v2 = versions(campaign)
    assert (v2.window_id, v2.to_stop, v2.scored_communication_id) == ("default", True, optout.pk)


def test_the_stalled_recovery_records_an_opt_out_it_gives_up(
    owner: Membership, product: Product
) -> None:
    campaign = windowed_campaign(owner, product, min_channels=2)
    stuck = receive(owner, campaign, text=OPT_OUT, at=day(11, 5))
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

    stuck.refresh_from_db()
    assert stuck.status == "scored"
    (v1,) = versions(campaign)
    assert v1.to_stop is True and waiting(campaign) == []


def test_anything_but_an_opt_out_settles_failed_as_before(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    campaign = windowed_campaign(owner, product, min_channels=2)
    failed = receive(owner, campaign, score=0.1, at=day(11, 5))

    _fail_for_good(failed, monkeypatch)

    assert failed.status == "failed"
    assert not Assessment.objects.filter(communication=failed).exists()
    assert versions(campaign) == [] and len(waiting(campaign)) == 1


def test_a_purged_text_settles_failed_and_says_so(
    owner: Membership, product: Product, rendered_logs: RenderedLogs
) -> None:
    campaign = windowed_campaign(owner, product)
    optout = receive(owner, campaign, text=OPT_OUT, at=day(11, 5))
    Communication.objects.filter(pk=optout.pk).update(text=None)

    decision_services.fail_scoring(optout.pk, "RuntimeError: gone")

    optout.refresh_from_db()
    assert optout.status == "failed"
    [logged] = rendered_logs.named("failed_unguarded")
    assert (logged["communication_id"], logged["reason"]) == (str(optout.pk), "text_purged")
    assert len(waiting(campaign)) == 1


def test_a_guard_step_that_raises_settles_failed_and_the_window_waits(
    owner: Membership,
    product: Product,
    monkeypatch: pytest.MonkeyPatch,
    rendered_logs: RenderedLogs,
) -> None:
    campaign = windowed_campaign(owner, product)
    optout = receive(owner, campaign, text=OPT_OUT, at=day(11, 5))
    secret = "Customer: Please put me on your do not call list."

    def refused(*_args: object, **_kwargs: object) -> None:
        raise OperationalError(secret)

    monkeypatch.setattr(communication_services, "record_assessment", refused)

    decision_services.fail_scoring(optout.pk, "RuntimeError: gone")

    optout.refresh_from_db()
    assert optout.status == "failed"
    [logged] = rendered_logs.named("failed_unguarded")
    assert (logged["communication_id"], logged["error_type"]) == (
        str(optout.pk),
        "OperationalError",
    )
    assert rendered_logs.lines and "do not call" not in rendered_logs.text
    assert len(waiting(campaign)) == 1


def test_a_batch_whose_opt_out_was_given_up_completes_with_it_scored(
    owner: Membership, product: Product
) -> None:
    """The batch's counts follow: the record was created, its communication is scored,
    and the batch completes once nothing is pending."""
    batch = create_batch(
        actor=owner,
        defaults=BatchDefaults(),
        records=[RecordFields.model_validate(record(1, text=OPT_OUT))],
        finalize=True,
    )
    for record_id in batch.records.values_list("pk", flat=True):
        ingest_record(record_id)
    communication = Communication.objects.get(batch=batch)
    job = Job(
        id=1,
        queue="scoring",
        lock=None,
        queueing_lock=None,
        task_name="score_communication",
        task_kwargs={"communication_id": str(communication.pk)},
        attempts=tasks.MAX_RETRIES,
    )

    tasks.settle_abandoned(job)

    communication.refresh_from_db()
    assert communication.status == "scored"
    batch = Batch.objects.get(pk=batch.pk)
    assert batch.status == "completed"
    progress = communication_selectors.progress_of([batch.pk])[batch.pk]
    assert progress.scoring_counts()["scored"] == 1 and progress.scoring_counts()["failed"] == 0


# ---- the guard tried again (fix round 2) ---------------------------------------------------


def _unguarded(owner: Membership, campaign: Campaign, **fields: object) -> Communication:
    """An opt-out whose scoring failed for good and whose guard step raised too (a lock
    timeout, a merge in flight): failed, with the error's fixed code `unguarded: `."""
    optout = receive(owner, campaign, text=OPT_OUT, **fields)  # type: ignore[arg-type]

    def transient(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("transient")

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(communication_services, "record_assessment", transient)
        decision_services.fail_scoring(optout.pk, "RuntimeError: gone")
    optout.refresh_from_db()
    assert (optout.status, optout.error) == (
        "failed",
        f"{UNGUARDED_ERROR_PREFIX}RuntimeError: gone",
    )
    return optout


@pytest.mark.parametrize("policy", ["per_communication", "monthly"])
def test_a_guard_step_that_raised_is_tried_again_and_stops(
    owner: Membership, product: Product, policy: str
) -> None:
    """The probe's double fault: the pair read continue. The sweep's guard pass runs the
    guard again once things are healthy, and the stop is decided."""
    campaign = (
        Campaign.objects.get(product=product, is_default=True)
        if policy == "per_communication"
        else windowed_campaign(owner, product)
    )
    decide(owner, campaign, score=0.8, at=day(11, 5))  # decided: continue
    optout = _unguarded(owner, campaign, at=day(11, 6), channel="email")

    assert close_windows(now=CLOCK_START + timedelta(hours=1)) == CloseReport(guard_retried=1)

    optout.refresh_from_db()
    assert (optout.status, optout.error) == ("scored", "")
    assert _current(owner, campaign).to_stop is True
    assert close_windows(now=CLOCK_START + timedelta(hours=100)) == CloseReport()


def test_a_retry_that_finds_no_opt_out_clears_the_code_for_good(
    owner: Membership, product: Product
) -> None:
    """Its text is gone since (retention): nothing to guard, the plain error stays, and
    it is never tried again."""
    campaign = windowed_campaign(owner, product)
    optout = _unguarded(owner, campaign, at=day(11, 5))
    Communication.objects.filter(pk=optout.pk).update(text=None)

    assert close_windows(now=CLOCK_START + timedelta(hours=1)) == CloseReport(guard_retried=1)

    optout.refresh_from_db()
    assert (optout.status, optout.error) == ("failed", "RuntimeError: gone")
    assert close_windows(now=CLOCK_START + timedelta(hours=1)) == CloseReport()


def test_a_retry_that_raises_stays_and_never_stops_the_others(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    campaign = windowed_campaign(owner, product)
    poison = _unguarded(owner, campaign, at=day(11, 5), phone="+91 90000 40001")
    healthy = [
        _unguarded(owner, campaign, at=day(11, 5), phone=f"+91 90000 4001{i}") for i in range(3)
    ]
    real = communication_services.record_assessment

    def poisoned(communication: Communication, *args: object, **kwargs: object) -> object:
        if communication.pk == poison.pk:
            raise RuntimeError("still failing")
        return real(communication, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(communication_services, "record_assessment", poisoned)

    report = close_windows(now=CLOCK_START + timedelta(hours=1), batch_size=2)

    assert (report.guard_retried, report.failed) == (3, 1)
    assert Communication.objects.get(pk=poison.pk).error.startswith(UNGUARDED_ERROR_PREFIX)
    assert all(Communication.objects.get(pk=c.pk).status == "scored" for c in healthy)


def test_the_guard_is_not_tried_past_the_sweeps_reach(owner: Membership, product: Product) -> None:
    """Older than 744 hours: an operator heals it (a recompute, or the next communication)."""
    campaign = windowed_campaign(owner, product)
    old = _unguarded(owner, campaign, at=day(9, 5))
    Communication.objects.filter(pk=old.pk).update(created_at=CLOCK_START - timedelta(days=40))

    assert close_windows(now=CLOCK_START) == CloseReport()
    assert Communication.objects.get(pk=old.pk).status == "failed"

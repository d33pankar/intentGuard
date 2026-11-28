"""Backfills in `jobs` mode (ADR-0036, slice 4.11): a model version scores a campaign's past
communications in bulk as shadow assessments, and nothing it writes decides.

- A backfill writes shadow rows only: the decision tables are fingerprint-identical after it.
- It leaves out what the version decided itself and what has a shadow row, and a purged text.
- Its jobs run last (priority 1), on the queue the version's kind needs, under the live shadow
  job's key: a backfill and a live rule never queue or write a communication twice.
- The estimate writes nothing; starting counts again (`backfill_changed`), needs consent and the
  cap's room, and cancelling stops what has not been sent.
- A guard-decided text still gets its row, with no call. Progress is counted by conditional
  UPDATEs: no update is lost and `done + failed` never passes `total`.
"""

from __future__ import annotations

import threading
import uuid
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import httpx
import pytest
from django.db import connection
from django.utils import timezone
from procrastinate.jobs import Job

from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.communications.models import (
    Assessment,
    Backfill,
    BackfillItem,
    BackfillItemStatus,
    BackfillStatus,
    Communication,
    LlmCall,
    LlmCallPurpose,
    ShadowAssessment,
)
from intentguard.communications.selectors import calls_today
from intentguard.communications.services import (
    BackfillChangedError,
    BackfillEmptyError,
    BackfillInProgressError,
    BackfillModeError,
    BackfillNotRunningError,
    LlmCapReachedError,
    cancel_backfill,
    estimate_backfill,
    fail_backfill_job,
    score_shadow,
    settle_backfill_job,
    start_backfill,
)
from intentguard.core.errors import InvalidInputError
from intentguard.domain.shadow import job_key
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs.models import Membership
from intentguard.orgs.services import ConsentMissingError, revoke_consent
from intentguard.worker import tasks
from support.backfills import (
    BARE,
    INTERESTED,
    OPT_OUT,
    Past,
    asked,
    begin,
    default_campaign,
    run_backfill_jobs,
    scored_past,
    waiting_jobs,
)
from support.db import db_fingerprint
from support.llm import HOST, Provider, consent, credential, llm_model
from support.models import candidate, promoted
from support.shadow import model_cache, shadow

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("llm_enabled", "clean_queue")]

DECISION_TABLES = (
    "decisions_decision",
    "decisions_decisioninput",
    "communications_assessment",
    "decisions_current",
    "customer_campaign_status",
)
REFUSED = "Agent: Shall I send the details? Customer: No thanks, I am not interested."
FOUR = [INTERESTED, REFUSED, INTERESTED, REFUSED]


@pytest.fixture(autouse=True)
def _cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return model_cache(monkeypatch, tmp_path)


def _local(owner: Membership, tmp_path: Path) -> ModelVersion:
    """A candidate that scores in this process: it never decides."""
    return candidate(owner, tmp_path)


def _llm(owner: Membership, *, cap: int = 200) -> ModelVersion:
    """An LLM scorer with consent: a candidate, whose jobs go to the `llm` queue."""
    consent(owner)
    return llm_model(owner, credential(owner, cap=cap))


def _rows(model: ModelVersion) -> list[ShadowAssessment]:
    return list(ShadowAssessment.objects.filter(model_version=model).order_by("created_at"))


# ---- shadow rows only ----------------------------------------------------------------------


def test_a_backfill_writes_shadow_rows_and_no_decision(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = _local(owner, tmp_path)
    past = scored_past(owner, product, FOUR)
    before = db_fingerprint(*DECISION_TABLES)

    backfill = begin(owner, model, past)
    run_backfill_jobs()

    backfill.refresh_from_db()
    assert (backfill.status, backfill.total, backfill.done, backfill.failed) == (
        BackfillStatus.COMPLETED,
        4,
        4,
        0,
    )
    assert backfill.completed_at is not None and backfill.error_code == ""
    rows = _rows(model)
    assert len(rows) == 4
    assert {row.communication_id for row in rows} == {call.pk for call in past.calls}
    assert {row.primary.model_version_id for row in rows} == {
        past.calls[0].assessments.get().model_version_id
    }
    assert db_fingerprint(*DECISION_TABLES) == before  # no assessment, no decision, no status


def test_the_jobs_run_last_on_the_queue_the_version_needs_under_the_live_key(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    local = _local(owner, tmp_path)
    past = scored_past(owner, product, FOUR[:2])

    begin(owner, local, past)

    jobs = waiting_jobs()
    assert {job.priority for job in jobs} == {1}  # below every live shadow job (5)
    assert {job.queue_name for job in jobs} == {"shadow"}
    assert {job.lock for job in jobs} == {job_key(call.pk, local.pk) for call in past.calls}
    assert {job.queueing_lock for job in jobs} == {job.lock for job in jobs}
    assert all(job.args["backfill_id"] for job in jobs)


def test_an_llm_versions_jobs_go_to_the_llm_queue(
    owner: Membership, product: Product, provider: Provider
) -> None:
    model = _llm(owner)
    past = scored_past(owner, product, FOUR[:2])

    begin(owner, model, past)

    assert {job.queue_name for job in waiting_jobs()} == {"llm"}
    assert {job.priority for job in waiting_jobs()} == {1}


# ---- a live rule and a backfill never score a communication twice ----------------------------


def test_a_backfill_and_a_live_rule_queue_one_job_and_write_one_row(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = _local(owner, tmp_path)
    shadow(owner, default_campaign(product), model)
    past = scored_past(owner, product, FOUR)  # each call queued its live shadow job
    assert len(waiting_jobs()) == 4 and {j.priority for j in waiting_jobs()} == {5}

    backfill = begin(owner, model, past)

    assert len(waiting_jobs()) == 4  # the backfill queued none: the live jobs hold the keys
    assert {j.priority for j in waiting_jobs()} == {5}
    backfill.refresh_from_db()
    assert (backfill.done, backfill.status) == (
        4,
        BackfillStatus.COMPLETED,
    )  # the live jobs own them
    run_backfill_jobs()
    assert len(_rows(model)) == 4  # one row each, written by the live jobs


def test_a_run_after_a_backfill_finds_the_row_there(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = _local(owner, tmp_path)
    past = scored_past(owner, product, FOUR[:2])
    begin(owner, model, past)
    run_backfill_jobs()

    shadow(owner, default_campaign(product), model)
    outcomes = [score_shadow(call.pk, model.pk) for call in past.calls]

    assert len(_rows(model)) == 2  # the unique constraint and the job's own check
    assert outcomes == ["rule_stopped", "rule_stopped"]  # the rule started after they were scored


# ---- what is left out ----------------------------------------------------------------------


def test_what_the_version_decided_and_what_has_a_row_and_purged_texts_are_left_out(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = promoted(owner, _local(owner, tmp_path))  # it decides what names it
    other = scored_past(owner, product, [INTERESTED, REFUSED], model=model.name, phone_base=47100)
    plain = scored_past(owner, product, FOUR, phone_base=47200)
    calls = [*other.calls, *plain.calls]
    purged = plain.calls[0]
    Communication.objects.filter(pk=purged.pk).update(text=None, text_purged_at=timezone.now())
    shadowed = plain.calls[1]  # a first, narrow backfill gave it its row
    one = Past(
        plain.campaign, [shadowed], shadowed.event_time, shadowed.event_time + timedelta(hours=1)
    )
    begin(owner, model, one)
    run_backfill_jobs()
    assert [row.communication_id for row in _rows(model)] == [shadowed.pk]
    past = Past(plain.campaign, calls, plain.start, plain.end)

    found = estimate_backfill(actor=owner, asked=asked(model, past))

    # six calls: two the version decided itself, one purged, one with its row: two remain.
    assert found.count == 2
    backfill = begin(owner, model, past)
    run_backfill_jobs()
    backfill.refresh_from_db()
    scored = {row.communication_id for row in _rows(model)}
    assert scored == {call.pk for call in plain.calls[1:]}
    assert backfill.total == 2 and backfill.done == 2


def test_a_communication_with_a_row_is_not_scored_again(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = _local(owner, tmp_path)
    past = scored_past(owner, product, FOUR[:3])
    first = begin(owner, model, past)
    run_backfill_jobs()

    again = estimate_backfill(actor=owner, asked=asked(model, past))

    first.refresh_from_db()
    assert first.done == 3 and again.count == 0
    with pytest.raises(BackfillEmptyError):
        start_backfill(actor=owner, asked=asked(model, past), token=again.count_token)


def test_the_range_and_the_limit_bound_what_is_scored(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = _local(owner, tmp_path)
    past = scored_past(owner, product, FOUR)
    inside = Past(past.campaign, past.calls, past.calls[1].event_time, past.calls[3].event_time)

    narrowed = estimate_backfill(actor=owner, asked=asked(model, inside))
    limited = estimate_backfill(actor=owner, asked=asked(model, past, limit=3))

    assert narrowed.count == 2  # [from, to): the second and the third
    assert limited.count == 3
    with pytest.raises(InvalidInputError):
        estimate_backfill(actor=owner, asked=asked(model, past, limit=0))
    with pytest.raises(InvalidInputError):
        estimate_backfill(
            actor=owner, asked=asked(model, Past(past.campaign, [], past.end, past.start))
        )


# ---- estimate and start --------------------------------------------------------------------


def test_the_estimate_writes_nothing_and_says_what_it_would_do(
    owner: Membership, product: Product, provider: Provider
) -> None:
    model = _llm(owner, cap=10)
    texts = [INTERESTED, OPT_OUT, BARE, REFUSED]
    past = scored_past(owner, product, texts)
    before = (Backfill.objects.count(), LlmCall.objects.count(), AuditEvent.objects.count())

    found = estimate_backfill(actor=owner, asked=asked(model, past))

    assert (found.count, found.requests, found.cap_remaining) == (4, 4, 10)
    assert found.consent_granted is True and found.batch_supported is False
    # an upper bound from the stored lengths (no text is read or masked); the two guard-decided
    # texts, which send nothing, are counted in it, and it says it is an estimate
    assert 0 < found.characters <= sum(len(text) for text in texts) and found.sampled is True
    assert found.count_token
    assert before == (Backfill.objects.count(), LlmCall.objects.count(), AuditEvent.objects.count())
    assert provider.requests == []


def test_a_local_version_sends_nothing_and_has_no_cap(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = _local(owner, tmp_path)
    past = scored_past(owner, product, FOUR[:2])

    found = estimate_backfill(actor=owner, asked=asked(model, past))

    assert (found.count, found.requests, found.characters) == (2, 0, 0)
    assert found.cap_remaining is None and found.consent_granted is None


def test_starting_counts_again_and_refuses_what_the_client_did_not_see(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = _local(owner, tmp_path)
    past = scored_past(owner, product, FOUR[:2])
    seen = estimate_backfill(actor=owner, asked=asked(model, past))
    scored_past(owner, product, [INTERESTED], phone_base=47300)  # a call arrives in range

    with pytest.raises(BackfillChangedError):
        start_backfill(actor=owner, asked=asked(model, past), token=seen.count_token)
    with pytest.raises(BackfillChangedError):
        start_backfill(actor=owner, asked=asked(model, past), token="not-a-token")
    fresh = estimate_backfill(actor=owner, asked=asked(model, past))
    backfill = start_backfill(actor=owner, asked=asked(model, past), token=fresh.count_token)

    assert fresh.count == 3 and backfill.total == 3
    assert not Backfill.objects.exclude(pk=backfill.pk).exists()  # the refusals wrote nothing


def test_a_token_is_for_its_range_and_its_model(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = _local(owner, tmp_path)
    past = scored_past(owner, product, FOUR[:2])
    seen = estimate_backfill(actor=owner, asked=asked(model, past, limit=2))

    with pytest.raises(BackfillChangedError):
        start_backfill(actor=owner, asked=asked(model, past, limit=50), token=seen.count_token)


def test_starting_is_audited_with_no_text(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = _local(owner, tmp_path)
    past = scored_past(owner, product, FOUR[:2])

    backfill = begin(owner, model, past)

    event = AuditEvent.objects.get(action="backfill.started", subject_id=backfill.pk)
    assert event.context["mode"] == "jobs" and event.context["total"] == 2
    assert event.context["model_version_id"] == str(model.pk)
    assert "Customer" not in str(event.context) and "details" not in str(event.context)


def test_only_one_backfill_of_a_version_runs_on_a_campaign(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = _local(owner, tmp_path)
    past = scored_past(owner, product, FOUR[:2])
    begin(owner, model, past)
    wanted = asked(model, past)

    with pytest.raises(BackfillInProgressError):
        start_backfill(
            actor=owner,
            asked=wanted,
            token=estimate_backfill(actor=owner, asked=wanted).count_token,
        )


def test_a_version_the_organization_may_not_shadow_or_another_mode_is_refused(
    owner: Membership, product: Product, tmp_path: Path, provider: Provider
) -> None:
    past = scored_past(owner, product, FOUR[:1])
    local = _local(owner, tmp_path)
    compatible = _llm(owner)  # OpenAI-compatible: no batch interface

    for model in (local, compatible):
        with pytest.raises(BackfillModeError):
            estimate_backfill(actor=owner, asked=asked(model, past, mode="provider_batch"))
    with pytest.raises(InvalidInputError):
        estimate_backfill(actor=owner, asked=asked(local, past, mode="everything"))


# ---- consent and the cap -------------------------------------------------------------------


def test_starting_needs_consent_for_the_credentials_host(
    owner: Membership, product: Product, provider: Provider
) -> None:
    model = _llm(owner)
    past = scored_past(owner, product, FOUR[:2])
    seen = estimate_backfill(actor=owner, asked=asked(model, past))
    revoke_consent(actor=owner, host=HOST)

    with pytest.raises(ConsentMissingError):
        start_backfill(actor=owner, asked=asked(model, past), token=seen.count_token)

    assert not Backfill.objects.exists() and waiting_jobs() == []


def test_a_range_the_days_cap_cannot_hold_is_refused(
    owner: Membership, product: Product, provider: Provider
) -> None:
    model = _llm(owner, cap=3)
    past = scored_past(owner, product, FOUR)
    seen = estimate_backfill(actor=owner, asked=asked(model, past))

    assert seen.cap_remaining == 3 and seen.requests == 4
    with pytest.raises(LlmCapReachedError):
        start_backfill(actor=owner, asked=asked(model, past), token=seen.count_token)
    assert not Backfill.objects.exists() and waiting_jobs() == []


def test_every_request_counts_against_the_day_it_is_sent(
    owner: Membership, product: Product, provider: Provider
) -> None:
    model = _llm(owner, cap=4)
    past = scored_past(owner, product, FOUR)

    begin(owner, model, past)
    run_backfill_jobs()

    assert len(provider.requests) == 4
    calls = LlmCall.objects.filter(purpose=LlmCallPurpose.BACKFILL)
    assert calls.count() == 4 and calls_today(calls.first().credential_id, timezone.now()) == 4  # type: ignore[union-attr]
    assert {call.model_version_id for call in calls} == {model.pk}
    assert len(_rows(model)) == 4


def test_a_job_the_cap_refuses_counts_as_failed_with_the_fixed_code(
    owner: Membership, product: Product, provider: Provider
) -> None:
    model = _llm(owner, cap=4)
    past = scored_past(owner, product, FOUR[:2])
    backfill = begin(owner, model, past)
    LlmCall.objects.bulk_create(  # the day's other calls use the cap up before the jobs run
        [
            LlmCall(
                org=owner.org,
                credential_id=cast(uuid.UUID, model.credential_id),
                purpose=LlmCallPurpose.TEST,
                outcome="ok",
            )
            for _ in range(4)
        ]
    )

    run_backfill_jobs()

    backfill.refresh_from_db()
    assert (backfill.done, backfill.failed, backfill.status) == (0, 2, BackfillStatus.COMPLETED)
    assert backfill.error_code == "llm_daily_cap_reached"
    assert provider.requests == [] and _rows(model) == []


# ---- guards decide, with no call -------------------------------------------------------------


def test_a_guard_decided_text_gets_its_row_with_no_call(
    owner: Membership, product: Product, provider: Provider
) -> None:
    model = _llm(owner)
    past = scored_past(owner, product, [INTERESTED, OPT_OUT, BARE])

    backfill = begin(owner, model, past)
    run_backfill_jobs()

    backfill.refresh_from_db()
    assert (backfill.done, backfill.failed) == (3, 0)
    assert len(provider.requests) == 1  # the model judged the one the guards left to it
    guards = {row.communication_id: row.guard for row in _rows(model)}
    assert guards == {
        past.calls[0].pk: "",
        past.calls[1].pk: "opt_out",
        past.calls[2].pk: "bare_reply",
    }
    assert LlmCall.objects.filter(purpose=LlmCallPurpose.BACKFILL).count() == 1


# ---- cancel ---------------------------------------------------------------------------------


def test_cancelling_stops_what_has_not_been_sent(
    owner: Membership, product: Product, provider: Provider
) -> None:
    model = _llm(owner)
    past = scored_past(owner, product, FOUR)
    backfill = begin(owner, model, past)

    jobs = waiting_jobs()
    cancelled = cancel_backfill(actor=owner, backfill_id=backfill.pk)
    assert waiting_jobs() == []  # what no worker had taken is dropped, and its keys are free

    for job in jobs:  # a job a worker had already taken makes no call once it looks
        assert (
            score_shadow(
                uuid.UUID(job.args["communication_id"]),
                model.pk,
                backfill_id=backfill.pk,
            )
            == "backfill_stopped"
        )

    assert cancelled.status == BackfillStatus.CANCELLED and cancelled.completed_at is not None
    assert provider.requests == [] and _rows(model) == [] and not LlmCall.objects.exists()
    cancelled.refresh_from_db()
    assert (cancelled.done, cancelled.failed) == (0, 0)  # nothing ran, so nothing is counted
    assert AuditEvent.objects.filter(action="backfill.cancelled", subject_id=backfill.pk).exists()
    with pytest.raises(BackfillNotRunningError):
        cancel_backfill(actor=owner, backfill_id=backfill.pk)


def test_a_cancelled_backfill_frees_the_version_for_another(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = _local(owner, tmp_path)
    past = scored_past(owner, product, FOUR[:2])
    backfill = begin(owner, model, past)
    cancel_backfill(actor=owner, backfill_id=backfill.pk)

    again = begin(owner, model, past)

    assert again.pk != backfill.pk and again.status == BackfillStatus.RUNNING


# ---- progress -------------------------------------------------------------------------------


def test_a_job_that_fails_for_good_counts_as_failed_with_its_fixed_code(
    owner: Membership, product: Product, provider: Provider
) -> None:
    model = _llm(owner)
    past = scored_past(owner, product, FOUR[:2])
    backfill = begin(owner, model, past)
    provider.handler = lambda request: httpx.Response(401, json={"error": "no"})

    run_backfill_jobs()

    backfill.refresh_from_db()
    assert (backfill.done, backfill.failed, backfill.status) == (0, 2, BackfillStatus.COMPLETED)
    assert backfill.error_code == "llm_auth"


def test_a_failing_run_that_will_be_retried_counts_nothing_yet(
    owner: Membership, product: Product, provider: Provider
) -> None:
    model = _llm(owner)
    past = scored_past(owner, product, FOUR[:1])
    backfill = begin(owner, model, past)
    provider.handler = lambda request: httpx.Response(500, json={})
    job = waiting_jobs()[0]

    first = SimpleNamespace(job=SimpleNamespace(id=job.id, attempts=0, queue="llm"))
    with pytest.raises(tasks.ShadowScoringFailedError):
        tasks.shadow_score(first, **job.args)  # type: ignore[arg-type]
    backfill.refresh_from_db()
    assert (backfill.done, backfill.failed) == (0, 0)  # a retry follows

    last = SimpleNamespace(job=SimpleNamespace(id=job.id, attempts=tasks.MAX_RETRIES, queue="llm"))
    with pytest.raises(tasks.ShadowScoringFailedError):
        tasks.shadow_score(last, **job.args)  # type: ignore[arg-type]
    backfill.refresh_from_db()
    assert (backfill.done, backfill.failed, backfill.error_code) == (0, 1, "llm_error")


def test_a_given_up_job_counts_as_failed(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = _local(owner, tmp_path)
    past = scored_past(owner, product, FOUR[:2])
    backfill = begin(owner, model, past)
    job = waiting_jobs()[0]

    tasks.settle_abandoned(
        Job(
            id=job.id,
            queue=job.queue_name,
            lock=job.lock,
            queueing_lock=job.queueing_lock,
            task_name=job.task_name,
            task_kwargs=job.args,
            attempts=tasks.MAX_RETRIES,
        )
    )

    backfill.refresh_from_db()
    assert (backfill.failed, backfill.error_code) == (1, "shadow_abandoned")


def _items(backfill: Backfill) -> dict[uuid.UUID, str]:
    return dict(
        BackfillItem.objects.filter(backfill=backfill).values_list("communication_id", "status")
    )


def test_a_backfill_has_one_pending_item_per_communication_and_its_total(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = _local(owner, tmp_path)
    past = scored_past(owner, product, FOUR[:3])

    backfill = begin(owner, model, past)

    assert backfill.total == 3
    assert _items(backfill) == {call.pk: BackfillItemStatus.PENDING for call in past.calls}


def test_progress_follows_the_items_and_the_last_one_completes_the_backfill(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = _local(owner, tmp_path)
    past = scored_past(owner, product, FOUR[:3])
    backfill = begin(owner, model, past)
    first, second, third = (call.pk for call in past.calls)

    settle_backfill_job(backfill.pk, first, "scored")
    fail_backfill_job(backfill.pk, second, "llm_timeout")
    backfill.refresh_from_db()
    assert (backfill.done, backfill.failed, backfill.status) == (1, 1, BackfillStatus.RUNNING)

    settle_backfill_job(backfill.pk, third, "text_purged")  # nothing is owed: counted done
    backfill.refresh_from_db()
    assert (backfill.done, backfill.failed) == (2, 1)
    assert backfill.status == BackfillStatus.COMPLETED and backfill.completed_at is not None
    assert backfill.error_code == "llm_timeout"
    assert set(_items(backfill).values()) == {
        BackfillItemStatus.DONE,
        BackfillItemStatus.FAILED,
        BackfillItemStatus.SKIPPED,
    }


def test_a_job_counted_twice_counts_once_and_never_completes_the_backfill_early(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    """A crash between a job's move and its finish runs it again (the reviewer's probe: job 0
    twice plus job 1 gave `completed 3/3` while job 2 waited, and it then stopped)."""
    model = _local(owner, tmp_path)
    past = scored_past(owner, product, FOUR[:3])
    backfill = begin(owner, model, past)
    first, second, third = (call.pk for call in past.calls)

    for _ in range(5):
        settle_backfill_job(backfill.pk, first, "scored")
    fail_backfill_job(backfill.pk, first, "llm_timeout")  # it moved once already: nothing
    settle_backfill_job(backfill.pk, second, "scored")

    backfill.refresh_from_db()
    assert (backfill.done, backfill.failed, backfill.status) == (2, 0, BackfillStatus.RUNNING)
    assert _items(backfill)[third] == BackfillItemStatus.PENDING

    settle_backfill_job(backfill.pk, third, "scored")
    backfill.refresh_from_db()
    assert (backfill.done, backfill.status) == (3, BackfillStatus.COMPLETED)


@pytest.mark.django_db(transaction=True)
def test_concurrent_jobs_lose_no_count_and_count_none_twice(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = _local(owner, tmp_path)
    past = scored_past(owner, product, FOUR)
    backfill = begin(owner, model, past)
    ids = [call.pk for call in past.calls]

    def count(order: list[uuid.UUID]) -> None:
        try:
            for communication_id in order:  # every thread settles every item: three are late
                settle_backfill_job(backfill.pk, communication_id, "scored")
        finally:
            connection.close()

    threads = [threading.Thread(target=count, args=(ids[n:] + ids[:n],)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    backfill.refresh_from_db()
    assert (backfill.done, backfill.failed, backfill.status) == (4, 0, BackfillStatus.COMPLETED)
    assert set(_items(backfill).values()) == {BackfillItemStatus.DONE}


def test_a_candidate_that_grows_after_the_start_never_breaks_the_progress_check(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    """The reviewer's P-item: a count made from the live candidates could pass `total`."""
    model = _local(owner, tmp_path)
    past = scored_past(owner, product, FOUR[:2])
    backfill = begin(owner, model, past)
    scored_past(owner, product, FOUR[:2], phone_base=48000)  # two more come in range

    run_backfill_jobs()

    backfill.refresh_from_db()
    assert (backfill.total, backfill.done, backfill.status) == (2, 2, BackfillStatus.COMPLETED)


def test_an_unfinished_total_keeps_the_backfill_running(
    owner: Membership, product: Product, tmp_path: Path
) -> None:
    model = _local(owner, tmp_path)
    past = scored_past(owner, product, FOUR)
    backfill = begin(owner, model, past)

    run_backfill_jobs(queue="nowhere")  # nothing ran

    backfill.refresh_from_db()
    assert backfill.status == BackfillStatus.RUNNING and backfill.completed_at is None
    assert Assessment.objects.count() == 4  # only the live ones
    assert (timezone.now() - backfill.created_at) < timedelta(minutes=5)

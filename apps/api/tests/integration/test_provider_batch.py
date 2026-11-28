"""Backfills through a provider's batch interface, the submission (ADR-0036, slice 4.11), on a
fake batch client: no SDK, no request.

One batch, each request keyed by its communication's id, the text masked and cut as a call
sends it; guard-decided texts get their row at once with no request; one `backfill_batch` call
row per request is written before the upload (the day's cap counts it the day it is submitted),
and a submission larger than the cap left is refused. A failure releases the claim; a refused
upload may be retried. What is rechecked, reserved and never repeated is in
`test_provider_batch_safety.py`, polling and results in `test_provider_batch_results.py`.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import cast

import pytest
from django.utils import timezone

from intentguard.catalog.models import Product
from intentguard.communications.models import (
    Backfill,
    BackfillStatus,
    LlmCall,
    LlmCallPurpose,
)
from intentguard.communications.selectors import calls_today
from intentguard.communications.services import (
    BackfillTooLargeError,
    cancel_backfill,
    estimate_backfill,
    remote_calls,
    start_backfill,
    submit_provider_batch,
)
from intentguard.communications.services import provider_batches as batches_service
from intentguard.orgs.models import Membership
from intentguard.scoring.llm import batch as batch_api
from intentguard.scoring.llm import errors
from intentguard.worker import tasks
from support.backfills import BARE, INTERESTED, OPT_OUT, asked, begin, scored_past, waiting_jobs
from support.provider_batches import (
    REFUSED_TEXT,
    SUBMIT,
    FakeBatches,
    batch,
    run_submit,
    shadow_rows,
    vendor,
)
from support.shadow import model_cache

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.usefixtures("llm_enabled", "clean_queue"),
]

# Put together here, so no source line holds them whole.
PHONE_CANARY = "+91 " + "99887" + " 66554"
EMAIL_CANARY = "zorro." + "canary" + "@example.com"


@pytest.fixture(autouse=True)
def _cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return model_cache(monkeypatch, tmp_path)


# ---- submission ----------------------------------------------------------------------------


def test_starting_queues_the_submission_on_the_llm_queue_at_the_lowest_priority(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, _ = batch(owner, product, [INTERESTED, REFUSED_TEXT])

    jobs = waiting_jobs(SUBMIT)
    assert [(j.queue_name, j.priority, j.args["backfill_id"]) for j in jobs] == [
        ("llm", 1, str(backfill.pk))
    ]
    assert backfill.mode == "provider_batch" and backfill.provider_batch_id == ""
    assert provider_batches.calls == []  # the API request sent nothing


def test_the_submission_is_one_batch_keyed_by_communication_with_the_masked_text(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    texts = [
        f"Agent: Any interest? Customer: Yes, call {PHONE_CANARY} or write {EMAIL_CANARY}.",
        INTERESTED,
        REFUSED_TEXT,
    ]
    backfill, past, model = batch(owner, product, texts)
    before = timezone.now()

    run_submit(backfill)

    assert len(provider_batches.submitted) == 1  # one batch
    requests = provider_batches.submitted[0]
    assert sorted(request.key for request in requests) == sorted(str(c.pk) for c in past.calls)
    assert all(request.messages[0]["role"] == "system" for request in requests)
    assert PHONE_CANARY not in provider_batches.sent_text()
    assert EMAIL_CANARY not in provider_batches.sent_text()
    assert "[phone]" in provider_batches.sent_text() and "[email]" in provider_batches.sent_text()
    backfill.refresh_from_db()
    assert backfill.provider_batch_id == "batch-1" and backfill.submitted_at is not None
    assert backfill.submitted_at >= before and backfill.submitting_until is None
    assert (backfill.total, backfill.done, backfill.failed) == (3, 0, 0)
    assert backfill.status == BackfillStatus.RUNNING
    assert model.status == "candidate" and shadow_rows(model) == {}


def test_each_request_is_a_call_row_the_day_it_is_submitted(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, past, model = batch(owner, product, [INTERESTED, REFUSED_TEXT, INTERESTED])

    run_submit(backfill)

    calls = LlmCall.objects.filter(purpose=LlmCallPurpose.BACKFILL_BATCH)
    assert calls.count() == 3
    assert {call.communication_id for call in calls} == {call.pk for call in past.calls}
    assert {(call.model_version_id, call.outcome) for call in calls} == {(model.pk, "ok")}
    assert calls_today(model.credential_id, timezone.now()) == 3  # type: ignore[arg-type]


def test_guard_decided_texts_get_their_row_at_once_and_send_nothing(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, past, model = batch(owner, product, [INTERESTED, OPT_OUT, BARE])

    run_submit(backfill)

    assert provider_batches.keys == [str(past.calls[0].pk)]  # the model judges one of three
    rows = shadow_rows(model)
    assert {pk: row.guard for pk, row in rows.items()} == {
        past.calls[1].pk: "opt_out",
        past.calls[2].pk: "bare_reply",
    }
    backfill.refresh_from_db()
    assert (backfill.total, backfill.done, backfill.failed) == (3, 2, 0)
    assert LlmCall.objects.filter(purpose=LlmCallPurpose.BACKFILL_BATCH).count() == 1


def test_a_submission_that_runs_again_counts_the_guard_decided_texts_once(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, past, model = batch(owner, product, [INTERESTED, OPT_OUT, BARE])
    provider_batches.fail_with = errors.LlmRateLimitedError(retry_after=1)  # nothing was taken

    with pytest.raises(tasks.ShadowScoringFailedError):
        run_submit(backfill)  # the guards' rows were written and counted, the batch was not sent
    backfill.refresh_from_db()
    assert (backfill.done, backfill.provider_batch_id) == (2, "") and len(shadow_rows(model)) == 2

    run_submit(
        backfill, attempts=1
    )  # again: nothing left for the guards, one request for the model

    backfill.refresh_from_db()
    assert provider_batches.keys == [str(past.calls[0].pk)]
    assert (backfill.total, backfill.done, backfill.failed) == (3, 2, 0)
    assert len(shadow_rows(model)) == 2


def test_a_range_the_guards_decide_wholly_needs_no_batch(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, model = batch(owner, product, [OPT_OUT, BARE])

    run_submit(backfill)

    backfill.refresh_from_db()
    assert provider_batches.submitted == [] and backfill.provider_batch_id == ""
    assert (backfill.status, backfill.done, backfill.total) == (BackfillStatus.COMPLETED, 2, 2)
    assert len(shadow_rows(model)) == 2


def test_a_submission_larger_than_the_cap_left_today_is_refused(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    model = vendor(owner, cap=4)
    past = scored_past(owner, product, [INTERESTED, REFUSED_TEXT, INTERESTED])
    backfill = begin(owner, model, past, mode="provider_batch")
    LlmCall.objects.bulk_create(  # the day's other calls use some of it before the job runs
        [
            LlmCall(
                org=owner.org,
                credential_id=cast(uuid.UUID, model.credential_id),
                purpose=LlmCallPurpose.TEST,
                outcome="ok",
            )
            for _ in range(3)
        ]
    )

    with pytest.raises(tasks.BackfillTaskFailedError):
        run_submit(backfill, attempts=tasks.MAX_RETRIES)  # the job's last run

    backfill.refresh_from_db()
    assert (backfill.status, backfill.error_code) == (
        BackfillStatus.FAILED,
        "llm_daily_cap_reached",
    )
    assert provider_batches.submitted == []
    assert not LlmCall.objects.filter(purpose=LlmCallPurpose.BACKFILL_BATCH).exists()


def test_a_failure_releases_the_claim_and_a_retry_submits(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, _ = batch(owner, product, [INTERESTED, REFUSED_TEXT])
    provider_batches.fail_with = errors.LlmRateLimitedError(retry_after=30)

    with pytest.raises(tasks.ShadowScoringFailedError) as failure:
        run_submit(backfill)  # a retry follows

    assert failure.value.retry_after == 30
    backfill.refresh_from_db()
    assert backfill.status == BackfillStatus.RUNNING and backfill.submitting_until is None
    # the requests are held for the retry, which reuses the hold; no call row is written for an
    # upload the provider refused
    assert (backfill.reserved_requests, backfill.upload_started_at) == (2, None)
    assert not LlmCall.objects.filter(purpose=LlmCallPurpose.BACKFILL_BATCH).exists()
    run_submit(backfill, attempts=1)
    backfill.refresh_from_db()
    assert backfill.provider_batch_id == "batch-1"
    assert backfill.upload_started_at is not None
    assert backfill.reserved_requests == 0  # accepted: the hold became the call rows
    assert LlmCall.objects.filter(purpose=LlmCallPurpose.BACKFILL_BATCH).count() == 2


def test_a_failure_no_retry_follows_settles_the_backfill_failed_with_its_code(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, _ = batch(owner, product, [INTERESTED])
    provider_batches.fail_with = errors.LlmAuthError()

    with pytest.raises(tasks.ShadowScoringFailedError):
        run_submit(backfill)

    backfill.refresh_from_db()
    assert (backfill.status, backfill.error_code) == (BackfillStatus.FAILED, "llm_auth")
    assert backfill.completed_at is not None and backfill.failed == backfill.total == 1


def test_a_second_submission_waits_for_the_first_and_one_that_got_out_is_not_repeated(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, _ = batch(owner, product, [INTERESTED, REFUSED_TEXT])
    with remote_calls(allowed=True):
        claimed = batches_service._claim(backfill.pk)
        assert isinstance(claimed, Backfill)
        assert submit_provider_batch(backfill.pk) == "waiting"  # the lease holds
        Backfill.objects.filter(pk=backfill.pk).update(submitting_until=None)
        assert submit_provider_batch(backfill.pk) == "submitted"
        assert submit_provider_batch(backfill.pk) == "submitted"  # already out: not again

    assert len(provider_batches.submitted) == 1


def test_a_cancelled_backfill_is_not_submitted(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, _ = batch(owner, product, [INTERESTED])

    cancelled = cancel_backfill(actor=owner, backfill_id=backfill.pk)
    run_submit(backfill)

    assert cancelled.status == BackfillStatus.CANCELLED and cancelled.completed_at is not None
    assert provider_batches.calls == []


def test_the_range_too_large_for_one_batch_is_refused_before_anything_is_written(
    owner: Membership,
    product: Product,
    provider_batches: FakeBatches,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = vendor(owner)
    past = scored_past(owner, product, [INTERESTED, REFUSED_TEXT])
    wanted = asked(model, past, mode="provider_batch")
    seen = estimate_backfill(actor=owner, asked=wanted)
    assert seen.fits_one_batch is True and seen.batch_supported is True
    monkeypatch.setattr(batch_api, "ANTHROPIC_MAX_BYTES", 1_000)
    assert estimate_backfill(actor=owner, asked=wanted).fits_one_batch is False

    with pytest.raises(BackfillTooLargeError):
        start_backfill(actor=owner, asked=wanted, token=seen.count_token)

    assert not Backfill.objects.exists() and waiting_jobs(SUBMIT) == []


def test_a_batch_that_grew_past_the_limit_by_the_submission_is_failed_with_its_code(
    owner: Membership,
    product: Product,
    provider_batches: FakeBatches,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backfill, _, _ = batch(owner, product, [INTERESTED, REFUSED_TEXT])
    monkeypatch.setattr(batch_api, "ANTHROPIC_MAX_BYTES", 1_000)

    with pytest.raises(tasks.ShadowScoringFailedError):
        run_submit(backfill)

    backfill.refresh_from_db()
    assert (backfill.status, backfill.error_code) == (
        BackfillStatus.FAILED,
        "backfill_too_large_for_batch",
    )
    assert provider_batches.submitted == []

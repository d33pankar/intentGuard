"""What a provider-batch submission checks, reserves and never repeats (ADR-0036, slice 4.11,
fix round 1), on a fake batch client:

- **Rechecked just before the upload.** The requests take minutes to build; a Cancel, a revoked
  consent or credential or a disabled version meanwhile means the texts are not sent.
- **Reserved before the upload, one credential at a time.** The cap is read and the call rows
  written in one transaction under the credential's lock: two submissions never read the same
  room, and the rows are there when the provider's answer is awaited.
- **Never sent twice.** An upload whose outcome is unknown settles the backfill `failed` with
  `provider_batch_submit_unknown`; a refusal took nothing and may be retried.
- **Left out when covered.** A communication with a shadow row, or a live shadow job waiting
  for the version and style, is not sent.
- A cancel is a job of the highest priority.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import cast

import pytest
from django.utils import timezone

from conftest import Race
from intentguard.catalog.models import Product
from intentguard.catalog.services import create_campaign
from intentguard.communications import selectors
from intentguard.communications.models import (
    Backfill,
    BackfillItem,
    BackfillItemStatus,
    BackfillStatus,
    LlmCall,
    LlmCallPurpose,
)
from intentguard.communications.services import (
    cancel_backfill,
    poll_provider_batches,
    remote_calls,
    submit_provider_batch,
)
from intentguard.communications.services import llm as call_path
from intentguard.communications.services import provider_batches as batches_service
from intentguard.communications.services import shadow as shadow_service
from intentguard.modelregistry.services import set_status
from intentguard.orgs.models import Membership
from intentguard.orgs.services import revoke_consent, revoke_credential
from intentguard.scoring.llm import errors, prompt
from intentguard.scoring.llm.grounding import ground
from intentguard.scoring.llm.scorer import LlmVerdict
from intentguard.worker import tasks
from support.backfills import INTERESTED, begin, default_campaign, scored_past, waiting_jobs
from support.llm import ANTHROPIC_HOST
from support.provider_batches import (
    ANSWER,
    REFUSED_TEXT,
    FakeBatches,
    batch,
    run_submit,
    shadow_rows,
    submitted,
    vendor,
)
from support.shadow import model_cache, shadow

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.usefixtures("llm_enabled", "clean_queue"),
]

CANCEL = "cancel_provider_batch"
TEXTS = [INTERESTED, REFUSED_TEXT, INTERESTED]


@pytest.fixture(autouse=True)
def _cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return model_cache(monkeypatch, tmp_path)


def _batch_calls() -> int:
    return LlmCall.objects.filter(purpose=LlmCallPurpose.BACKFILL_BATCH).count()


# ---- rechecked just before the upload -----------------------------------------------------


def _during_the_build(
    monkeypatch: pytest.MonkeyPatch, action: Callable[[], object]
) -> Callable[[], None]:
    """Make `action` happen once the requests are built and before the upload, as a person's
    click would in the minutes a long build takes."""
    real = batches_service._check_size
    done: list[bool] = []

    def hooked(*args: object, **kwargs: object) -> None:
        if not done:
            done.append(True)
            action()
        real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(batches_service, "_check_size", hooked)
    return lambda: None


def test_a_cancel_during_the_build_sends_nothing(
    owner: Membership,
    product: Product,
    provider_batches: FakeBatches,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backfill, _, _ = batch(owner, product, TEXTS[:2])
    _during_the_build(monkeypatch, lambda: cancel_backfill(actor=owner, backfill_id=backfill.pk))

    run_submit(backfill)  # the owner pressed Cancel while the requests were being built

    backfill.refresh_from_db()
    assert backfill.status == BackfillStatus.CANCELLED and backfill.completed_at is not None
    assert provider_batches.submitted == [] and provider_batches.calls == []
    assert _batch_calls() == 0 and backfill.upload_started_at is None


def test_a_cancel_after_the_recheck_and_before_the_reservation_sends_nothing(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    """The recheck is repeated under the backfill's row lock, when the rows are reserved."""
    backfill, _, _ = batch(owner, product, TEXTS[:2])
    provider_batches.on_client = lambda: cancel_backfill(actor=owner, backfill_id=backfill.pk)

    run_submit(backfill)

    backfill.refresh_from_db()
    assert backfill.status == BackfillStatus.CANCELLED
    assert provider_batches.submitted == [] and _batch_calls() == 0


@pytest.mark.parametrize("when", ["during_the_build", "at_the_client"])
def test_a_consent_revoked_before_the_upload_sends_nothing(
    owner: Membership,
    product: Product,
    provider_batches: FakeBatches,
    monkeypatch: pytest.MonkeyPatch,
    when: str,
) -> None:
    backfill, _, _ = batch(owner, product, TEXTS[:2])
    revoke = lambda: revoke_consent(actor=owner, host=ANTHROPIC_HOST)  # noqa: E731
    if when == "during_the_build":
        _during_the_build(monkeypatch, revoke)
    else:
        provider_batches.on_client = revoke

    with pytest.raises(tasks.ShadowScoringFailedError):
        run_submit(backfill)

    backfill.refresh_from_db()
    assert (backfill.status, backfill.error_code) == (BackfillStatus.FAILED, "llm_consent_missing")
    assert provider_batches.submitted == [] and _batch_calls() == 0


def test_a_credential_revoked_during_the_build_sends_nothing(
    owner: Membership,
    product: Product,
    provider_batches: FakeBatches,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backfill, _, model = batch(owner, product, TEXTS[:2])
    credential_id = cast(uuid.UUID, model.credential_id)
    _during_the_build(
        monkeypatch, lambda: revoke_credential(actor=owner, credential_id=credential_id)
    )

    with pytest.raises(tasks.ShadowScoringFailedError):
        run_submit(backfill)

    backfill.refresh_from_db()
    assert backfill.error_code == "llm_credential_revoked" and provider_batches.submitted == []


def test_a_version_disabled_during_the_build_sends_nothing(
    owner: Membership,
    product: Product,
    provider_batches: FakeBatches,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backfill, _, model = batch(owner, product, TEXTS[:2])
    _during_the_build(
        monkeypatch, lambda: set_status(model=model, enable=False, reason="Withdrawn for a test.")
    )

    run_submit(backfill)  # a disabled version is settled at once, not retried

    backfill.refresh_from_db()
    assert (backfill.status, backfill.error_code) == (BackfillStatus.FAILED, "model_disabled")
    assert provider_batches.submitted == []
    assert _batch_calls() == 0


# ---- reserved before the upload, under the credential's lock ---------------------------------


def test_the_requests_are_held_against_the_cap_before_the_upload_is_sent(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, model = batch(owner, product, TEXTS)
    credential_id = cast(uuid.UUID, model.credential_id)
    seen: list[tuple[int, int, bool]] = []

    def at_the_upload() -> None:
        fresh = Backfill.objects.get(pk=backfill.pk)
        seen.append(
            (
                fresh.reserved_requests,
                selectors.cap_used_today(credential_id, timezone.now()),
                fresh.upload_started_at is not None,
            )
        )

    provider_batches.on_submit = at_the_upload

    run_submit(backfill)

    assert seen == [(3, 3, True)]  # held, counted by the cap and the upload marked: the provider
    backfill.refresh_from_db()  # is awaited with the requests already counted
    assert backfill.reserved_requests == 0 and _batch_calls() == 3  # accepted: now call rows
    assert selectors.cap_used_today(credential_id, timezone.now()) == 3  # counted once


@pytest.mark.django_db(transaction=True)
def test_two_submissions_of_one_credential_never_overshoot_its_cap(
    owner: Membership,
    product: Product,
    provider_batches: FakeBatches,
    monkeypatch: pytest.MonkeyPatch,
    race: Race,
) -> None:
    model = vendor(owner, cap=4)
    second = create_campaign(actor=owner, product=product, name="Second")
    past_a = scored_past(owner, product, [INTERESTED] * 4)
    past_b = scored_past(owner, product, [INTERESTED] * 4, campaign=second, phone_base=48000)
    first = begin(owner, model, past_a, mode="provider_batch")  # cap left 4 >= 4
    other = begin(owner, model, past_b, mode="provider_batch")  # nothing reserved: 4 >= 4 again
    real = call_path.cap_left_today

    def read_together(credential: object) -> int:
        race.hold()  # both are at the cap read at once, unless the lock keeps one out
        return real(credential)  # type: ignore[arg-type]

    monkeypatch.setattr(call_path, "cap_left_today", read_together)

    def submit(backfill: Backfill) -> Callable[[], str]:
        def run() -> str:
            with remote_calls(allowed=True):
                return submit_provider_batch(backfill.pk)

        return run

    outcomes = race.run(submit(first), submit(other))

    kinds = sorted(type(o).__name__ if isinstance(o, BaseException) else str(o) for o in outcomes)
    assert kinds == ["LlmDailyCapReachedError", "submitted"]
    assert sum(len(sent) for sent in provider_batches.submitted) == 4  # never 8
    assert selectors.cap_used_today(cast(uuid.UUID, model.credential_id), timezone.now()) == 4
    assert race.lock_waits == 1  # the second waited on the credential's lock for the first


# ---- never sent twice ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "failure",
    [errors.LlmTimeoutError(), errors.LlmProviderError(), errors.LlmInvalidOutputError()],
    ids=["timeout", "server_error", "unreadable_answer"],
)
def test_an_upload_whose_outcome_is_unknown_is_never_sent_again(
    owner: Membership, product: Product, provider_batches: FakeBatches, failure: errors.LlmCallError
) -> None:
    backfill, _, _ = batch(owner, product, TEXTS[:2])
    provider_batches.lose_answer = failure  # the provider took the batch, and its answer was lost

    with pytest.raises(tasks.ShadowScoringFailedError):
        run_submit(backfill)

    backfill.refresh_from_db()
    assert backfill.status == BackfillStatus.FAILED
    assert backfill.error_code == "provider_batch_submit_unknown"
    assert backfill.provider_batch_id == "" and backfill.upload_started_at is not None
    assert backfill.completed_at is not None and backfill.failed == backfill.total == 2
    assert {i.status for i in BackfillItem.objects.filter(backfill=backfill)} == {
        BackfillItemStatus.FAILED
    }
    # a rerun of the job (a stalled-job retry, the next tick of the poller) sends no second one
    run_submit(backfill, attempts=1)
    with remote_calls(allowed=True):
        poll_provider_batches()
    assert provider_batches.calls == ["submit"] and len(provider_batches.submitted) == 1


@pytest.mark.parametrize(
    "refusal",
    [errors.LlmAuthError(), errors.LlmRateLimitedError(retry_after=1), errors.LlmRejectedError()],
    ids=["auth", "rate_limited", "rejected"],
)
def test_a_refusal_took_nothing_so_the_upload_is_not_marked_unknown(
    owner: Membership, product: Product, provider_batches: FakeBatches, refusal: errors.LlmCallError
) -> None:
    backfill, _, _ = batch(owner, product, TEXTS[:2])
    provider_batches.fail_with = refusal

    with pytest.raises(tasks.ShadowScoringFailedError):
        run_submit(backfill)

    backfill.refresh_from_db()
    assert backfill.upload_started_at is None
    assert backfill.error_code != "provider_batch_submit_unknown"


def test_a_worker_that_died_mid_upload_is_settled_unknown_not_submitted_again(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, _ = batch(owner, product, TEXTS[:2])
    Backfill.objects.filter(pk=backfill.pk).update(  # the upload started, and the worker is gone
        upload_started_at=timezone.now() - timedelta(minutes=20),
        submitting_until=timezone.now() - timedelta(minutes=5),
    )

    with remote_calls(allowed=True):
        report = poll_provider_batches()  # the poller finds an unsubmitted, unleased backfill

    backfill.refresh_from_db()
    assert report.settled == 1 and report.requeued == 0
    assert (backfill.status, backfill.error_code) == (
        BackfillStatus.FAILED,
        "provider_batch_submit_unknown",
    )
    run_submit(backfill)  # the original job, still waiting, submits nothing
    assert provider_batches.submitted == [] and provider_batches.calls == []


def test_a_submission_found_with_its_upload_marked_and_no_batch_is_settled_unknown(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, _ = batch(owner, product, TEXTS[:2])
    Backfill.objects.filter(pk=backfill.pk).update(upload_started_at=timezone.now())

    with remote_calls(allowed=True):
        assert submit_provider_batch(backfill.pk) == "settled"

    backfill.refresh_from_db()
    assert backfill.error_code == "provider_batch_submit_unknown"
    assert provider_batches.calls == []


# ---- left out when covered ------------------------------------------------------------------


def test_a_communication_with_a_waiting_live_shadow_job_is_not_sent(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    """A live rule for the version and style has a job waiting for the call: it is that job's to
    score, and a batch request as well would be paid for twice."""
    model = vendor(owner)
    first = scored_past(owner, product, [INTERESTED])  # before the live rule: no job
    shadow(owner, default_campaign(product), model)
    later = scored_past(owner, product, [REFUSED_TEXT, INTERESTED], phone_base=48000)
    assert len(waiting_jobs()) == 2  # the live jobs of the two later calls
    backfill = begin(owner, model, first, mode="provider_batch")  # the range holds all three
    assert backfill.total == 3

    run_submit(backfill)

    assert provider_batches.keys == [str(first.calls[0].pk)]  # the other two are the live jobs'
    statuses = {
        i.communication_id: i.status for i in BackfillItem.objects.filter(backfill=backfill)
    }
    assert {statuses[c.pk] for c in later.calls} == {BackfillItemStatus.SKIPPED}
    assert statuses[first.calls[0].pk] == BackfillItemStatus.SENT
    backfill.refresh_from_db()
    assert (backfill.total, backfill.done) == (3, 2)


def test_a_communication_that_got_a_row_since_the_start_is_not_sent(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, past, model = batch(owner, product, TEXTS)
    communication = past.calls[1]
    verdict = LlmVerdict(
        answer=ANSWER,
        grounding=ground([], ""),
        truncated=False,
        provider="anthropic",
        provider_model=ANTHROPIC_HOST,
        prompt_version=prompt.PROMPT_VERSION,
    )
    with remote_calls(allowed=True):  # a live rule's job wrote the row meanwhile
        assert shadow_service.store_batched(communication, model, backfill, verdict) == "scored"
    assert set(shadow_rows(model)) == {communication.pk}

    run_submit(backfill)

    assert sorted(provider_batches.keys) == sorted(
        str(c.pk) for c in (past.calls[0], past.calls[2])
    )
    assert selectors.shadowed_among([communication.pk], model.pk, "") == {communication.pk}
    backfill.refresh_from_db()
    assert (backfill.total, backfill.done) == (3, 1)  # the covered one needs nothing


# ---- a cancel is the highest-priority job -------------------------------------------------------


def test_a_cancel_is_queued_at_the_highest_priority_behind_no_backfill_job(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, _ = submitted(owner, product, TEXTS[:2], provider_batches)

    cancel_backfill(actor=owner, backfill_id=backfill.pk)

    jobs = waiting_jobs(CANCEL)
    assert [(j.priority, j.queue_name) for j in jobs] == [(200, "llm")]
    assert jobs[0].priority > shadow_service.BACKFILL_PRIORITY

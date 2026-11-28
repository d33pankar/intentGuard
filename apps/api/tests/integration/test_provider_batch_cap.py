"""What a provider batch holds of a credential's daily cap (ADR-0036, slice 4.11, fix round 2),
on a fake batch client.

The requests of a batch are **held** on their backfill before the upload (`reserved_requests`),
counted by the cap (`selectors.cap_used_today`) with the day's calls, and become `backfill_batch`
call rows only when the provider accepts the batch: `communications_llmcall` is append-only, so a
row written for an upload the provider refused could never be taken back. Then:

- a refused upload's retry **reuses** its hold and never holds twice (a 429 then a success
  counted 6 rows for 3 accepted requests);
- a backfill that settles without an upload, or is cancelled before one, **releases** it (two
  uploads refused with a 401, which took nothing, emptied a cap of 6, and every live call was
  refused for the rest of the UTC day);
- an upload whose outcome is unknown **keeps** its hold, counted for the day it was made;
- the hold counts against other submissions and against live calls while it stands.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import Path
from typing import cast

import pytest
from django.utils import timezone

from intentguard.catalog.models import Product
from intentguard.catalog.services import create_campaign
from intentguard.communications import selectors
from intentguard.communications.models import Backfill, BackfillStatus, LlmCall, LlmCallPurpose
from intentguard.communications.services import cancel_backfill
from intentguard.communications.services import llm as call_path
from intentguard.communications.services import shadow as shadow_service
from intentguard.orgs.models import Membership
from intentguard.scoring.llm import errors, prompt
from intentguard.scoring.llm.grounding import ground
from intentguard.scoring.llm.scorer import LlmVerdict
from intentguard.worker import tasks
from support.backfills import INTERESTED, begin, scored_past
from support.provider_batches import (
    ANSWER,
    REFUSED_TEXT,
    FakeBatches,
    batch,
    run_submit,
    vendor,
)
from support.shadow import model_cache

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.usefixtures("llm_enabled", "clean_queue"),
]

TEXTS = [INTERESTED, REFUSED_TEXT, INTERESTED]


@pytest.fixture(autouse=True)
def _cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return model_cache(monkeypatch, tmp_path)


def _rows() -> int:
    return LlmCall.objects.filter(purpose=LlmCallPurpose.BACKFILL_BATCH).count()


def _used(backfill_model_credential: object) -> int:
    return selectors.cap_used_today(cast(uuid.UUID, backfill_model_credential), timezone.now())


def _live_call_is_refused(model: object) -> bool:
    """Whether a live call of the version would be refused by the day's cap."""
    try:
        call_path._checked(model, LlmCallPurpose.SHADOW)  # type: ignore[arg-type]
    except errors.LlmDailyCapReachedError:
        return True
    return False


# ---- a refused upload's retry reuses its hold ------------------------------------------------


def test_a_rate_limited_upload_retried_counts_its_requests_once(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, model = batch(owner, product, TEXTS)
    credential_id = model.credential_id
    provider_batches.fail_with = errors.LlmRateLimitedError(retry_after=1)

    with pytest.raises(tasks.ShadowScoringFailedError):
        run_submit(backfill)  # a 429: the provider took nothing, and a retry follows

    backfill.refresh_from_db()
    assert (backfill.reserved_requests, _rows(), _used(credential_id)) == (3, 0, 3)
    run_submit(backfill, attempts=1)  # the retry: accepted

    backfill.refresh_from_db()
    assert sum(len(sent) for sent in provider_batches.submitted) == 3
    assert (backfill.reserved_requests, _rows(), _used(credential_id)) == (0, 3, 3)  # once


def test_a_retry_holds_only_what_it_adds_never_the_same_requests_twice(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    """With a cap of 3 and 3 requests held by the refused attempt, a retry that asked the cap
    for 3 again would find none left."""
    model = vendor(owner, cap=3)
    past = scored_past(owner, product, TEXTS)
    backfill = begin(owner, model, past, mode="provider_batch")
    provider_batches.fail_with = errors.LlmRateLimitedError(retry_after=1)

    with pytest.raises(tasks.ShadowScoringFailedError):
        run_submit(backfill)
    run_submit(backfill, attempts=1)

    backfill.refresh_from_db()
    assert backfill.provider_batch_id == "batch-1" and _rows() == 3


def test_a_retry_whose_batch_shrank_holds_the_smaller_batch(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, past, model = batch(owner, product, TEXTS)
    provider_batches.fail_with = errors.LlmRateLimitedError(retry_after=1)
    with pytest.raises(tasks.ShadowScoringFailedError):
        run_submit(backfill)
    # a live rule's job wrote a row for the second call meanwhile: it is not sent
    verdict = LlmVerdict(
        answer=ANSWER,
        grounding=ground([], ""),
        truncated=False,
        provider="anthropic",
        provider_model="claude-test",
        prompt_version=prompt.PROMPT_VERSION,
    )
    assert shadow_service.store_batched(past.calls[1], model, backfill, verdict) == "scored"

    run_submit(backfill, attempts=1)

    backfill.refresh_from_db()
    assert provider_batches.keys and len(provider_batches.keys) == 2
    assert (backfill.reserved_requests, _rows()) == (0, 2)


def test_a_hold_of_an_earlier_day_is_made_again_against_today(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    model = vendor(owner, cap=3)
    past = scored_past(owner, product, TEXTS)
    backfill = begin(owner, model, past, mode="provider_batch")
    provider_batches.fail_with = errors.LlmRateLimitedError(retry_after=1)
    with pytest.raises(tasks.ShadowScoringFailedError):
        run_submit(backfill)
    Backfill.objects.filter(pk=backfill.pk).update(reserved_at=timezone.now() - timedelta(days=1))
    assert _used(model.credential_id) == 0  # yesterday's hold counts for nothing today

    run_submit(backfill, attempts=1)

    backfill.refresh_from_db()
    assert (backfill.reserved_requests, _rows()) == (0, 3)


# ---- released when no batch was accepted ------------------------------------------------------


def test_two_uploads_refused_for_good_give_the_cap_back_and_live_calls_go_through(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    model = vendor(owner, cap=6)
    second = create_campaign(actor=owner, product=product, name="Second")
    past_a = scored_past(owner, product, TEXTS)
    past_b = scored_past(owner, product, TEXTS, campaign=second, phone_base=48000)
    for past in (past_a, past_b):
        backfill = begin(owner, model, past, mode="provider_batch")
        provider_batches.fail_with = errors.LlmAuthError()  # a 401: the provider took nothing
        with pytest.raises(tasks.ShadowScoringFailedError):
            run_submit(backfill)
        backfill.refresh_from_db()
        assert (backfill.status, backfill.error_code) == (BackfillStatus.FAILED, "llm_auth")
        assert backfill.reserved_requests == 0 and backfill.reserved_at is None

    assert not provider_batches.submitted and _rows() == 0
    assert _used(model.credential_id) == 0
    assert not _live_call_is_refused(model)  # the day's cap is whole


def test_a_retry_that_runs_out_releases_the_hold(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, model = batch(owner, product, TEXTS)
    provider_batches.fail_with = errors.LlmRateLimitedError(retry_after=1)

    with pytest.raises(tasks.ShadowScoringFailedError):
        run_submit(backfill)
    assert _used(model.credential_id) == 3  # held for the retry
    provider_batches.fail_with = errors.LlmRateLimitedError(retry_after=1)
    with pytest.raises(tasks.ShadowScoringFailedError):
        run_submit(backfill, attempts=tasks.MAX_RETRIES)  # the job's last run

    backfill.refresh_from_db()
    assert backfill.status == BackfillStatus.FAILED and backfill.error_code == "llm_rate_limited"
    assert (backfill.reserved_requests, _used(model.credential_id), _rows()) == (0, 0, 0)


def test_a_cancel_before_any_upload_releases_what_a_retry_held(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, model = batch(owner, product, TEXTS)
    provider_batches.fail_with = errors.LlmRateLimitedError(retry_after=1)
    with pytest.raises(tasks.ShadowScoringFailedError):
        run_submit(backfill)
    assert _used(model.credential_id) == 3

    cancel_backfill(actor=owner, backfill_id=backfill.pk)

    backfill.refresh_from_db()
    assert (backfill.reserved_requests, _used(model.credential_id)) == (0, 0)


def test_a_backfill_that_fails_before_an_upload_never_held_anything(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    model = vendor(owner, cap=3)  # room for the 3 requests at the start
    past = scored_past(owner, product, TEXTS)
    backfill = begin(owner, model, past, mode="provider_batch", limit=3)
    # two calls of another use fell on the day after the start: the hold is refused
    LlmCall.objects.bulk_create(
        LlmCall(
            org=owner.org,
            credential_id=cast(uuid.UUID, model.credential_id),
            purpose=LlmCallPurpose.TEST,
            outcome="ok",
        )
        for _ in range(2)
    )

    with pytest.raises(tasks.ShadowScoringFailedError):
        run_submit(backfill, attempts=tasks.MAX_RETRIES)

    backfill.refresh_from_db()
    assert backfill.error_code == "llm_daily_cap_reached" and backfill.reserved_requests == 0
    assert provider_batches.submitted == []


# ---- kept when the outcome is unknown ---------------------------------------------------------


def test_an_upload_of_unknown_outcome_keeps_its_hold_for_the_day_it_was_made(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, model = batch(owner, product, TEXTS)
    provider_batches.lose_answer = errors.LlmTimeoutError()  # the provider may hold the batch

    with pytest.raises(tasks.ShadowScoringFailedError):
        run_submit(backfill)

    backfill.refresh_from_db()
    assert backfill.error_code == "provider_batch_submit_unknown"
    assert (backfill.reserved_requests, _rows(), _used(model.credential_id)) == (3, 0, 3)
    Backfill.objects.filter(pk=backfill.pk).update(reserved_at=timezone.now() - timedelta(days=1))
    assert _used(model.credential_id) == 0  # the next UTC day starts whole


# ---- the hold counts while it stands ----------------------------------------------------------


def test_a_hold_counts_against_another_backfill_and_against_live_calls(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    model = vendor(owner, cap=4)
    second = create_campaign(actor=owner, product=product, name="Second")
    past_a = scored_past(owner, product, TEXTS)
    past_b = scored_past(owner, product, TEXTS, campaign=second, phone_base=48000)
    first = begin(owner, model, past_a, mode="provider_batch")
    other = begin(owner, model, past_b, mode="provider_batch")
    provider_batches.fail_with = errors.LlmRateLimitedError(retry_after=1)
    with pytest.raises(tasks.ShadowScoringFailedError):
        run_submit(first)  # holds 3 of 4 for its retry
    assert not _live_call_is_refused(model)  # 3 of 4: one live call still fits

    with pytest.raises(tasks.ShadowScoringFailedError):
        run_submit(other, attempts=tasks.MAX_RETRIES)  # 3 more would pass the cap

    other.refresh_from_db()
    assert other.error_code == "llm_daily_cap_reached" and other.reserved_requests == 0
    assert _used(model.credential_id) == 3  # the first's hold stands
    LlmCall.objects.create(
        org=owner.org,
        credential_id=cast(uuid.UUID, model.credential_id),
        model_version_id=model.pk,
        communication_id=past_a.calls[0].pk,
        purpose=LlmCallPurpose.SHADOW,
        outcome="ok",
    )
    assert _live_call_is_refused(model)  # 3 held + 1 call: the day is full

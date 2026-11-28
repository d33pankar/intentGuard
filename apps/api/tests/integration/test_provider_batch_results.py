"""Backfills through a provider's batch interface, polling and results (ADR-0036, slice 4.11),
on a fake batch client: no SDK, no request.

- Polling: nothing changes while the provider works; results come back in any order and are
  stored by the key they were submitted under, through the path `score_shadow` writes by, and
  only for a request this batch was sent for; `errored`, `expired` and `canceled` requests,
  refusals, answers that broke their schema and requests nobody answered settle as failed with
  fixed codes; a batch the provider failed or let expire settles the backfill failed.
- Revocation between the submission and the results: nothing is read once a credential or its
  host's consent is gone, and an answer that arrives after one is discarded.
- Cancelling: the provider is asked, and what it had already processed is stored.
- The poller and the permit; nothing a result holds reaches a log.
"""

from __future__ import annotations

import random
import uuid
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest
from django.utils import timezone
from procrastinate.contrib.django import app

from conftest import RenderedLogs
from intentguard.catalog.models import Product
from intentguard.communications.models import (
    Backfill,
    BackfillItem,
    BackfillItemStatus,
    BackfillStatus,
)
from intentguard.communications.services import (
    LLM_QUEUE,
    POLL_TASK,
    batch_poll,
    cancel_backfill,
    poll_provider_batches,
    remote_calls,
)
from intentguard.modelregistry.services import set_status
from intentguard.orgs.models import Membership
from intentguard.orgs.services import revoke_consent, revoke_credential
from intentguard.scoring.llm import batch as batch_api
from intentguard.scoring.llm import errors
from intentguard.scoring.llm.schema import LlmAnswer
from intentguard.worker import tasks
from support.backfills import INTERESTED, OPT_OUT, scored_past, waiting_jobs
from support.llm import ANTHROPIC_HOST
from support.provider_batches import (
    ANSWER,
    REFUSED_TEXT,
    SUBMIT,
    FakeBatches,
    answered,
    batch,
    broken,
    declined,
    ended_as,
    job_context,
    run_poll,
    run_submit,
    shadow_rows,
    submitted,
    transcript_of,
)
from support.shadow import model_cache

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.usefixtures("llm_enabled", "clean_queue"),
]

# Put together here, so no source line holds them whole.
RATIONALE_CANARY = "marmalade" + "rationale" + "6612"
TEXT_CANARY = "quokka" + "marmalade" + "4417"


@pytest.fixture(autouse=True)
def _cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return model_cache(monkeypatch, tmp_path)


def _revoking(owner: Membership) -> Callable[[], None]:
    """A hook that revokes the owner's consent for the vendor's host."""

    def revoke() -> None:
        revoke_consent(actor=owner, host=ANTHROPIC_HOST)

    return revoke


# ---- polling and results -------------------------------------------------------------------


def test_nothing_changes_while_the_provider_works(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, model = submitted(owner, product, [INTERESTED, REFUSED_TEXT], provider_batches)
    provider_batches.state = batch_api.IN_PROGRESS

    run_poll()

    backfill.refresh_from_db()
    assert backfill.status == BackfillStatus.RUNNING and backfill.last_polled_at is not None
    assert (backfill.done, backfill.failed, backfill.completed_at) == (0, 0, None)
    assert shadow_rows(model) == {} and provider_batches.calls == ["submit", "status"]


def _answer(index: int) -> LlmAnswer:
    """A distinct answer for each communication: the row it lands in shows whose it was."""
    interested = round(0.05 + 0.07 * index, 2)
    return LlmAnswer(
        label="INTERESTED" if interested >= 0.5 else "DISENGAGED",
        p_interested=interested,
        p_uncertain=0.0,
        p_disengaged=round(1 - interested, 2),
        rationale=f"Answer {index}.",
        quotes=[],
    )


def test_results_in_any_order_are_stored_by_key_and_what_failed_settles_with_its_code(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    texts = [INTERESTED if n % 2 else REFUSED_TEXT for n in range(10)]
    backfill, past, model = submitted(owner, product, texts, provider_batches)
    calls = past.calls
    items = [answered(calls[n].pk, _answer(n)) for n in (0, 3, 6)]
    items += [ended_as(calls[1].pk, batch_api.ERRORED), ended_as(calls[2].pk, batch_api.ERRORED)]
    items += [
        ended_as(calls[4].pk, batch_api.EXPIRED_ITEM),
        ended_as(calls[5].pk, batch_api.CANCELED),
    ]
    items += [declined(calls[7].pk), broken(calls[8].pk)]  # calls[9]: nobody answered
    items += [
        answered(calls[0].pk, _answer(9)),  # a second answer for a key: ignored
        answered("not-a-communication-id"),
        answered(uuid.uuid4()),  # a key this backfill did not submit
    ]
    random.Random(7).shuffle(items)  # noqa: S311 - a fixed order, not a secret
    provider_batches.state = batch_api.ENDED
    provider_batches.items = items

    run_poll()

    backfill.refresh_from_db()
    rows = shadow_rows(model)
    assert set(rows) == {calls[0].pk, calls[3].pk, calls[6].pk}
    for n in (3, 6):  # each answer in its own communication's row, whatever the order
        assert rows[calls[n].pk].score == pytest.approx(_answer(n).score)
    # two answers came for the first call: the first read stands, the second is ignored
    first = rows[calls[0].pk].score
    assert first in (pytest.approx(_answer(0).score), pytest.approx(_answer(9).score))
    assert (backfill.status, backfill.done, backfill.failed) == (BackfillStatus.COMPLETED, 3, 7)
    assert backfill.completed_at is not None
    assert backfill.error_code == "provider_batch_item_errored"  # the commonest of the failures
    assert provider_batches.calls[-1] == "results"


@pytest.mark.parametrize(
    ("result", "code"),
    [
        (declined, "llm_refused"),
        (broken, "llm_invalid_output"),
        (lambda key: ended_as(key, batch_api.EXPIRED_ITEM), "provider_batch_item_expired"),
        (lambda key: ended_as(key, batch_api.ERRORED), "provider_batch_item_errored"),
        (lambda key: ended_as(key, batch_api.CANCELED), "provider_batch_item_canceled"),
    ],
)
def test_each_failure_has_its_own_code(
    owner: Membership,
    product: Product,
    provider_batches: FakeBatches,
    result: Callable[[uuid.UUID], batch_api.BatchItem],
    code: str,
) -> None:
    backfill, past, model = submitted(owner, product, [INTERESTED], provider_batches)
    provider_batches.state = batch_api.ENDED
    provider_batches.items = [result(past.calls[0].pk)]

    run_poll()

    backfill.refresh_from_db()
    assert (backfill.status, backfill.done, backfill.failed) == (BackfillStatus.COMPLETED, 0, 1)
    assert backfill.error_code == code and shadow_rows(model) == {}


def test_stored_results_carry_the_shadow_evidence_a_live_call_has(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    _, past, model = submitted(owner, product, [INTERESTED], provider_batches)
    provider_batches.state = batch_api.ENDED
    provider_batches.items = [answered(past.calls[0].pk)]

    run_poll()

    row = shadow_rows(model)[past.calls[0].pk]
    assert row.label and row.guard == "" and row.primary_id == past.calls[0].assessments.get().pk
    evidence = row.evidence
    assert evidence.llm is not None and evidence.llm.provider == "anthropic"
    assert evidence.llm.rationale == ANSWER.rationale
    assert evidence.llm.quotes == ["send me the details"]  # grounded against the text sent
    sent = transcript_of(provider_batches.submitted[0][0])
    assert "send me the details" in sent


@pytest.mark.parametrize(
    ("state", "code"),
    [(batch_api.EXPIRED, "provider_batch_expired"), (batch_api.FAILED, "provider_batch_failed")],
)
def test_a_whole_batch_that_failed_or_expired(
    owner: Membership,
    product: Product,
    provider_batches: FakeBatches,
    state: str,
    code: str,
) -> None:
    backfill, _, model = submitted(owner, product, [INTERESTED, REFUSED_TEXT], provider_batches)
    provider_batches.state = state

    run_poll()

    backfill.refresh_from_db()
    assert (backfill.status, backfill.error_code) == (BackfillStatus.FAILED, code)
    assert backfill.failed == backfill.total == 2 and backfill.done == 0
    assert shadow_rows(model) == {} and "results" not in provider_batches.calls


def test_a_batch_older_than_two_days_is_cancelled_and_given_up(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, _ = submitted(owner, product, [INTERESTED], provider_batches)
    Backfill.objects.filter(pk=backfill.pk).update(
        submitted_at=timezone.now() - timedelta(hours=49)
    )

    run_poll()

    backfill.refresh_from_db()
    assert (backfill.status, backfill.error_code) == (
        BackfillStatus.FAILED,
        "provider_batch_timeout",
    )
    assert provider_batches.cancelled == ["batch-1"]


def test_a_provider_error_while_polling_waits_for_the_next_tick_unless_it_is_final(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, _ = submitted(owner, product, [INTERESTED], provider_batches)
    provider_batches.fail_with = errors.LlmTimeoutError()

    run_poll()
    backfill.refresh_from_db()
    assert backfill.status == BackfillStatus.RUNNING and backfill.completed_at is None

    provider_batches.fail_with = errors.LlmAuthError()
    run_poll()
    backfill.refresh_from_db()
    assert (backfill.status, backfill.error_code) == (BackfillStatus.FAILED, "llm_auth")


def test_a_poll_that_failed_after_storing_stores_again_and_counts_once(
    owner: Membership,
    product: Product,
    provider_batches: FakeBatches,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backfill, past, model = submitted(owner, product, [INTERESTED, REFUSED_TEXT], provider_batches)
    provider_batches.state = batch_api.ENDED
    provider_batches.items = [answered(call.pk) for call in past.calls]
    real = batch_poll._store_item
    stored: list[int] = []

    def store_then_crash(*args: object, **kwargs: object) -> str | None:
        if stored:
            raise RuntimeError("the database went away")
        stored.append(1)
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(batch_poll, "_store_item", store_then_crash)

    run_poll()  # one row stored and counted, then the crash: the next tick looks again
    backfill.refresh_from_db()
    assert len(shadow_rows(model)) == 1 and backfill.completed_at is None
    assert (backfill.done, backfill.failed) == (1, 0)

    monkeypatch.setattr(batch_poll, "_store_item", real)
    run_poll()  # the same results: the first is settled already and counts nothing again
    backfill.refresh_from_db()
    assert len(shadow_rows(model)) == 2
    assert (backfill.status, backfill.done, backfill.failed) == (BackfillStatus.COMPLETED, 2, 0)


def test_only_what_was_submitted_is_stored_and_a_foreign_id_displaces_nothing(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    """A result is matched to the batch's items, not to the organization's communications
    in range: the reviewer's probe stored an unsent communication and lost a sent one."""
    backfill, past, model = submitted(owner, product, [INTERESTED, REFUSED_TEXT], provider_batches)
    # a third communication in the same campaign and range that this batch was never sent for
    outsider = scored_past(owner, product, [INTERESTED], phone_base=49000).calls[0]
    provider_batches.state = batch_api.ENDED
    provider_batches.items = [
        answered(outsider.pk),
        answered(past.calls[0].pk),
        answered(past.calls[1].pk),
    ]

    run_poll()

    backfill.refresh_from_db()
    assert set(shadow_rows(model)) == {call.pk for call in past.calls}  # never the outsider
    assert (backfill.status, backfill.done, backfill.failed) == (BackfillStatus.COMPLETED, 2, 0)
    assert not BackfillItem.objects.filter(backfill=backfill, communication=outsider).exists()
    assert {i.status for i in BackfillItem.objects.filter(backfill=backfill)} == {
        BackfillItemStatus.DONE
    }


def test_a_result_for_an_item_not_sent_in_the_batch_changes_nothing(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    """An item a guard decided at once (never sent) is not stored from a stray result either."""
    backfill, past, model = batch(owner, product, [INTERESTED, OPT_OUT])
    run_submit(backfill)
    provider_batches.state = batch_api.ENDED
    provider_batches.items = [answered(past.calls[0].pk), answered(past.calls[1].pk)]

    run_poll()

    rows = shadow_rows(model)
    assert rows[past.calls[1].pk].guard == "opt_out"  # the guard's row, not the stray answer's
    assert rows[past.calls[0].pk].guard == ""
    backfill.refresh_from_db()
    assert (backfill.done, backfill.failed) == (2, 0)


# ---- revocation between the submission and the results -------------------------------------


def test_a_revoked_credential_means_the_batch_is_not_read(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, past, model = submitted(owner, product, [INTERESTED], provider_batches)
    provider_batches.state = batch_api.ENDED
    provider_batches.items = [answered(past.calls[0].pk)]
    revoke_credential(actor=owner, credential_id=model.credential_id)  # type: ignore[arg-type]
    calls_before = list(provider_batches.calls)

    run_poll()

    backfill.refresh_from_db()
    assert (backfill.status, backfill.error_code) == (
        BackfillStatus.FAILED,
        "llm_credential_revoked",
    )
    assert provider_batches.calls == calls_before and shadow_rows(model) == {}


def test_revoked_consent_means_the_batch_is_not_read(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, past, model = submitted(owner, product, [INTERESTED], provider_batches)
    provider_batches.state = batch_api.ENDED
    provider_batches.items = [answered(past.calls[0].pk)]
    revoke_consent(actor=owner, host=ANTHROPIC_HOST)
    calls_before = list(provider_batches.calls)

    run_poll()

    backfill.refresh_from_db()
    assert (backfill.status, backfill.error_code) == (BackfillStatus.FAILED, "llm_consent_missing")
    assert provider_batches.calls == calls_before and shadow_rows(model) == {}


def test_an_answer_that_arrives_after_a_revocation_is_discarded(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, past, model = submitted(owner, product, [INTERESTED, REFUSED_TEXT], provider_batches)
    provider_batches.state = batch_api.ENDED
    provider_batches.items = [answered(call.pk) for call in past.calls]
    provider_batches.on_results = _revoking(owner)

    run_poll()  # the consent is revoked while the results are being read

    backfill.refresh_from_db()
    assert shadow_rows(model) == {}  # the store path read consent again, and discarded each answer
    assert (backfill.status, backfill.done, backfill.failed) == (BackfillStatus.COMPLETED, 0, 2)
    assert backfill.error_code == "llm_consent_missing"


def test_a_disabled_version_is_not_read_into(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, past, model = submitted(owner, product, [INTERESTED], provider_batches)
    provider_batches.state = batch_api.ENDED
    provider_batches.items = [answered(past.calls[0].pk)]
    set_status(model=model, enable=False, reason="Withdrawn by the operator for the test.")

    run_poll()

    backfill.refresh_from_db()
    assert (backfill.status, backfill.error_code) == (BackfillStatus.FAILED, "model_disabled")
    assert shadow_rows(model) == {}


# ---- cancel --------------------------------------------------------------------------------


def test_cancelling_asks_the_provider_and_what_it_had_processed_is_stored(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, past, model = submitted(
        owner, product, [INTERESTED, REFUSED_TEXT, INTERESTED], provider_batches
    )

    cancelled = cancel_backfill(actor=owner, backfill_id=backfill.pk)
    assert cancelled.status == BackfillStatus.CANCELLED and cancelled.completed_at is None
    jobs = waiting_jobs("cancel_provider_batch")
    assert [(j.queue_name, j.args["backfill_id"]) for j in jobs] == [("llm", str(backfill.pk))]
    tasks.cancel_backfill_batch(job_context(), str(backfill.pk))
    assert provider_batches.cancelled == ["batch-1"]

    provider_batches.state = batch_api.CANCELLED
    provider_batches.items = [
        answered(past.calls[0].pk),  # the requests the provider had already processed
        ended_as(past.calls[1].pk, batch_api.CANCELED),
        ended_as(past.calls[2].pk, batch_api.CANCELED),
    ]
    run_poll()

    backfill.refresh_from_db()
    assert set(shadow_rows(model)) == {past.calls[0].pk}  # sent, so stored
    assert (backfill.status, backfill.done, backfill.failed) == (BackfillStatus.CANCELLED, 1, 2)
    assert backfill.completed_at is not None
    assert backfill.error_code == "provider_batch_item_canceled"


def test_the_poll_leaves_a_cancelled_batch_open_until_the_provider_ends_it(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, _ = submitted(owner, product, [INTERESTED], provider_batches)
    cancel_backfill(actor=owner, backfill_id=backfill.pk)
    provider_batches.state = batch_api.IN_PROGRESS  # cancelling

    run_poll()

    backfill.refresh_from_db()
    assert backfill.status == BackfillStatus.CANCELLED and backfill.completed_at is None


# ---- the poller and the permit -----------------------------------------------------------


def test_an_unsubmitted_backfill_whose_job_died_is_queued_again(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, _ = batch(owner, product, [INTERESTED])
    from intentguard.core.queue import drop_waiting

    drop_waiting(SUBMIT, backfill_id=str(backfill.pk))  # the job is gone
    Backfill.objects.filter(pk=backfill.pk).update(
        submitting_until=timezone.now() - timedelta(minutes=1)  # and so is its lease
    )

    with remote_calls(allowed=True):
        report = poll_provider_batches()

    assert report.requeued == 1 and len(waiting_jobs(SUBMIT)) == 1
    with remote_calls(allowed=True):
        assert poll_provider_batches().requeued == 0  # one waiting job per backfill


def test_an_unsubmitted_backfill_under_a_lease_is_left_alone(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, _ = batch(owner, product, [INTERESTED])
    from intentguard.core.queue import drop_waiting

    drop_waiting(SUBMIT, backfill_id=str(backfill.pk))
    Backfill.objects.filter(pk=backfill.pk).update(
        submitting_until=timezone.now() + timedelta(minutes=5)
    )

    with remote_calls(allowed=True):
        assert poll_provider_batches().requeued == 0
    assert waiting_jobs(SUBMIT) == []


def test_only_a_job_of_the_llm_queue_may_poll_or_submit(
    owner: Membership, product: Product, provider_batches: FakeBatches
) -> None:
    backfill, _, _ = batch(owner, product, [INTERESTED])

    with pytest.raises(errors.LlmWrongQueueError):
        poll_provider_batches()  # no permit: a shell, a script, a job of another queue
    with pytest.raises(errors.LlmWrongQueueError):
        tasks.poll_backfill_batches(job_context(queue="default"), 0)
    with pytest.raises(tasks.ShadowScoringFailedError):
        tasks.submit_backfill_batch(job_context(queue="shadow"), str(backfill.pk))

    assert provider_batches.calls == []
    assert POLL_TASK == "poll_provider_batches"
    task = app.tasks[POLL_TASK]
    assert task.queue == LLM_QUEUE and task.lock == POLL_TASK


def test_the_poll_is_a_periodic_job_every_five_minutes_on_the_llm_queue() -> None:
    periodic = {
        entry.task.name: entry.cron for entry in app.periodic_registry.periodic_tasks.values()
    }
    assert periodic[POLL_TASK] == "*/5 * * * *"
    assert app.tasks[POLL_TASK].queue == LLM_QUEUE


# ---- nothing a result holds is logged ------------------------------------------------------


def test_no_result_text_reaches_a_log(
    owner: Membership, product: Product, provider_batches: FakeBatches, rendered_logs: RenderedLogs
) -> None:
    backfill, past, model = batch(
        owner, product, [f"Agent: Any interest? Customer: Yes, send me the {TEXT_CANARY} details."]
    )
    answer = ANSWER.model_copy(update={"rationale": RATIONALE_CANARY, "quotes": [TEXT_CANARY]})

    run_submit(backfill)
    provider_batches.state = batch_api.ENDED
    provider_batches.items = [answered(past.calls[0].pk, answer)]
    run_poll()

    row = shadow_rows(model)[past.calls[0].pk]
    assert RATIONALE_CANARY in str(row.evidence.llm.rationale)  # type: ignore[union-attr]
    assert rendered_logs.named("backfill_submitted") and rendered_logs.named(
        "backfill_results_stored"
    )
    for canary in (TEXT_CANARY, RATIONALE_CANARY, "send me the"):
        assert canary not in rendered_logs.text, canary
    stored = rendered_logs.named("backfill_results_stored")[0]
    assert set(stored) >= {"backfill_id", "stored", "not_stored", "by_code"}

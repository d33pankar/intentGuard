"""A stop never waits for the `llm-worker` (ADR-0036, fix rounds 2 and 3).

An LLM version's job goes to the `llm` queue only when it will call the provider. An
opt-out and a bare reply are decided by the guards, which come first and call nothing, so
at ingest, where the text is in hand and the guards are asked once (their cost bounded:
`test_opt_out_rule.py`), their jobs stay on the decision path's `scoring` queue at their
usual priority: a tarpit endpoint that holds every `llm` slot cannot hold up a customer's
stop. Every later queueing of an LLM-pinned communication (the batch sweep, `retry_batch`,
`retry_failed_scoring`) routes by SQL alone, by its version: no text is read and no guard
is asked inside the request and the transaction that hold the row locks, and a text a guard
decides that lands on `llm` is decided there with no call. An LLM shadow of a call a guard
decided stays on `llm` and sends nothing: the guard comes first there too.

Transactional: the real worker runs on connections of its own."""

from __future__ import annotations

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from procrastinate.contrib.django.models import ProcrastinateJob

from intentguard.catalog.models import Product
from intentguard.catalog.services import create_campaign, create_shadow_rule
from intentguard.communications import selectors
from intentguard.communications.models import (
    BatchRecord,
    Communication,
    CommunicationStatus,
    LlmCall,
    ShadowAssessment,
)
from intentguard.communications.services import (
    LLM_QUEUE,
    SCORING_QUEUE,
    BatchDefaults,
    IngestRequest,
    create_batch,
    ingest,
    ingest_record,
    mark_failed,
    retry_batch,
    retry_failed_scoring,
    sweep_batches,
)
from intentguard.communications.services.ingestion import routed_remote
from intentguard.decisions.models import Decision
from intentguard.domain.batch_files import RecordFields
from intentguard.domain.guards import V1, GuardSet
from intentguard.orgs.models import Membership
from intentguard.scoring import pipeline
from intentguard.worker.tasks import MAIN_QUEUES, SHADOW_QUEUES
from support.batches import record
from support.llm import Provider, consent, credential, llm_model
from support.models import promoted
from support.worker import run_worker_once

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("llm_enabled", "clean_queue", "product"),
]

OPT_OUT = "Agent: Any interest? Customer: No. Please stop calling me, take me off your list."
BARE = "Agent: Can you hear me? Customer: Yes."
JUDGED = "Agent: Shall I send the card details? Customer: Yes, send me the details."
SINGLE, BATCHED = 100, 50  # ADR-0025's scoring priorities


def _deciding(owner: Membership) -> None:
    consent(owner)
    promoted(owner, llm_model(owner, credential(owner)))


def _llm_call(owner: Membership, text: str, phone: str) -> Communication:
    return ingest(
        actor=owner,
        request=IngestRequest(text=text, product_code="gold-card", phone=phone, model="acme-llm"),
    ).communication


def _job(communication: Communication) -> ProcrastinateJob:
    job: ProcrastinateJob = ProcrastinateJob.objects.get(
        args={"communication_id": str(communication.pk)}, task_name="score_communication"
    )
    return job


def _where(communication: Communication) -> tuple[str, int]:
    job = _job(communication)
    return job.queue_name, job.priority


# ---- ingest ---------------------------------------------------------------------------------


def test_an_llm_pinned_opt_out_is_decided_by_the_main_worker_with_no_call(
    owner: Membership, provider: Provider
) -> None:
    _deciding(owner)
    stop = _llm_call(owner, OPT_OUT, "+91 98765 40301")

    assert _where(stop) == (SCORING_QUEUE, SINGLE)
    run_worker_once(MAIN_QUEUES)  # the decision path's worker: it alone is running

    stored = Communication.objects.get(pk=stop.pk)
    assert stored.status == CommunicationStatus.SCORED
    assessment = stored.assessments.get()
    assert (
        assessment.guard == "opt_out"
        and assessment.model_version_id == stop.requested_model_version_id
    )
    assert Decision.objects.get(scored_communication_id=stop.pk).to_stop is True
    assert provider.requests == [] and not LlmCall.objects.exists()
    # the communication's own jobs: the periodic `poll_provider_batches` lives on this queue and
    # a worker that crosses a `*/5` tick queues it, so the queue as a whole is not the question
    assert not ProcrastinateJob.objects.filter(
        queue_name=LLM_QUEUE, args__communication_id=str(stop.pk)
    ).exists()


def test_an_llm_pinned_bare_reply_goes_to_scoring_too(
    owner: Membership, provider: Provider
) -> None:
    _deciding(owner)
    bare = _llm_call(owner, BARE, "+91 98765 40302")

    assert _where(bare) == (SCORING_QUEUE, SINGLE)
    run_worker_once(MAIN_QUEUES)

    assessment = Communication.objects.get(pk=bare.pk).assessments.get()
    assert assessment.guard == "bare_reply" and assessment.insufficient_signal
    assert provider.requests == [] and not LlmCall.objects.exists()


def test_an_llm_pinned_ordinary_text_is_queued_on_llm_and_only_it_calls(
    owner: Membership, provider: Provider
) -> None:
    _deciding(owner)
    judged = _llm_call(owner, JUDGED, "+91 98765 40303")

    assert _where(judged) == (LLM_QUEUE, SINGLE)
    run_worker_once(MAIN_QUEUES)
    assert Communication.objects.get(pk=judged.pk).status == CommunicationStatus.PENDING
    assert provider.requests == []
    run_worker_once((LLM_QUEUE,))

    assert Communication.objects.get(pk=judged.pk).status == CommunicationStatus.SCORED
    assert len(provider.requests) == 1


def test_a_stop_is_decided_while_the_llm_queue_is_wedged(
    owner: Membership, provider: Provider
) -> None:
    """Every `llm` slot held by a provider (no worker takes the queue at all): the stop
    still scores, and the ordinary text waits for its own worker, untouched."""
    _deciding(owner)
    judged = _llm_call(owner, JUDGED, "+91 98765 40304")
    stop = _llm_call(owner, OPT_OUT, "+91 98765 40305")

    run_worker_once(MAIN_QUEUES + SHADOW_QUEUES)

    assert Communication.objects.get(pk=stop.pk).status == CommunicationStatus.SCORED
    assert Communication.objects.get(pk=judged.pk).status == CommunicationStatus.PENDING
    assert _job(judged).status == "todo" and _job(judged).queue_name == LLM_QUEUE


def test_ingest_asks_the_guards_only_for_an_llm_version(
    owner: Membership, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A local version's text is not read by a guard for routing: nothing asks."""
    _deciding(owner)
    llm = _llm_call(owner, JUDGED, "+91 98765 40306").requested_model_version
    local = ingest(
        actor=owner,
        request=IngestRequest(text=JUDGED, product_code="gold-card", phone="+91 98765 40307"),
    ).communication.requested_model_version
    asked: list[str | None] = []
    real = pipeline.needs_model

    def spying(text: str | None, guards: GuardSet) -> bool:
        asked.append(text)
        assert guards is V1  # the configured set, `v1` unless GUARD_SET says another
        return real(text, guards)

    monkeypatch.setattr(pipeline, "needs_model", spying)

    assert routed_remote(local, JUDGED, V1) is False and asked == []
    assert routed_remote(llm, JUDGED, V1) is True and asked == [JUDGED]
    assert routed_remote(llm, OPT_OUT, V1) is False and routed_remote(llm, BARE, V1) is False
    assert routed_remote(llm, None, V1) is False  # purged: the job is skipped, nothing is sent
    assert routed_remote(None, JUDGED, V1) is False


# ---- a batch: the sweep and the retries -----------------------------------------------------


def _batch_of_two(owner: Membership) -> tuple[Communication, Communication]:
    """A processing batch of an LLM-pinned opt-out and an LLM-pinned ordinary text, both
    ingested (their scoring jobs queued)."""
    _deciding(owner)
    records = [
        RecordFields.model_validate(record(1, text=OPT_OUT, model="acme-llm")),
        RecordFields.model_validate(record(2, text=JUDGED, model="acme-llm")),
    ]
    batch = create_batch(actor=owner, defaults=BatchDefaults(), records=records, finalize=True)
    for row in BatchRecord.objects.filter(batch=batch).order_by("position"):
        ingest_record(row.pk)
    stop, judged = Communication.objects.filter(batch=batch).order_by("created_at")
    assert stop.text is not None and "stop calling" in stop.text
    return stop, judged


def test_a_batched_stop_keeps_its_batch_priority_on_scoring(owner: Membership) -> None:
    stop, judged = _batch_of_two(owner)

    assert _where(stop) == (SCORING_QUEUE, BATCHED)
    assert _where(judged) == (LLM_QUEUE, BATCHED)


def _ask_no_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever then runs, a guard asked for it fails the test."""

    def refused(*args: object, **kwargs: object) -> object:
        raise AssertionError("the guards were asked inside a retry or the sweep")

    for name in ("prepare", "needs_model", "decided_by_guard"):
        monkeypatch.setattr(pipeline, name, refused)


def test_the_sweep_routes_by_the_version_alone(
    owner: Membership, monkeypatch: pytest.MonkeyPatch
) -> None:
    stop, judged = _batch_of_two(owner)
    ProcrastinateJob.objects.filter(task_name="score_communication").delete()  # both orphaned
    _ask_no_guard(monkeypatch)

    report = sweep_batches()

    assert report.requeued_scoring == 2
    assert _where(stop) == (LLM_QUEUE, BATCHED)  # decided there by its guard, no call
    assert _where(judged) == (LLM_QUEUE, BATCHED)


def test_retry_batch_routes_by_the_version_alone(
    owner: Membership, monkeypatch: pytest.MonkeyPatch
) -> None:
    stop, judged = _batch_of_two(owner)
    ProcrastinateJob.objects.filter(task_name="score_communication").delete()
    for communication in (stop, judged):
        mark_failed(communication.pk, "llm_timeout")
    assert stop.batch_id is not None
    _ask_no_guard(monkeypatch)

    retry_batch(actor=owner, batch_id=stop.batch_id)

    assert _where(stop) == (LLM_QUEUE, BATCHED)
    assert _where(judged) == (LLM_QUEUE, BATCHED)


def test_the_operators_retry_routes_by_the_version_alone(
    owner: Membership, monkeypatch: pytest.MonkeyPatch
) -> None:
    _deciding(owner)
    stop = _llm_call(owner, OPT_OUT, "+91 98765 40308")
    bare = _llm_call(owner, BARE, "+91 98765 40309")
    judged = _llm_call(owner, JUDGED, "+91 98765 40310")
    ProcrastinateJob.objects.filter(task_name="score_communication").delete()
    for communication in (stop, bare, judged):
        mark_failed(communication.pk, "llm_timeout")
    _ask_no_guard(monkeypatch)

    assert retry_failed_scoring(org=owner.org) == {owner.org_id: 3}

    assert [_where(c) for c in (stop, bare, judged)] == [(LLM_QUEUE, SINGLE)] * 3


def test_a_retried_stop_that_lands_on_llm_is_decided_there_with_no_call(
    owner: Membership, provider: Provider
) -> None:
    """The one case SQL-only routing sends to `llm` that the guards would not: a stop the
    operator retries. The `llm-worker` runs the same pipeline, the guards first, so it
    decides it with no call and no provider is asked."""
    _deciding(owner)
    stop = _llm_call(owner, OPT_OUT, "+91 98765 40315")
    ProcrastinateJob.objects.filter(task_name="score_communication").delete()
    mark_failed(stop.pk, "llm_timeout")
    assert retry_failed_scoring(org=owner.org) == {owner.org_id: 1}
    assert _where(stop) == (LLM_QUEUE, SINGLE)

    run_worker_once((LLM_QUEUE,))

    stored = Communication.objects.get(pk=stop.pk)
    assert stored.status == CommunicationStatus.SCORED
    assert stored.assessments.get().guard == "opt_out"
    assert Decision.objects.get(scored_communication_id=stop.pk).to_stop is True
    assert provider.requests == [] and not LlmCall.objects.exists()


def test_the_routing_reads_no_text(owner: Membership) -> None:
    """One statement, over ids and versions: the text column is not selected, so a
    purged text and a 200,000-character one cost the same."""
    _deciding(owner)
    judged = _llm_call(owner, JUDGED, "+91 98765 40311")
    stop = _llm_call(owner, OPT_OUT, "+91 98765 40312")
    local = ingest(
        actor=owner,
        request=IngestRequest(text=JUDGED, product_code="gold-card", phone="+91 98765 40316"),
    ).communication
    Communication.objects.filter(pk=judged.pk).update(text=None)

    with CaptureQueriesContext(connection) as queries:
        found = selectors.remote_scored_ids([judged.pk, stop.pk, local.pk])

    assert found == {judged.pk, stop.pk}  # by version: the purged and the stop included
    assert len(queries) == 1
    assert '"communications_communication"."text"' not in queries[0]["sql"]


# ---- shadows --------------------------------------------------------------------------------


def test_an_llm_shadow_of_a_guard_decided_call_makes_no_call(
    owner: Membership, product: Product, provider: Provider
) -> None:
    """The primary was decided by a guard, so the LLM shadow decides it the same way, the
    guard first, and sends nothing: its job stays on the `llm` queue with its model's
    other jobs (the e2e journey reads that order), and the shadow worker, which may not
    call out, never takes it."""
    consent(owner)
    model = llm_model(owner, credential(owner))
    campaign = create_campaign(actor=owner, product=product, name="Shadowed")
    create_shadow_rule(actor=owner, campaign=campaign, model_version_id=model.pk)
    stop = ingest(
        actor=owner,
        request=IngestRequest(text=OPT_OUT, campaign_id=campaign.pk, phone="+91 98765 40313"),
    ).communication

    run_worker_once(MAIN_QUEUES)  # the baseline decides it, and defers the shadow

    (job,) = ProcrastinateJob.objects.filter(task_name="shadow_score")
    assert (job.queue_name, job.priority) == (LLM_QUEUE, 5)
    run_worker_once(SHADOW_QUEUES)
    assert not ShadowAssessment.objects.exists() and job.status == "todo"

    run_worker_once((LLM_QUEUE,))

    row = ShadowAssessment.objects.get()
    assert row.communication_id == stop.pk and row.model_version_id == model.pk
    assert row.guard == "opt_out" and row.opt_out_detected
    assert provider.requests == [] and not LlmCall.objects.exists()
    assert ProcrastinateJob.objects.get(pk=job.pk).status == "succeeded"

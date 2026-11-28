"""Where LLM calls run and what the real worker does with their outcomes (ADR-0036).

- A remote version's scoring and shadow jobs go to the `llm` queue: the decision path's
  worker never takes them, so a slow provider never holds a decision's slot, and a job of
  a remote version that landed elsewhere refuses to call and runs again on `llm`.
- The real worker retries only what a retry may fix, never sooner than its backoff
  whatever `Retry-After` says, an answer that broke its schema once, and an operator's
  refusal (the feature off) with backoff; a NUL in an answer costs one call, not four.
- An answer received after its consent or credential was revoked is discarded.

Transactional: the worker and the owner's revocations run on connections of their own.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable

import httpx
import pytest
from django.db import connection
from django.db.models.functions import Now
from django.test import override_settings
from django.utils import timezone
from procrastinate.contrib.django.models import ProcrastinateJob

from intentguard.catalog.services import create_campaign, create_shadow_rule
from intentguard.communications.models import (
    Communication,
    CommunicationStatus,
    LlmCall,
    ShadowAssessment,
)
from intentguard.communications.services import (
    LLM_QUEUE,
    SCORING_QUEUE,
    IngestRequest,
    ingest,
    remote_calls,
    retry_failed_scoring,
)
from intentguard.communications.services.ingestion import scoring_job
from intentguard.core import queue
from intentguard.decisions.models import Decision
from intentguard.decisions.services import process_communication
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs.models import Membership
from intentguard.orgs.services import revoke_consent, revoke_credential
from intentguard.scoring.llm import errors
from intentguard.worker.tasks import MAIN_QUEUES, SHADOW_QUEUES
from support.llm import ANSWER, HOST, Provider, completion, consent, credential, llm_model
from support.models import promoted
from support.worker import run_worker_once

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("llm_enabled", "clean_queue", "product"),
]

TEXT = "Agent: Shall I send the card details? Customer: Yes, send me the details."
SLOW = 3.0  # stands for a provider that takes a minute


def _deciding(owner: Membership) -> ModelVersion:
    consent(owner)
    return promoted(owner, llm_model(owner, credential(owner)))


def _llm_call(owner: Membership, phone: str = "+91 98765 40101") -> Communication:
    return ingest(
        actor=owner,
        request=IngestRequest(text=TEXT, product_code="gold-card", phone=phone, model="acme-llm"),
    ).communication


def _job(communication: Communication) -> ProcrastinateJob:
    job: ProcrastinateJob = ProcrastinateJob.objects.get(
        args={"communication_id": str(communication.pk)}
    )
    return job


def _due_in(job: ProcrastinateJob) -> float:
    row = ProcrastinateJob.objects.get(pk=job.pk)
    assert row.scheduled_at is not None
    return float((row.scheduled_at - timezone.now()).total_seconds())


# ---- queues --------------------------------------------------------------------------------


def test_the_decision_paths_worker_never_takes_an_llm_job(
    owner: Membership, provider: Provider
) -> None:
    """The local job is scored by the main worker at once, though the LLM job's provider
    takes seconds: the LLM job waits for its own worker; then the `llm` worker scores it,
    and only it calls the provider."""
    _deciding(owner)

    def slow(request: httpx.Request) -> httpx.Response:
        time.sleep(SLOW)
        return httpx.Response(200, json=completion())

    provider.handler = slow
    remote = _llm_call(owner)
    local = ingest(
        actor=owner,
        request=IngestRequest(text=TEXT, product_code="gold-card", phone="+91 98765 40102"),
    ).communication
    assert (_job(remote).queue_name, _job(local).queue_name) == (LLM_QUEUE, SCORING_QUEUE)

    started = time.monotonic()
    run_worker_once(MAIN_QUEUES)
    run_worker_once(SHADOW_QUEUES)

    assert time.monotonic() - started < SLOW
    assert Communication.objects.get(pk=local.pk).status == CommunicationStatus.SCORED
    assert Communication.objects.get(pk=remote.pk).status == CommunicationStatus.PENDING
    assert provider.requests == [] and _job(remote).status == "todo"

    run_worker_once((LLM_QUEUE,))

    assert Communication.objects.get(pk=remote.pk).status == CommunicationStatus.SCORED
    assert len(provider.requests) == 1


def test_a_shadowed_llms_jobs_go_to_the_llm_queue(owner: Membership, provider: Provider) -> None:
    from intentguard.catalog.models import Product

    consent(owner)
    model = llm_model(owner, credential(owner))
    campaign = create_campaign(
        actor=owner, product=Product.objects.get(org=owner.org), name="Shadowed"
    )
    create_shadow_rule(actor=owner, campaign=campaign, model_version_id=model.pk)
    call = ingest(
        actor=owner,
        request=IngestRequest(text=TEXT, campaign_id=campaign.pk, phone="+91 98765 40103"),
    ).communication

    run_worker_once(MAIN_QUEUES)

    shadow = ProcrastinateJob.objects.get(task_name="shadow_score")
    assert shadow.queue_name == LLM_QUEUE and shadow.priority == 5
    run_worker_once(SHADOW_QUEUES)
    assert not ShadowAssessment.objects.exists() and provider.requests == []
    run_worker_once((LLM_QUEUE,))
    assert ShadowAssessment.objects.get(communication=call).model_version_id == model.pk
    assert LlmCall.objects.get().purpose == "shadow"


def test_an_llm_job_on_another_queue_refuses_to_call_and_moves_to_llm(
    owner: Membership, provider: Provider
) -> None:
    _deciding(owner)
    communication = _llm_call(owner)
    ProcrastinateJob.objects.filter(pk=_job(communication).pk).delete()
    queue.defer(scoring_job(communication.pk, batched=False))  # the wrong queue
    misplaced = _job(communication)
    assert misplaced.queue_name == SCORING_QUEUE

    run_worker_once(MAIN_QUEUES)

    moved = ProcrastinateJob.objects.get(pk=misplaced.pk)
    assert (moved.queue_name, moved.status) == (LLM_QUEUE, "todo")
    assert provider.requests == [] and not LlmCall.objects.exists()
    ProcrastinateJob.objects.filter(pk=moved.pk).update(scheduled_at=Now())
    run_worker_once((LLM_QUEUE,))
    assert Communication.objects.get(pk=communication.pk).status == CommunicationStatus.SCORED


# ---- what the real worker retries ----------------------------------------------------------


@pytest.mark.parametrize(
    ("response", "settled", "calls"),
    [
        (httpx.Response(400), "failed", 1),
        (httpx.Response(404), "failed", 1),
        (httpx.Response(422), "failed", 1),
        (httpx.Response(401), "failed", 1),
    ],
)
def test_a_status_no_retry_fixes_spends_one_call(
    owner: Membership, provider: Provider, response: httpx.Response, settled: str, calls: int
) -> None:
    _deciding(owner)
    provider.handler = lambda request: response
    communication = _llm_call(owner)

    run_worker_once((LLM_QUEUE,))

    assert _job(communication).status == settled
    assert LlmCall.objects.count() == calls == len(provider.requests)
    stored = Communication.objects.get(pk=communication.pk)
    assert stored.status == CommunicationStatus.FAILED
    assert stored.error in {"llm_rejected", "llm_auth"}


@pytest.mark.parametrize(("retry_after", "low", "high"), [("30", 25, 31), ("0", 3, 5)])
def test_a_rate_limit_waits_for_retry_after_but_never_less_than_the_backoff(
    owner: Membership, provider: Provider, retry_after: str, low: float, high: float
) -> None:
    _deciding(owner)
    provider.handler = lambda request: httpx.Response(429, headers={"Retry-After": retry_after})
    communication = _llm_call(owner)

    run_worker_once((LLM_QUEUE,))

    job = _job(communication)
    assert job.status == "todo" and LlmCall.objects.count() == 1
    assert low <= _due_in(job) <= high


def test_an_answer_that_breaks_its_schema_is_tried_twice_at_most(
    owner: Membership, provider: Provider
) -> None:
    _deciding(owner)
    provider.handler = lambda request: httpx.Response(200, json=completion("{not json"))
    communication = _llm_call(owner)

    for _ in range(4):
        run_worker_once((LLM_QUEUE,))
        ProcrastinateJob.objects.filter(pk=_job(communication).pk).update(scheduled_at=Now())

    assert _job(communication).status == "failed"
    assert LlmCall.objects.count() == 2
    assert Communication.objects.get(pk=communication.pk).error == "llm_invalid_output"


def test_a_nul_in_the_rationale_costs_one_call(owner: Membership, provider: Provider) -> None:
    """The answer's control characters are stripped before anything stores it: Postgres
    would refuse a NUL in jsonb, and the job would pay for three more calls."""
    _deciding(owner)
    answer = {**ANSWER, "rationale": "reads as interested\x00\x1b[0m"}
    provider.handler = lambda request: httpx.Response(200, json=completion(json.dumps(answer)))
    communication = _llm_call(owner)

    run_worker_once((LLM_QUEUE,))

    assert _job(communication).status == "succeeded" and LlmCall.objects.count() == 1
    shown = Communication.objects.get(pk=communication.pk).assessments.get().evidence
    assert shown.llm is not None and shown.llm.rationale == "reads as interested[0m"


def test_an_operators_refusal_is_retried_with_backoff(
    owner: Membership, provider: Provider
) -> None:
    """A redeploy that lost `CREDENTIALS_KEYS` heals itself: the job waits and runs again;
    nothing was sent."""
    _deciding(owner)
    communication = _llm_call(owner)

    with override_settings(CREDENTIALS_KEYS=[]):
        run_worker_once((LLM_QUEUE,))

    job = _job(communication)
    assert job.status == "todo" and _due_in(job) >= 3
    assert provider.requests == [] and not LlmCall.objects.exists()
    ProcrastinateJob.objects.filter(pk=job.pk).update(scheduled_at=Now())
    run_worker_once((LLM_QUEUE,))
    assert Communication.objects.get(pk=communication.pk).status == CommunicationStatus.SCORED


# ---- a revocation during the call ----------------------------------------------------------


def _on_another_connection(write: Callable[[], object]) -> None:
    """`write` on a thread of its own: the call's handler runs on its event loop, where
    Django's database is off limits, and an owner writes from a request of their own."""

    def run() -> None:
        try:
            write()
        finally:
            connection.close()

    thread = threading.Thread(target=run)
    thread.start()
    thread.join(10)


@pytest.mark.parametrize("revoked", ["consent", "credential"])
def test_an_answer_received_after_a_revocation_is_discarded(
    owner: Membership, provider: Provider, revoked: str
) -> None:
    """The owner withdraws consent, or revokes the credential, while the call is in
    flight: the answer is not stored, the call row stays, and the job fails with the
    revocation's code, never retried."""
    model = _deciding(owner)
    communication = _llm_call(owner)

    def revoke() -> object:
        if revoked == "consent":
            return revoke_consent(actor=owner, host=HOST)
        assert model.credential_id is not None
        return revoke_credential(actor=owner, credential_id=model.credential_id)

    def revoking(request: httpx.Request) -> httpx.Response:
        _on_another_connection(revoke)
        return httpx.Response(200, json=completion())

    provider.handler = revoking
    expected = (
        errors.LlmConsentMissingError if revoked == "consent" else errors.LlmCredentialRevokedError
    )

    with remote_calls(allowed=True), pytest.raises(expected):  # a job of the llm queue's
        process_communication(communication.pk)

    assert not Communication.objects.get(pk=communication.pk).assessments.exists()
    assert not Decision.objects.exists() and LlmCall.objects.get().outcome == "ok"
    assert not expected.retryable


# ---- retries of failed scoring, and shadow failures over the real worker ------------------


def test_a_call_refused_for_want_of_consent_runs_again_once_consent_is_back(
    owner: Membership, provider: Provider
) -> None:
    _deciding(owner)
    communication = _llm_call(owner)
    revoke_consent(actor=owner, host=HOST)

    run_worker_once((LLM_QUEUE,))

    assert _job(communication).status == "failed" and provider.requests == []
    assert Communication.objects.get(pk=communication.pk).error == "llm_consent_missing"
    consent(owner)
    assert retry_failed_scoring(org=owner.org) == {owner.org_id: 1}
    again = ProcrastinateJob.objects.filter(
        args={"communication_id": str(communication.pk)}, status="todo"
    ).get()
    assert again.queue_name == LLM_QUEUE  # the operator's retry is routed too
    run_worker_once((LLM_QUEUE,))
    assert Communication.objects.get(pk=communication.pk).status == CommunicationStatus.SCORED


@pytest.mark.parametrize(
    ("response", "status", "low", "high"),
    [
        (httpx.Response(429, headers={"Retry-After": "45"}), "todo", 40, 46),
        (httpx.Response(500), "todo", 3, 5),
        (httpx.Response(401), "failed", None, None),
        (httpx.Response(400), "failed", None, None),
    ],
)
def test_a_shadow_jobs_failure_carries_what_its_call_said(  # noqa: PLR0917 - parameters
    owner: Membership,
    provider: Provider,
    response: httpx.Response,
    status: str,
    low: float | None,
    high: float | None,
) -> None:
    """The shadow task wraps its error by type alone, and still tells the retry whether
    and when to run again."""
    from intentguard.catalog.models import Product

    consent(owner)
    model = llm_model(owner, credential(owner))
    campaign = create_campaign(
        actor=owner, product=Product.objects.get(org=owner.org), name="Shadowed"
    )
    create_shadow_rule(actor=owner, campaign=campaign, model_version_id=model.pk)
    provider.handler = lambda request: response
    ingest(
        actor=owner,
        request=IngestRequest(text=TEXT, campaign_id=campaign.pk, phone="+91 98765 40104"),
    )
    run_worker_once(MAIN_QUEUES)

    run_worker_once((LLM_QUEUE,))

    job = ProcrastinateJob.objects.get(task_name="shadow_score")
    assert job.status == status and LlmCall.objects.count() == 1
    assert not ShadowAssessment.objects.exists()
    if low is not None and high is not None:
        assert job.scheduled_at is not None
        assert low <= (job.scheduled_at - timezone.now()).total_seconds() <= high

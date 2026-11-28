"""A communication is read with the guard set ingest settled, whatever its readers' setting is
(ADR-0037).

A rollout changes `GUARD_SET` on the api and on each worker in turn, so for a while they
disagree. The set is written on the communication at ingest, as its model version is, and
the worker, a shadow job and the guard retry read that name and not their own process's
setting. A Hindi opt-out routed as guard-decided (`v2` at ingest) is then decided by `v2` at a
worker still configured `v1`, and sent to no provider; and a communication ingested under `v1`
is read by `v1` at a worker already on `v2`, routed and decided alike, with nothing refused or
retried. Transactional: the real worker runs on connections of its own."""

from __future__ import annotations

import pytest
from django.test import override_settings
from procrastinate.contrib.django.models import ProcrastinateJob

from intentguard.catalog.models import Product
from intentguard.catalog.services import create_campaign, create_shadow_rule
from intentguard.communications.models import (
    UNGUARDED_ERROR_PREFIX,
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
)
from intentguard.decisions.models import Decision
from intentguard.decisions.services.unscored import RETRY_CLEARED, RETRY_STOPPED, retry_guard
from intentguard.orgs.models import Membership
from intentguard.worker.tasks import MAIN_QUEUES
from support.llm import Provider, consent, credential, llm_model
from support.models import promoted
from support.worker import run_worker_once

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("llm_enabled", "clean_queue", "product"),
]

STOP = "Agent: Kya aapko card chahiye? Customer: Nahi. Dobara phone mat karna."


def _ingest(owner: Membership, phone: str, **extra: object) -> Communication:
    request = IngestRequest(text=STOP, phone=phone, model="acme-llm", **extra)  # type: ignore[arg-type]
    return ingest(actor=owner, request=request).communication


def _job(communication: Communication) -> ProcrastinateJob:
    job: ProcrastinateJob = ProcrastinateJob.objects.get(
        args={"communication_id": str(communication.pk)}, task_name="score_communication"
    )
    return job


@pytest.fixture
def deciding(owner: Membership) -> None:
    consent(owner)
    promoted(owner, llm_model(owner, credential(owner)))


def test_ingest_settles_the_set_it_read_from_the_setting(owner: Membership, deciding: None) -> None:
    default = _ingest(owner, "+91 98765 41000", product_code="gold-card")
    with override_settings(GUARD_SET="v2"):
        named = _ingest(owner, "+91 98765 41001", product_code="gold-card")

    assert (default.guard_set, named.guard_set) == ("v1", "v2")
    assert Communication.objects.get(pk=named.pk).guard_set == "v2"


def test_v2_at_ingest_and_v1_at_the_worker_decides_by_v2_and_sends_nothing(
    owner: Membership, deciding: None, provider: Provider
) -> None:
    """The reviewer's probe: the api routes the Hindi opt-out as guard-decided (`scoring`),
    and the worker, on `v1`, would have taken it for text the model must judge, refused the
    call and retried it on `llm`, where the provider receives it."""
    with override_settings(GUARD_SET="v2"):
        stop = _ingest(owner, "+91 98765 41001", product_code="gold-card")
    assert _job(stop).queue_name == SCORING_QUEUE

    with override_settings(GUARD_SET="v1"):  # the worker's setting is not the api's
        run_worker_once(MAIN_QUEUES)
        run_worker_once((LLM_QUEUE,))

    stored = Communication.objects.get(pk=stop.pk)
    assessment = stored.assessments.get()
    assert stored.status == CommunicationStatus.SCORED
    assert (assessment.guard, assessment.guard_set) == ("opt_out", "v2")
    assert Decision.objects.get(scored_communication_id=stop.pk).to_stop is True
    assert provider.requests == [] and not LlmCall.objects.exists()
    job = ProcrastinateJob.objects.get(pk=_job(stop).pk)
    assert (job.status, job.attempts) == ("succeeded", 1)  # one run: no refusal, no retry on `llm`


def test_v1_at_ingest_and_v2_at_the_worker_is_read_by_v1_throughout(
    owner: Membership, deciding: None, provider: Provider
) -> None:
    """The reverse: the communication was routed as the model's (`llm`) by `v1`, so `v1`
    reads it at a worker on `v2` too: one answer from the provider, nothing refused, and the
    assessment names the set that read it."""
    stop = _ingest(owner, "+91 98765 41002", product_code="gold-card")
    assert _job(stop).queue_name == LLM_QUEUE

    with override_settings(GUARD_SET="v2"):
        run_worker_once((LLM_QUEUE,))

    stored = Communication.objects.get(pk=stop.pk)
    assessment = stored.assessments.get()
    assert stored.status == CommunicationStatus.SCORED
    assert (assessment.guard, assessment.guard_set) == ("", "v1")
    assert len(provider.requests) == 1
    job = ProcrastinateJob.objects.get(pk=_job(stop).pk)
    assert (job.status, job.attempts) == ("succeeded", 1)


def test_a_shadow_job_reads_the_communications_set(
    owner: Membership, product: Product, provider: Provider
) -> None:
    consent(owner)
    model = llm_model(owner, credential(owner))
    campaign = create_campaign(actor=owner, product=product, name="Shadowed")
    create_shadow_rule(actor=owner, campaign=campaign, model_version_id=model.pk)
    with override_settings(GUARD_SET="v2"):
        stop = ingest(
            actor=owner,
            request=IngestRequest(text=STOP, campaign_id=campaign.pk, phone="+91 98765 41003"),
        ).communication

    with override_settings(GUARD_SET="v1"):
        run_worker_once(MAIN_QUEUES)  # the baseline decides it, and defers the shadow
        run_worker_once((LLM_QUEUE,))

    row = ShadowAssessment.objects.get()
    assert row.communication_id == stop.pk
    assert (row.guard, row.guard_set) == ("opt_out", "v2")
    assert Communication.objects.get(pk=stop.pk).assessments.get().guard_set == "v2"
    assert provider.requests == [] and not LlmCall.objects.exists()


def _failed_unguarded(communication: Communication) -> None:
    Communication.objects.filter(pk=communication.pk).update(
        status=CommunicationStatus.FAILED, error=f"{UNGUARDED_ERROR_PREFIX}RuntimeError"
    )


def test_the_guard_retry_reads_the_communications_set(owner: Membership, deciding: None) -> None:
    """A communication that failed unguarded is retried under its own set: a `v2` Hindi
    opt-out stops at a worker on `v1`, and a `v1` one, which `v1` does not read as a stop,
    is cleared at a worker on `v2`."""
    with override_settings(GUARD_SET="v2"):
        hindi = _ingest(owner, "+91 98765 41004", product_code="gold-card")
    english = _ingest(owner, "+91 98765 41005", product_code="gold-card")
    for communication in (hindi, english):
        _failed_unguarded(communication)

    with override_settings(GUARD_SET="v1"):
        assert retry_guard(hindi.pk) == RETRY_STOPPED
    with override_settings(GUARD_SET="v2"):
        assert retry_guard(english.pk) == RETRY_CLEARED

    stopped = Communication.objects.get(pk=hindi.pk)
    assert stopped.status == CommunicationStatus.SCORED
    assert stopped.assessments.get().guard_set == "v2"

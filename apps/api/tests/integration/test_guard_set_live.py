"""Live scoring reads the guard set `GUARD_SET` names (ADR-0037), end to end.

Ingest's routing (`needs_model`) and the worker's scoring read the same set, so a Hindi
opt-out of an LLM-pinned version is decided by the decision path's worker with no call under
`v2`, and goes to the `llm` queue under `v1`, which has no rule for it. Each assessment, a
shadow row included, records the set that read its text. Transactional: the real worker runs
on connections of its own."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from django.test import override_settings
from procrastinate.contrib.django.models import ProcrastinateJob

from intentguard.catalog.models import Product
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
)
from intentguard.decisions.models import Decision
from intentguard.orgs.models import Membership
from intentguard.worker.tasks import MAIN_QUEUES
from support.llm import Provider, consent, credential, llm_model
from support.models import promoted
from support.worker import run_worker_once

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("llm_enabled", "clean_queue", "product"),
]

HINGLISH_STOP = "Agent: Kya aapko card chahiye? Customer: Nahi. Dobara phone mat karna."
DEVANAGARI_STOP = "Agent: क्या आपको कार्ड चाहिए? Customer: नहीं। मेरा नंबर लिस्ट से हटा दो।"
DEVANAGARI_ANSWER = "Agent: क्या आपको कार्ड चाहिए? Customer: मुझे इसमें दिलचस्पी है, विवरण भेज दीजिए।"
ENGLISH_STOP = "Agent: Any interest? Customer: No. Please stop calling me, take me off your list."


@pytest.fixture
def guard_set_v2() -> Iterator[None]:
    """The worker and ingest read `GUARD_SET`: this process runs both."""
    with override_settings(GUARD_SET="v2"):
        yield


def _deciding(owner: Membership) -> None:
    consent(owner)
    promoted(owner, llm_model(owner, credential(owner)))


def _call(owner: Membership, text: str, phone: str) -> Communication:
    return ingest(
        actor=owner,
        request=IngestRequest(text=text, product_code="gold-card", phone=phone, model="acme-llm"),
    ).communication


def _queue_of(communication: Communication) -> str:
    job: ProcrastinateJob = ProcrastinateJob.objects.get(
        args={"communication_id": str(communication.pk)}, task_name="score_communication"
    )
    return str(job.queue_name)


@pytest.mark.usefixtures("guard_set_v2")
@pytest.mark.parametrize("text", [HINGLISH_STOP, DEVANAGARI_STOP])
def test_under_v2_a_hindi_opt_out_of_an_llm_version_is_decided_with_no_call(
    owner: Membership, provider: Provider, text: str
) -> None:
    _deciding(owner)
    stop = _call(owner, text, "+91 98765 40401")

    assert _queue_of(stop) == SCORING_QUEUE  # the guard decides it: it never waits for `llm`
    run_worker_once(MAIN_QUEUES)

    stored = Communication.objects.get(pk=stop.pk)
    assert stored.status == CommunicationStatus.SCORED
    assessment = stored.assessments.get()
    assert assessment.guard == "opt_out" and assessment.opt_out_detected
    assert assessment.guard_set == "v2"
    assert assessment.evidence.cues_skipped is True and assessment.evidence.cues == []
    assert Decision.objects.get(scored_communication_id=stop.pk).to_stop is True
    assert provider.requests == [] and not LlmCall.objects.exists()


def test_under_v1_the_same_text_is_the_models_to_judge(
    owner: Membership, provider: Provider
) -> None:
    """The default is `v1`: it has no Hindi rule, so the text needs the model, and an LLM
    version's job waits for the `llm` queue."""
    _deciding(owner)
    stop = _call(owner, HINGLISH_STOP, "+91 98765 40402")

    assert _queue_of(stop) == LLM_QUEUE
    run_worker_once(MAIN_QUEUES)
    assert Communication.objects.get(pk=stop.pk).status == CommunicationStatus.PENDING
    assert provider.requests == []


def test_a_devanagari_answer_is_judged_under_v2_and_a_thin_reply_under_v1(
    owner: Membership, provider: Provider
) -> None:
    """v1 counts `[a-z]+` words, so a Devanagari sentence has none and is a bare reply; v2
    counts its words and leaves it to the model."""
    _deciding(owner)
    thin = _call(owner, DEVANAGARI_ANSWER, "+91 98765 40403")
    assert _queue_of(thin) == SCORING_QUEUE
    run_worker_once(MAIN_QUEUES)
    row = Communication.objects.get(pk=thin.pk).assessments.get()
    assert (row.guard, row.guard_set, row.insufficient_signal) == ("bare_reply", "v1", True)

    with override_settings(GUARD_SET="v2"):
        judged = _call(owner, DEVANAGARI_ANSWER, "+91 98765 40404")
    assert _queue_of(judged) == LLM_QUEUE


def test_an_english_stop_records_the_default_set(owner: Membership, provider: Provider) -> None:
    _deciding(owner)
    stop = _call(owner, ENGLISH_STOP, "+91 98765 40405")
    run_worker_once(MAIN_QUEUES)

    assessment = Communication.objects.get(pk=stop.pk).assessments.get()
    assert assessment.guard == "opt_out" and assessment.guard_set == "v1"
    assert assessment.evidence.cues_skipped is False


@pytest.mark.usefixtures("guard_set_v2")
def test_a_shadow_row_records_the_set_that_read_its_text(
    owner: Membership, product: Product, provider: Provider
) -> None:
    consent(owner)
    model = llm_model(owner, credential(owner))
    campaign = create_campaign(actor=owner, product=product, name="Shadowed")
    create_shadow_rule(actor=owner, campaign=campaign, model_version_id=model.pk)
    stop = ingest(
        actor=owner,
        request=IngestRequest(text=HINGLISH_STOP, campaign_id=campaign.pk, phone="+91 98765 40406"),
    ).communication

    run_worker_once(MAIN_QUEUES)  # the baseline decides it, and defers the shadow
    run_worker_once((LLM_QUEUE,))

    row = ShadowAssessment.objects.get()
    assert row.communication_id == stop.pk and row.guard == "opt_out"
    assert row.guard_set == "v2"
    assert Communication.objects.get(pk=stop.pk).assessments.get().guard_set == "v2"
    assert provider.requests == []

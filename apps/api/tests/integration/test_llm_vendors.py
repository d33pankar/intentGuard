"""Anthropic and Google through the one call path (ADR-0036, slice 4.11), their vendors'
HTTP played by `httpx2.MockTransport`: no request leaves the test process.

The credential's test and a shadow job reach each vendor's adapter, one call row per request,
the key in the vendor's header; a model's refusal fails the communication `llm_refused`, is
never retried and no other model is tried; the operator's allowlist is read again before each
call; a vendor needs a key; and a transport of the wrong library is a programming error."""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import httpx
import httpx2
import pytest
from django.test import override_settings
from procrastinate.jobs import Job

from intentguard.catalog.models import Campaign, Product
from intentguard.catalog.services import create_shadow_rule
from intentguard.communications.models import (
    Communication,
    CommunicationStatus,
    LlmCall,
    ShadowAssessment,
)
from intentguard.communications.services import IngestRequest, ingest, score_shadow, try_credential
from intentguard.communications.services import llm as call_path
from intentguard.core.errors import InvalidInputError
from intentguard.decisions.services import fail_scoring, process_communication
from intentguard.domain.egress import parse_allowlist
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs.models import Membership
from intentguard.orgs.services import create_credential
from intentguard.scoring.llm import errors
from intentguard.worker import tasks
from support.llm import (
    ANTHROPIC_HOST,
    ANTHROPIC_URL,
    GOOGLE_HOST,
    GOOGLE_URL,
    SECRET,
    VENDORS,
    consent,
    credential,
    llm_model,
)
from support.models import promoted

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.usefixtures("llm_enabled", "llm_calls_allowed", "clean_queue"),
]

INTERESTED = "Agent: Shall I send the card details? Customer: Yes, send me the details."
ANSWER = {
    "label": "INTERESTED",
    "p_interested": 0.8,
    "p_uncertain": 0.1,
    "p_disengaged": 0.1,
    "rationale": "The customer asked for the details.",
    "quotes": ["send me the details"],
}
HOSTS = {"anthropic": ANTHROPIC_HOST, "google": GOOGLE_HOST}


class Vendor:
    """The vendor the call path talks to: what it was sent, and how it answers."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.requests: list[httpx2.Request] = []
        self.refuse = False

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if self.kind == "anthropic":
            return httpx2.Response(
                200,
                json={
                    "id": "msg_1",
                    "type": "message",
                    "role": "assistant",
                    "model": "claude-test",
                    "content": []
                    if self.refuse
                    else [{"type": "text", "text": json.dumps(ANSWER)}],
                    "stop_reason": "refusal" if self.refuse else "end_turn",
                    "stop_sequence": None,
                    "usage": {"input_tokens": 50, "output_tokens": 20},
                },
            )
        candidate: dict[str, object] = {"finishReason": "SAFETY" if self.refuse else "STOP"}
        if not self.refuse:
            candidate["content"] = {"role": "model", "parts": [{"text": json.dumps(ANSWER)}]}
        return httpx2.Response(
            200,
            json={
                "candidates": [candidate],
                "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 20},
            },
        )

    def key_sent(self, request: httpx2.Request) -> str:
        if self.kind == "anthropic":
            return request.headers["authorization"].removeprefix("Bearer ")
        return request.headers["x-goog-api-key"]


@pytest.fixture(params=["anthropic", "google"])
def vendor(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Vendor:
    played = Vendor(request.param)
    monkeypatch.setattr(call_path, "TRANSPORT", httpx2.MockTransport(played))
    return played


def _shadowed(owner: Membership, product: Product, kind: str) -> tuple[ModelVersion, Communication]:
    """A vendor's LLM scorer shadowing the product's default campaign, and a call scored
    after the rule began (so its shadow job is queued)."""
    consent(owner, HOSTS[kind])
    model = llm_model(owner, credential(owner, provider=kind))
    campaign = Campaign.objects.get(product=product, is_default=True)
    create_shadow_rule(actor=owner, campaign=campaign, model_version_id=model.pk)
    call = ingest(
        actor=owner,
        request=IngestRequest(text=INTERESTED, product_code="gold-card", phone="+91 98765 40001"),
    ).communication
    assert process_communication(call.pk).status == "scored"
    return model, call


def test_the_credentials_test_reaches_each_vendors_adapter(
    owner: Membership, vendor: Vendor
) -> None:
    chosen = credential(owner, provider=vendor.kind)

    trial = try_credential(actor=owner, credential_id=chosen.pk)

    assert (trial.outcome, trial.status_code) == ("ok", 200)
    (request,) = vendor.requests
    assert vendor.key_sent(request) == SECRET
    assert SECRET not in str(request.url) and not request.url.query
    assert request.url.host == HOSTS[vendor.kind].split(":")[0]
    row = LlmCall.objects.get()
    assert (row.purpose, row.outcome, row.credential_id) == ("test", "ok", chosen.pk)


def test_a_shadow_job_scores_with_each_vendor_and_writes_one_call_row(
    owner: Membership, product: Product, vendor: Vendor
) -> None:
    model, call = _shadowed(owner, product, vendor.kind)

    outcome = score_shadow(call.pk, model.pk)

    assert outcome == "scored"
    (row,) = ShadowAssessment.objects.all()
    evidence = row.evidence.llm
    assert evidence is not None and evidence.provider == vendor.kind and evidence.grounded
    (sent,) = LlmCall.objects.all()
    assert (sent.purpose, sent.outcome, sent.model_version_id) == ("shadow", "ok", model.pk)
    assert vendor.key_sent(vendor.requests[0]) == SECRET


def test_a_deciding_vendor_scores_from_its_probabilities_and_names_itself(
    owner: Membership, product: Product, vendor: Vendor
) -> None:
    consent(owner, HOSTS[vendor.kind])
    model = promoted(owner, llm_model(owner, credential(owner, provider=vendor.kind)))
    call = ingest(
        actor=owner,
        request=IngestRequest(
            text=INTERESTED,
            product_code="gold-card",
            phone="+91 98765 40002",
            model=model.name,
        ),
    ).communication

    outcome = process_communication(call.pk)

    assert outcome.assessment is not None
    evidence = outcome.assessment.evidence.llm
    assert evidence is not None and evidence.provider == vendor.kind
    assert evidence.provider_model == VENDORS[vendor.kind][2] and evidence.grounded
    assert outcome.assessment.score == pytest.approx(0.85)
    (row,) = LlmCall.objects.all()
    assert (row.purpose, row.outcome, row.model_version_id) == ("scoring", "ok", model.pk)


def test_a_refusal_fails_the_communication_with_llm_refused_and_is_never_retried(
    owner: Membership, product: Product, vendor: Vendor
) -> None:
    consent(owner, HOSTS[vendor.kind])
    model = promoted(owner, llm_model(owner, credential(owner, provider=vendor.kind)))
    vendor.refuse = True
    call = ingest(
        actor=owner,
        request=IngestRequest(
            text=INTERESTED, product_code="gold-card", phone="+91 98765 40003", model=model.name
        ),
    ).communication

    with pytest.raises(errors.LlmProviderRefusalError) as refused:
        process_communication(call.pk)
    fail_scoring(call.pk, tasks.safe_error(refused.value))

    call.refresh_from_db()
    assert (call.status, call.error) == (CommunicationStatus.FAILED, "llm_refused")
    job = Job(
        id=1,
        queue="llm",
        lock=None,
        queueing_lock=None,
        task_name="score_communication",
        task_kwargs={"communication_id": str(call.pk)},
        attempts=0,
    )
    assert tasks.SCORING_RETRY.get_retry_decision(exception=refused.value, job=job) is None
    assert len(vendor.requests) == 1  # no other model, and no second try
    assert LlmCall.objects.get().outcome == "refused"


def test_a_shadow_job_records_a_refusal_as_its_failure(
    owner: Membership, product: Product, vendor: Vendor
) -> None:
    model, call = _shadowed(owner, product, vendor.kind)
    vendor.refuse = True
    context = SimpleNamespace(job=SimpleNamespace(id=1, attempts=0, queue="llm"))

    with pytest.raises(tasks.ShadowScoringFailedError) as failed:
        tasks.shadow_score(context, str(call.pk), str(model.pk))  # type: ignore[arg-type]

    assert failed.value.retryable is False  # the model declined: running again changes nothing
    assert LlmCall.objects.get().outcome == "refused" and not ShadowAssessment.objects.exists()


def test_the_operators_allowlist_is_read_again_before_each_call(
    owner: Membership, vendor: Vendor
) -> None:
    chosen = credential(owner, provider=vendor.kind)

    with override_settings(LLM_ALLOWED_HOSTS=parse_allowlist(["other.example:443"])):
        with pytest.raises(Exception) as refused:
            try_credential(actor=owner, credential_id=chosen.pk)
        assert "allowlist" in str(refused.value)

    assert vendor.requests == [] and not LlmCall.objects.exists()


def test_an_anthropic_or_google_credential_needs_a_key(owner: Membership) -> None:
    for kind in ("anthropic", "google"):
        base_url = ANTHROPIC_URL if kind == "anthropic" else GOOGLE_URL
        with pytest.raises(InvalidInputError):
            create_credential(
                actor=owner, label=kind, base_url=base_url, model="m", secret="", provider=kind
            )
    keyless = create_credential(
        actor=owner,
        label="local",
        base_url="https://llm.example/v1",
        model="m",
        secret="",
        provider="openai_compatible",
    )
    assert keyless.secret_prefix == ""  # an endpoint that takes no key still may


def test_a_transport_of_the_wrong_library_is_a_programming_error(
    owner: Membership, monkeypatch: pytest.MonkeyPatch
) -> None:
    chosen = credential(owner, provider="anthropic")
    monkeypatch.setattr(call_path, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(200)))

    with pytest.raises(TypeError):
        try_credential(actor=owner, credential_id=chosen.pk)


def test_a_vendors_credential_is_stored_like_any_other(owner: Membership) -> None:
    for kind, (url, host, model) in VENDORS.items():
        chosen = credential(owner, provider=kind, label=kind)

        assert (chosen.provider, chosen.host, chosen.model) == (kind, host, model)
        assert chosen.base_url == f"https://{host}"
        assert url.startswith("https://") and chosen.secret_prefix == SECRET[:7]
        assert uuid.UUID(str(chosen.pk))

"""Nothing an LLM call carries leaks (ADR-0036, ADR-0015). A transcript canary and a key
canary are both echoed in the provider's error body, as a provider's error may echo the
request it refused; neither appears in any log line (`rendered_logs`, the real worker's
included), span, stored error field, call row, audit payload or API response. Every
searched surface is asserted to hold what it was searched for, so none can pass empty."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator

import httpx
import pytest
from django.test import Client
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from procrastinate.contrib.django.models import ProcrastinateJob

from conftest import RenderedLogs
from intentguard.audit.models import AuditEvent
from intentguard.communications.models import Communication, LlmCall
from intentguard.communications.services import IngestRequest, ingest
from intentguard.communications.services import llm as call_path
from intentguard.config import telemetry
from intentguard.orgs.models import Membership, ProviderCredential
from support.llm import Provider, consent, credential, llm_model
from support.models import promoted
from support.worker import run_until_settled

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("llm_enabled", "clean_queue"),
]

# Put together here, so no source line holds either whole: a log line can only get them
# from the request, never from a traceback quoting this file.
TRANSCRIPT_CANARY = "quokka" + "marmalade" + "4417"
KEY_CANARY = "sk-" + "leakcanary" + "9f8e7d6c5b4a"
TRANSCRIPT = f"Agent: Any interest? Customer: Yes, send me the {TRANSCRIPT_CANARY} details."


def echoing(status: int) -> object:
    """A provider that refuses with an error body echoing the request: its body (the
    transcript) and its headers (the key)."""

    def handler(request: httpx.Request) -> httpx.Response:
        echoed = {
            "error": {
                "message": f"bad request: {request.content.decode()}",
                "authorization": request.headers.get("Authorization", ""),
            }
        }
        return httpx.Response(status, json=echoed)

    return handler


@pytest.fixture
def spans(monkeypatch: pytest.MonkeyPatch) -> Iterator[InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    provider = telemetry.tracer_provider(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(call_path, "tracer", provider.get_tracer("intentguard.llm"))
    yield exporter


def _surfaces(*extra: str) -> str:
    """Every stored field a leak could reach, as text."""
    stored = [
        json.dumps(list(AuditEvent.objects.values("action", "subject_label", "changes", "context")))
    ]
    stored.extend(Communication.objects.values_list("error", flat=True))
    stored.extend(json.dumps(row, default=str) for row in LlmCall.objects.values())
    stored.extend(
        json.dumps(
            {k: v for k, v in row.items() if k != "ciphertext"},  # sealed: checked apart
            default=str,
        )
        for row in ProviderCredential.objects.values()
    )
    return "\n".join([*stored, *extra])


@pytest.mark.parametrize("status", [401, 400, 500])
@pytest.mark.usefixtures("product")
def test_neither_canary_leaks_from_a_failed_scoring_call(  # noqa: PLR0917 - its fixtures
    owner: Membership,
    provider: Provider,
    owner_client: Client,
    rendered_logs: RenderedLogs,
    spans: InMemorySpanExporter,
    status: int,
) -> None:
    consent(owner)
    chosen = credential(owner, secret=KEY_CANARY)
    promoted(owner, llm_model(owner, chosen))
    provider.handler = echoing(status)  # type: ignore[assignment]
    communication = ingest(
        actor=owner,
        request=IngestRequest(
            text=TRANSCRIPT, product_code="gold-card", phone="+91 98765 40021", model="acme-llm"
        ),
    ).communication
    job = ProcrastinateJob.objects.get(args={"communication_id": str(communication.pk)})

    assert run_until_settled(job.pk) == "failed"

    # What was searched holds what it should: the canaries did reach the provider, the
    # worker logged each run, a span per call was kept, and the call settled failed.
    sent = provider.sent_text()
    assert TRANSCRIPT_CANARY in sent and KEY_CANARY in sent
    runs = rendered_logs.named("llm_call")
    assert runs and all(event["outcome"] in {"auth", "error"} for event in runs)
    assert rendered_logs.named("scoring_failed")
    finished = spans.get_finished_spans()
    assert len(finished) == len(runs) == LlmCall.objects.count()
    call = Communication.objects.get(pk=communication.pk)
    assert call.status == "failed" and call.error in {"llm_auth", "llm_rejected", "llm_error"}

    detail = owner_client.get(f"/api/v1/communications/{communication.pk}")
    listed = owner_client.get("/api/v1/orgs/current/llm-credentials")
    audit = owner_client.get("/api/v1/orgs/current/audit-events")
    assert detail.status_code == listed.status_code == audit.status_code == 200
    assert listed.json()["data"][0]["last_error_code"] == call.error

    for span in finished:
        assert set(span.attributes or {}) <= {"llm.provider", "server.address", "llm.outcome"}
        assert not span.events
    shown_spans = "\n".join(
        json.dumps({"name": s.name, "attributes": dict(s.attributes or {})}) + str(s.status)
        for s in finished
    )
    # The communication's own text is its organization's to read: what is searched is
    # everything else the detail holds (its error among it).
    shown = detail.json()["data"]
    assert TRANSCRIPT_CANARY in shown["communication"].pop("text")
    every = "\n".join(
        [
            rendered_logs.text,
            repr(rendered_logs.events),
            shown_spans,
            _surfaces(json.dumps(shown), listed.content.decode(), audit.content.decode()),
        ]
    )
    for canary in (TRANSCRIPT_CANARY, KEY_CANARY):
        assert canary not in every, canary
    assert "bad request" not in every  # the error body is never read, kept or logged
    sealed = ProviderCredential.objects.get(pk=chosen.pk).ciphertext
    assert sealed and KEY_CANARY not in sealed


def test_neither_canary_leaks_from_a_credentials_test_or_its_responses(
    owner: Membership,
    provider: Provider,
    owner_client: Client,
    rendered_logs: RenderedLogs,
    spans: InMemorySpanExporter,
) -> None:
    """The key arrives in a request body once; no response of any endpoint holds it or
    its seal, and the test call's echoing failure is an outcome, not an error message."""
    provider.handler = echoing(500)  # type: ignore[assignment]
    created = owner_client.post(
        "/api/v1/orgs/current/llm-credentials",
        {
            "label": "leaky",
            "base_url": "https://llm.example/v1",
            "model": "gpt-test",
            "secret": KEY_CANARY,
        },
        "application/json",
    )
    assert created.status_code == 201, created.content
    credential_id = uuid.UUID(created.json()["data"]["id"])
    tested = owner_client.post(f"/api/v1/orgs/current/llm-credentials/{credential_id}/test")
    listed = owner_client.get("/api/v1/orgs/current/llm-credentials")
    revoked = owner_client.delete(f"/api/v1/orgs/current/llm-credentials/{credential_id}")
    audit = owner_client.get("/api/v1/orgs/current/audit-events")

    assert tested.status_code == 200 and tested.json()["data"]["outcome"] == "error"
    assert KEY_CANARY in provider.sent_text()  # it did go out, in the header
    assert rendered_logs.named("llm_call") and spans.get_finished_spans()
    assert {e["action"] for e in audit.json()["data"]["items"]} >= {
        "llm_credential.created",
        "llm_credential.tested",
        "llm_credential.revoked",
    }
    prefix = created.json()["data"]["secret_prefix"]
    assert prefix and len(prefix) <= 8 and KEY_CANARY.startswith(prefix)
    responses = [r.content.decode() for r in (created, tested, listed, revoked, audit)]
    every = "\n".join([rendered_logs.text, repr(rendered_logs.events), _surfaces(*responses)])
    assert KEY_CANARY not in every
    assert "bad request" not in every
    for response in responses:  # the seal and its key's id are never fields of a response
        assert '"ciphertext"' not in response and '"key_id"' not in response
    # Its prefix names it in lists, never in the audit trail.
    assert prefix not in json.dumps(list(AuditEvent.objects.values("subject_label", "context")))

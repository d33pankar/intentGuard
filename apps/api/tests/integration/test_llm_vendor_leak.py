"""Nothing an Anthropic or a Google call carries leaks (ADR-0036, ADR-0015, slice 4.11).
A transcript canary and a key canary are both echoed in the vendor's error body, as a vendor's
error may echo the request it refused, through the SDK adapters; neither appears in any log
line (`rendered_logs`, the real worker's included), span, stored error field, call row, audit
payload, backfill row or API response. Every searched surface is asserted to hold what it was
searched for, so none can pass empty."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import httpx2
import pytest
from django.test import Client
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from procrastinate.contrib.django.models import ProcrastinateJob

from conftest import RenderedLogs
from intentguard.audit.models import AuditEvent
from intentguard.catalog.models import Product
from intentguard.communications.models import Backfill, Communication, LlmCall
from intentguard.communications.services import IngestRequest, ingest
from intentguard.communications.services import llm as call_path
from intentguard.config import telemetry
from intentguard.orgs.models import Membership, ProviderCredential
from intentguard.worker import tasks
from support.backfills import begin, scored_past
from support.llm import ANTHROPIC_HOST, GOOGLE_HOST, consent, credential, llm_model
from support.models import promoted
from support.shadow import model_cache
from support.worker import run_until_settled

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("llm_enabled", "clean_queue"),
]

# Put together here, so no source line holds either whole.
TRANSCRIPT_CANARY = "quokka" + "marmalade" + "4417"
KEY_CANARY = "sk-" + "leakcanary" + "9f8e7d6c5b4a"
TRANSCRIPT = f"Agent: Any interest? Customer: Yes, send me the {TRANSCRIPT_CANARY} details."
HOSTS = {"anthropic": ANTHROPIC_HOST, "google": GOOGLE_HOST}


class Echoing:
    """A vendor that refuses every request with an error body echoing what it was sent: the
    request's body (the transcript) and its headers (the key)."""

    def __init__(self, status: int) -> None:
        self.status = status
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        echoed = {
            "type": "error",
            "error": {
                "code": self.status,
                "status": "INVALID_ARGUMENT",
                "message": f"bad request: {request.content.decode()}",
                "headers": dict(request.headers),
            },
        }
        return httpx2.Response(self.status, json=echoed)

    def sent_text(self) -> str:
        return "\n".join([r.content.decode() + "\n" + str(dict(r.headers)) for r in self.requests])


@pytest.fixture(params=["anthropic", "google"])
def kind(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture
def spans(monkeypatch: pytest.MonkeyPatch) -> Iterator[InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    provider = telemetry.tracer_provider(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(call_path, "tracer", provider.get_tracer("intentguard.llm"))
    yield exporter


def _echoing(monkeypatch: pytest.MonkeyPatch, status: int) -> Echoing:
    vendor = Echoing(status)
    monkeypatch.setattr(call_path, "TRANSPORT", httpx2.MockTransport(vendor))
    return vendor


def _surfaces(*extra: str) -> str:
    """Every stored field a leak could reach, as text."""
    stored = [
        json.dumps(list(AuditEvent.objects.values("action", "subject_label", "changes", "context")))
    ]
    stored.extend(Communication.objects.values_list("error", flat=True))
    stored.extend(json.dumps(row, default=str) for row in LlmCall.objects.values())
    stored.extend(json.dumps(row, default=str) for row in Backfill.objects.values())
    stored.extend(
        json.dumps({k: v for k, v in row.items() if k != "ciphertext"}, default=str)
        for row in ProviderCredential.objects.values()
    )
    return "\n".join([*stored, *extra])


@pytest.mark.parametrize("status", [401, 400, 429, 500])
@pytest.mark.usefixtures("product")
def test_neither_canary_leaks_from_a_failed_scoring_call(  # noqa: PLR0917 - its fixtures
    owner: Membership,
    kind: str,
    owner_client: Client,
    rendered_logs: RenderedLogs,
    spans: InMemorySpanExporter,
    monkeypatch: pytest.MonkeyPatch,
    status: int,
) -> None:
    vendor = _echoing(monkeypatch, status)
    consent(owner, HOSTS[kind])
    chosen = credential(owner, provider=kind, secret=KEY_CANARY)
    promoted(owner, llm_model(owner, chosen))
    communication = ingest(
        actor=owner,
        request=IngestRequest(
            text=TRANSCRIPT, product_code="gold-card", phone="+91 98765 40021", model="acme-llm"
        ),
    ).communication
    job = ProcrastinateJob.objects.get(args={"communication_id": str(communication.pk)})

    assert run_until_settled(job.pk) == "failed"

    sent = vendor.sent_text()
    assert TRANSCRIPT_CANARY in sent and KEY_CANARY in sent  # they did reach the vendor
    runs = rendered_logs.named("llm_call")
    assert runs and rendered_logs.named("scoring_failed")
    finished = spans.get_finished_spans()
    assert len(finished) == len(runs) == LlmCall.objects.count() > 0
    call = Communication.objects.get(pk=communication.pk)
    assert call.status == "failed"
    assert call.error in {"llm_auth", "llm_rejected", "llm_error", "llm_rate_limited"}

    detail = owner_client.get(f"/api/v1/communications/{communication.pk}")
    listed = owner_client.get("/api/v1/orgs/current/llm-credentials")
    audit = owner_client.get("/api/v1/orgs/current/audit-events")
    assert detail.status_code == listed.status_code == audit.status_code == 200
    for span in finished:
        assert set(span.attributes or {}) <= {"llm.provider", "server.address", "llm.outcome"}
        assert not span.events
    shown_spans = "\n".join(
        json.dumps({"name": s.name, "attributes": dict(s.attributes or {})}) + str(s.status)
        for s in finished
    )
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


def test_neither_canary_leaks_from_a_credentials_test_or_its_responses(  # noqa: PLR0917 - its fixtures
    owner: Membership,
    kind: str,
    owner_client: Client,
    rendered_logs: RenderedLogs,
    spans: InMemorySpanExporter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vendor = _echoing(monkeypatch, 500)
    base_url = {
        "anthropic": "https://api.anthropic.com",
        "google": "https://generativelanguage.googleapis.com",
    }
    created = owner_client.post(
        "/api/v1/orgs/current/llm-credentials",
        {
            "label": "leaky",
            "provider": kind,
            "base_url": base_url[kind],
            "model": "m-test",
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
    assert KEY_CANARY in vendor.sent_text()  # it did go out, in the vendor's header
    assert rendered_logs.named("llm_call") and spans.get_finished_spans()
    responses = [r.content.decode() for r in (created, tested, listed, revoked, audit)]
    every = "\n".join([rendered_logs.text, repr(rendered_logs.events), _surfaces(*responses)])
    assert KEY_CANARY not in every and "bad request" not in every
    for response in responses:
        assert '"ciphertext"' not in response and '"key_id"' not in response


def test_neither_canary_leaks_from_a_backfills_failing_jobs_or_its_responses(  # noqa: PLR0917 - its fixtures
    owner: Membership,
    product: Product,
    kind: str,
    owner_client: Client,
    rendered_logs: RenderedLogs,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    model_cache(monkeypatch, tmp_path)
    vendor = _echoing(monkeypatch, 400)
    consent(owner, HOSTS[kind])
    model = llm_model(owner, credential(owner, provider=kind, secret=KEY_CANARY))
    past = scored_past(owner, product, [TRANSCRIPT, TRANSCRIPT])
    backfill = begin(owner, model, past)

    context = SimpleNamespace(job=SimpleNamespace(id=1, attempts=0, queue="llm"))
    for job in ProcrastinateJob.objects.filter(task_name="shadow_score", status="todo"):
        with pytest.raises(tasks.ShadowScoringFailedError):
            tasks.shadow_score(context, **job.args)  # type: ignore[arg-type]

    backfill.refresh_from_db()
    assert (backfill.failed, backfill.error_code) == (2, "llm_rejected")
    assert TRANSCRIPT_CANARY in vendor.sent_text() and KEY_CANARY in vendor.sent_text()
    detail = owner_client.get(f"/api/v1/backfills/{backfill.pk}")
    listed = owner_client.get(f"/api/v1/models/{model.pk}/backfills")
    audit = owner_client.get("/api/v1/orgs/current/audit-events")
    assert detail.status_code == listed.status_code == audit.status_code == 200
    assert rendered_logs.named("shadow_failed")
    every = "\n".join(
        [
            rendered_logs.text,
            repr(rendered_logs.events),
            _surfaces(detail.content.decode(), listed.content.decode(), audit.content.decode()),
        ]
    )
    for canary in (TRANSCRIPT_CANARY, KEY_CANARY):
        assert canary not in every, canary
    assert "bad request" not in every

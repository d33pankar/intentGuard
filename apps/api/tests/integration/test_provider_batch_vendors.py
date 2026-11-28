"""A provider-batch backfill through the real vendor adapters (ADR-0036, slice 4.11, fix round
1): `llm.batch_client_for` builds the Anthropic or Google client from the credential, the SDK
runs over an in-memory `httpx2` transport that plays the vendor's API, and the jobs of the
`llm` queue submit, poll and store, as a worker does.

What the fake-client tests cannot show: a finished Gemini job's one GET carries every inlined
response, and read under a single call's 64 KiB cap a batch of 150 requests (81 KiB) was an
invalid output for ever, so its backfill waited 48 hours and ended `provider_batch_timeout` with
no rows, every request paid. A read is bounded by the batch (`batch.results_cap`) instead.
"""

from __future__ import annotations

import json
import random
import re
from datetime import timedelta
from pathlib import Path

import httpx2
import pytest
from django.utils import timezone

from intentguard.catalog.models import Product
from intentguard.communications.models import Backfill, BackfillStatus, ShadowAssessment
from intentguard.communications.services import llm as call_path
from intentguard.communications.services import remote_calls
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs.models import Membership
from intentguard.scoring.llm import batch as batch_api
from support.backfills import INTERESTED, begin, scored_past
from support.llm import ANTHROPIC_HOST, GOOGLE_HOST, consent, credential, llm_model
from support.provider_batches import run_poll, run_submit
from support.shadow import model_cache

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("llm_enabled", "clean_queue")]

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}")
RATIONALE = "The customer asked for the details of the card and said yes."
ANSWER = {
    "label": "INTERESTED",
    "p_interested": 0.8,
    "p_uncertain": 0.1,
    "p_disengaged": 0.1,
    "rationale": RATIONALE,
    "quotes": ["send me the details"],
}
GEMINI = "type.googleapis.com/google.ai.generativelanguage.v1main.GenerateContentBatch"
MINUTE = timedelta(minutes=1)


@pytest.fixture(autouse=True)
def _cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return model_cache(monkeypatch, tmp_path)


def _gemini_entry(key: str, index: int) -> dict[str, object]:
    return {
        "response": {
            "candidates": [
                {
                    "content": {"role": "model", "parts": [{"text": json.dumps(ANSWER)}]},
                    "finishReason": "STOP",
                    "index": 0,
                }
            ],
            "usageMetadata": {
                "promptTokenCount": 900,
                "candidatesTokenCount": 60,
                "totalTokenCount": 960,
            },
            "modelVersion": "gemini-test",
            "responseId": f"r{index}",
        },
        "metadata": {"key": key},
    }


class Gemini:
    """The Gemini API for batches: a submission names the keys, the job's GET carries every
    inlined response once it is done."""

    def __init__(self) -> None:
        self.keys: list[str] = []
        self.done = False
        self.body_sizes: list[int] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if request.method == "POST" and path.endswith(":batchGenerateContent"):
            self.keys = list(dict.fromkeys(UUID.findall(request.content.decode())))
            return httpx2.Response(
                200,
                json={
                    "name": "batches/abc",
                    "metadata": {"@type": GEMINI, "state": "BATCH_STATE_PENDING"},
                },
            )
        if request.method == "GET" and path.endswith("/batches/abc"):
            state = "BATCH_STATE_SUCCEEDED" if self.done else "BATCH_STATE_RUNNING"
            metadata: dict[str, object] = {"model": "models/gemini-test", "state": state}
            if self.done:
                metadata["output"] = {
                    "inlinedResponses": {
                        "inlinedResponses": [_gemini_entry(k, i) for i, k in enumerate(self.keys)]
                    }
                }
            body = {"name": "batches/abc", "done": self.done, "metadata": metadata}
            if self.done:
                self.body_sizes.append(len(json.dumps(body)))
            return httpx2.Response(200, json=body)
        return httpx2.Response(404, json={})


def _google(owner: Membership) -> tuple[ModelVersion, Gemini]:
    consent(owner, GOOGLE_HOST)
    return llm_model(owner, credential(owner, provider="google", cap=10_000)), Gemini()


@pytest.mark.parametrize("count", [3, 150])
def test_a_gemini_batch_completes_through_the_service_however_many_responses_one_get_carries(
    owner: Membership,
    product: Product,
    monkeypatch: pytest.MonkeyPatch,
    count: int,
) -> None:
    model, gemini = _google(owner)
    monkeypatch.setattr(
        call_path, "BATCH_CLIENT", None
    )  # the real adapters, built from the credential
    monkeypatch.setattr(call_path, "TRANSPORT", httpx2.MockTransport(gemini))
    past = scored_past(owner, product, [INTERESTED] * count, step=MINUTE)
    backfill = begin(owner, model, past, mode="provider_batch", limit=1000)

    run_submit(backfill)
    backfill.refresh_from_db()
    assert backfill.provider_batch_id == "batches/abc" and len(gemini.keys) == count
    gemini.done = True
    run_poll()

    backfill.refresh_from_db()
    rows = ShadowAssessment.objects.filter(model_version=model).count()
    assert (backfill.status, backfill.done, backfill.failed) == (BackfillStatus.COMPLETED, count, 0)
    assert backfill.error_code == "" and rows == count
    if count >= 150:
        assert gemini.body_sizes[-1] > 64 * 1024  # more than a single call's cap holds
    Backfill.objects.filter(pk=backfill.pk).update(  # not a batch the poll would give up on
        submitted_at=timezone.now() - timedelta(hours=49)
    )
    run_poll()
    backfill.refresh_from_db()
    assert backfill.error_code == "" and backfill.status == BackfillStatus.COMPLETED


class Anthropic:
    """The Message Batches API: a submission names the keys, the results are a stream of lines,
    shuffled, one per request."""

    def __init__(self) -> None:
        self.keys: list[str] = []
        self.state = "in_progress"

    def _batch(self) -> dict[str, object]:
        ended = self.state == "ended"
        return {
            "id": "msgbatch_01",
            "type": "message_batch",
            "processing_status": self.state,
            "request_counts": {
                "processing": 0,
                "succeeded": len(self.keys),
                "errored": 0,
                "canceled": 0,
                "expired": 0,
            },
            "created_at": "2026-11-23T10:00:00Z",
            "expires_at": "2026-11-24T10:00:00Z",
            "ended_at": None,
            "archived_at": None,
            "cancel_initiated_at": None,
            "results_url": (
                f"https://{ANTHROPIC_HOST.split(':')[0]}/v1/messages/batches/msgbatch_01/results"
                if ended
                else None
            ),
        }

    def _line(self, key: str) -> str:
        message = {
            "id": "msg_01",
            "type": "message",
            "role": "assistant",
            "model": "claude-test",
            "content": [{"type": "text", "text": json.dumps(ANSWER)}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 50, "output_tokens": 20},
        }
        return json.dumps({"custom_id": key, "result": {"type": "succeeded", "message": message}})

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if request.method == "POST" and path == "/v1/messages/batches":
            self.keys = [r["custom_id"] for r in json.loads(request.content)["requests"]]
            return httpx2.Response(200, json=self._batch())
        if request.method == "GET" and path.endswith("/results"):
            keys = list(self.keys)
            random.Random(7).shuffle(keys)  # noqa: S311 - a fixed order, not a secret
            return httpx2.Response(200, content=("\n".join(map(self._line, keys)) + "\n").encode())
        if request.method == "GET" and path == "/v1/messages/batches/msgbatch_01":
            return httpx2.Response(200, json=self._batch())
        return httpx2.Response(404, json={})


def test_an_anthropic_batch_completes_through_the_service_with_its_results_in_any_order(
    owner: Membership, product: Product, monkeypatch: pytest.MonkeyPatch
) -> None:
    anthropic = Anthropic()
    monkeypatch.setattr(call_path, "BATCH_CLIENT", None)
    monkeypatch.setattr(call_path, "TRANSPORT", httpx2.MockTransport(anthropic))
    consent(owner, ANTHROPIC_HOST)
    model = llm_model(owner, credential(owner, provider="anthropic", cap=10_000))
    past = scored_past(owner, product, [INTERESTED] * 120, step=MINUTE)
    backfill = begin(owner, model, past, mode="provider_batch", limit=1000)

    run_submit(backfill)
    backfill.refresh_from_db()
    assert backfill.provider_batch_id == "msgbatch_01" and len(anthropic.keys) == 120
    run_poll()  # still processing
    backfill.refresh_from_db()
    assert backfill.status == BackfillStatus.RUNNING
    anthropic.state = "ended"
    run_poll()

    backfill.refresh_from_db()
    assert (backfill.status, backfill.done, backfill.failed) == (BackfillStatus.COMPLETED, 120, 0)
    assert ShadowAssessment.objects.filter(model_version=model).count() == 120


# ---- the largest batch the service allows, read through `batch_client_for` -------------------


def _gemini_all(count: int) -> httpx2.MockTransport:
    keys = [f"00000000-0000-7000-8000-{i:012d}" for i in range(count)]
    output = {
        "inlinedResponses": {
            "inlinedResponses": [_gemini_entry(key, i) for i, key in enumerate(keys)]
        }
    }
    body = {
        "name": "batches/abc",
        "done": True,
        "metadata": {
            "model": "models/gemini-test",
            "state": "BATCH_STATE_SUCCEEDED",
            "output": output,
        },
    }
    return httpx2.MockTransport(lambda request: httpx2.Response(200, json=body))


def test_the_largest_gemini_batch_the_service_allows_is_read_through_the_credentials_client(
    owner: Membership, monkeypatch: pytest.MonkeyPatch
) -> None:
    largest = batch_api.max_requests("google")
    cred = credential(owner, provider="google", cap=10_000)
    monkeypatch.setattr(call_path, "BATCH_CLIENT", None)
    monkeypatch.setattr(call_path, "TRANSPORT", _gemini_all(largest))

    with remote_calls(allowed=True):
        client = call_path.batch_client_for(cred)
        state = client.status("batches/abc", expected=largest)
        items = client.results("batches/abc", expected=largest)

    assert state.state == batch_api.ENDED
    assert len(items) == largest and items[-1].key == f"00000000-0000-7000-8000-{largest - 1:012d}"
    assert all(i.exchange is not None and i.exchange.outcome == "ok" for i in items[:50])


def test_the_largest_anthropic_batch_the_service_allows_is_read_through_the_credentials_client(
    owner: Membership, monkeypatch: pytest.MonkeyPatch
) -> None:
    largest = batch_api.max_requests("anthropic")
    cred = credential(owner, provider="anthropic", cap=10_000)
    anthropic = Anthropic()
    anthropic.keys = [f"00000000-0000-7000-8000-{i:012d}" for i in range(largest)]
    anthropic.state = "ended"
    monkeypatch.setattr(call_path, "BATCH_CLIENT", None)
    monkeypatch.setattr(call_path, "TRANSPORT", httpx2.MockTransport(anthropic))

    with remote_calls(allowed=True):
        items = call_path.batch_client_for(cred).results("msgbatch_01", expected=largest)

    assert len(items) == largest
    assert {i.key for i in items} == set(anthropic.keys)

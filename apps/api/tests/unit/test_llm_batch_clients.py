"""A provider's batch interface through the SDKs' own HTTP hook (ADR-0036, slice 4.11): no
request leaves the test process.

Anthropic's Message Batches and Google's inlined batches: the submission (each request keyed by
what the caller named it, with the request a live call sends), the state each wire value
means, results in any order read by key and never by position, every way a request can end,
a result without our key dropped, a results URL naming another host refused before it is
asked, the line and total bounds on a results stream, and a failure raised as the fixed error
of its outcome."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

import httpx2
import pytest

from intentguard.scoring.llm import anthropic as anthropic_adapter
from intentguard.scoring.llm import batch as batches
from intentguard.scoring.llm import errors, prompt
from intentguard.scoring.llm import google as google_adapter
from intentguard.scoring.llm.batch import BatchRequest

ANTHROPIC_BASE = "https://api.anthropic.com:443"
ANTHROPIC_HOST = "api.anthropic.com:443"
GOOGLE_BASE = "https://generativelanguage.googleapis.com:443"
GOOGLE_HOST = "generativelanguage.googleapis.com:443"
SECRET = "sk-" + "batch" + "unit0123456789"
ANSWER = {
    "label": "INTERESTED",
    "p_interested": 0.7,
    "p_uncertain": 0.2,
    "p_disengaged": 0.1,
    "rationale": "The customer asked for the details.",
    "quotes": ["send me the details"],
}

type Handler = Callable[[httpx2.Request], httpx2.Response]


def requests_for(*keys: str) -> list[BatchRequest]:
    built = prompt.build(prompt.outgoing_text("Customer: send me the details.", region="IN"))
    return [BatchRequest(key, built.messages) for key in keys]


class Played:
    """A transport that records what it was asked, and answers `handler`."""

    def __init__(self, handler: Handler) -> None:
        self.requests: list[httpx2.Request] = []
        self._handler = handler
        self.transport = httpx2.MockTransport(self._record)

    def _record(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self._handler(request)


def anthropic_client(played: Played) -> anthropic_adapter.AnthropicBatches:
    return anthropic_adapter.AnthropicBatches(
        base_url=ANTHROPIC_BASE,
        secret=SECRET,
        host_port=ANTHROPIC_HOST,
        model="claude-test",
        transport=played.transport,
    )


def google_client(played: Played) -> google_adapter.GoogleBatches:
    return google_adapter.GoogleBatches(
        base_url=GOOGLE_BASE,
        secret=SECRET,
        host_port=GOOGLE_HOST,
        model="gemini-test",
        transport=played.transport,
    )


# ---- Anthropic -----------------------------------------------------------------------------


def a_batch(status: str = "in_progress", **extra: object) -> dict[str, object]:
    return {
        "id": "msgbatch_01",
        "type": "message_batch",
        "processing_status": status,
        "request_counts": {
            "processing": 0,
            "succeeded": 0,
            "errored": 0,
            "canceled": 0,
            "expired": 0,
        },
        "created_at": "2026-11-23T10:00:00Z",
        "expires_at": "2026-11-24T10:00:00Z",
        "ended_at": None,
        "archived_at": None,
        "cancel_initiated_at": None,
        "results_url": None,
        **extra,
    }


def a_message(text: str | None = None, stop: str = "end_turn") -> dict[str, object]:
    return {
        "id": "msg_01",
        "type": "message",
        "role": "assistant",
        "model": "claude-test",
        "content": []
        if stop == "refusal"
        else [{"type": "text", "text": text or json.dumps(ANSWER)}],
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": {"input_tokens": 50, "output_tokens": 20},
    }


def a_line(key: str, kind: str, **fields: object) -> str:
    return json.dumps({"custom_id": key, "result": {"type": kind, **fields}})


def a_results(
    *lines: str, url: str = f"https://{ANTHROPIC_HOST}/v1/messages/batches/msgbatch_01/results"
) -> Handler:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("/results"):
            return httpx2.Response(200, content=("\n".join(lines) + "\n").encode())
        return httpx2.Response(200, json=a_batch("ended", results_url=url))

    return handler


def test_anthropic_submits_each_request_under_its_key_with_the_live_requests_params() -> None:
    played = Played(lambda request: httpx2.Response(200, json=a_batch()))
    keys = [str(uuid.uuid4()) for _ in range(3)]
    asked = requests_for(*keys)

    batch_id = anthropic_client(played).submit(asked)

    (request,) = played.requests
    body = json.loads(request.content)
    assert batch_id == "msgbatch_01"
    assert request.method == "POST" and request.url.path == "/v1/messages/batches"
    assert [item["custom_id"] for item in body["requests"]] == keys
    live = anthropic_adapter.request_params("claude-test", asked[0].messages)
    assert all(item["params"] == live for item in body["requests"])
    assert request.headers["authorization"] == f"Bearer {SECRET}"
    assert SECRET not in str(request.url) and not request.url.query
    assert request.headers["anthropic-version"] == anthropic_adapter.API_VERSION
    for forbidden in ('"temperature"', '"top_p"', '"tool_choice"', '"thinking"', '"fallbacks"'):
        assert forbidden not in request.content.decode()


@pytest.mark.parametrize(
    ("status", "state"),
    [
        ("in_progress", batches.IN_PROGRESS),
        ("canceling", batches.IN_PROGRESS),
        ("ended", batches.ENDED),
    ],
)
def test_anthropic_says_where_the_batch_stands(status: str, state: str) -> None:
    played = Played(lambda request: httpx2.Response(200, json=a_batch(status)))

    assert anthropic_client(played).status("msgbatch_01").state == state
    assert played.requests[0].url.path == "/v1/messages/batches/msgbatch_01"


def test_anthropic_results_come_back_keyed_whatever_their_order_and_end() -> None:
    lines = [
        a_line("k3", "expired"),
        a_line("k1", "succeeded", message=a_message()),
        a_line("k5", "succeeded", message=a_message(stop="refusal")),
        a_line(
            "k2", "errored", error={"type": "error", "error": {"type": "api_error", "message": "x"}}
        ),
        a_line("k4", "canceled"),
        a_line("k6", "succeeded", message=a_message("not json")),
        a_line("k7", "succeeded", message=a_message(stop="max_tokens")),
    ]
    played = Played(a_results(*lines))

    items = anthropic_client(played).results("msgbatch_01")

    assert [(item.key, item.result) for item in items] == [
        ("k3", "expired"),
        ("k1", "succeeded"),
        ("k5", "succeeded"),
        ("k2", "errored"),
        ("k4", "canceled"),
        ("k6", "succeeded"),
        ("k7", "succeeded"),
    ]
    outcomes = {item.key: item.exchange.outcome if item.exchange else None for item in items}
    assert outcomes == {
        "k1": "ok",
        "k2": None,
        "k3": None,
        "k4": None,
        "k5": "refused",
        "k6": "invalid_output",
        "k7": "invalid_output",
    }
    ok = next(item for item in items if item.key == "k1")
    assert ok.exchange is not None and ok.exchange.answer is not None
    assert ok.exchange.answer.label == "INTERESTED"
    assert [r.method for r in played.requests] == ["GET", "GET"]  # the batch, then its results


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/results",  # another host
        "https://api.anthropic.com:8443/v1/messages/batches/msgbatch_01/results",  # another port
        # the same host and port in cleartext: the key would travel unencrypted
        "http://api.anthropic.com/v1/messages/batches/msgbatch_01/results",
        "http://api.anthropic.com:443/v1/messages/batches/msgbatch_01/results",
        "https://api.anthropic.com/v1/files",  # another API path: only the batch API's
        "https://api.anthropic.com/v1/../files",
        "https://api.anthropic.com/v1/%2e%2e/files",
        "https://api.anthropic.com/",
    ],
    ids=[
        "host",
        "port",
        "scheme",
        "scheme_and_port",
        "path",
        "dot_dot",
        "encoded_dot_dot",
        "root",
    ],
)
def test_anthropic_results_name_a_place_this_client_may_not_ask(url: str) -> None:
    played = Played(a_results(a_line("k1", "canceled"), url=url))

    with pytest.raises(errors.LlmCallError) as raised:
        anthropic_client(played).results("msgbatch_01")

    # the one request made was for the batch, to the credential's own place: nothing went to `url`
    assert [str(r.url) for r in played.requests] == [
        "https://api.anthropic.com/v1/messages/batches/msgbatch_01"
    ]
    # refused at the transport, or by the SDK before it asks (a path with dots): never requested
    assert raised.value.code in {"llm_rejected", "llm_invalid_output"}
    assert raised.value.__cause__ is None and raised.value.__context__ is None


def test_anthropic_results_at_the_credentials_own_place_are_read() -> None:
    url = "https://api.anthropic.com/v1/messages/batches/msgbatch_01/results"
    played = Played(a_results(a_line("k1", "canceled"), url=url))

    assert [i.key for i in anthropic_client(played).results("msgbatch_01")] == ["k1"]


def test_anthropic_results_stop_at_a_line_the_sdk_cannot_read_and_keep_what_came_before() -> None:
    played = Played(
        a_results(a_line("k1", "canceled"), "{this is not json", a_line("k2", "canceled"))
    )

    items = anthropic_client(played).results("msgbatch_01")

    assert [item.key for item in items] == ["k1"]  # k2 is the caller's to settle as missing


def test_anthropic_results_cut_a_line_and_a_stream_that_grow_past_their_bounds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    huge = a_line("k1", "succeeded", message=a_message("x" * 200_000))
    with pytest.raises(errors.LlmCallError):
        anthropic_client(Played(a_results(huge))).results("msgbatch_01")

    monkeypatch.setattr(batches, "ANTHROPIC_MAX_RESULT_BYTES", 400)
    many = [a_line(f"k{n}", "canceled") for n in range(50)]
    with pytest.raises(errors.LlmCallError):
        anthropic_client(Played(a_results(*many))).results("msgbatch_01")


def test_anthropic_cancel_asks_the_provider() -> None:
    played = Played(lambda request: httpx2.Response(200, json=a_batch("canceling")))

    anthropic_client(played).cancel("msgbatch_01")

    (request,) = played.requests
    assert (request.method, request.url.path) == ("POST", "/v1/messages/batches/msgbatch_01/cancel")


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, errors.LlmAuthError),
        (403, errors.LlmAuthError),
        (429, errors.LlmRateLimitedError),
        (500, errors.LlmProviderError),
        (400, errors.LlmRejectedError),
    ],
)
def test_anthropic_failures_are_the_fixed_error_of_their_outcome(
    status: int, error: type[errors.LlmCallError]
) -> None:
    played = Played(
        lambda request: httpx2.Response(
            status, headers={"retry-after": "12"}, json={"error": {"message": SECRET}}
        )
    )
    client = anthropic_client(played)

    for call in (
        lambda: client.submit(requests_for("k")),
        lambda: client.status("b"),
        lambda: client.cancel("b"),
    ):
        with pytest.raises(error) as raised:
            call()
        assert SECRET not in str(raised.value) and SECRET not in repr(raised.value.__dict__)
        assert raised.value.__cause__ is None and raised.value.__context__ is None
    assert raised.value.retry_after == (12.0 if status in {429, 500} else None)


# ---- Google --------------------------------------------------------------------------------


def g_operation(state: str, **metadata: object) -> dict[str, object]:
    return {
        "name": "batches/abc123",
        "done": state in ("BATCH_STATE_SUCCEEDED", "BATCH_STATE_FAILED"),
        "metadata": {
            "@type": "type.googleapis.com/google.ai.generativelanguage.v1main.GenerateContentBatch",
            "state": state,
            **metadata,
        },
    }


def g_reply(text: str | None = None, finish: str = "STOP") -> dict[str, object]:
    return {
        "candidates": [
            {
                "content": {"role": "model", "parts": [{"text": text or json.dumps(ANSWER)}]},
                "finishReason": finish,
            }
        ],
        "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 20},
    }


def g_ended(*responses: dict[str, object]) -> Handler:
    output = {"inlinedResponses": {"inlinedResponses": list(responses)}}
    return lambda request: httpx2.Response(
        200, json=g_operation("BATCH_STATE_SUCCEEDED", output=output)
    )


def test_google_submits_each_request_with_our_key_in_its_metadata() -> None:
    played = Played(lambda request: httpx2.Response(200, json=g_operation("BATCH_STATE_PENDING")))
    keys = [str(uuid.uuid4()) for _ in range(2)]

    batch_id = google_client(played).submit(requests_for(*keys))

    (request,) = played.requests
    body = json.loads(request.content)
    entries = body["batch"]["inputConfig"]["requests"]["requests"]
    assert batch_id == "batches/abc123"
    assert request.url.path == "/v1beta/models/gemini-test:batchGenerateContent"
    assert [entry["metadata"] for entry in entries] == [{"key": key} for key in keys]
    config = entries[0]["request"]["generationConfig"]
    assert config["temperature"] == 0 and config["responseMimeType"] == "application/json"
    assert entries[0]["request"]["systemInstruction"]["parts"][0]["text"]
    assert request.headers["x-goog-api-key"] == SECRET
    assert SECRET not in str(request.url) and not request.url.query


@pytest.mark.parametrize(
    ("wire", "state"),
    [
        ("BATCH_STATE_PENDING", batches.IN_PROGRESS),
        ("BATCH_STATE_RUNNING", batches.IN_PROGRESS),
        ("BATCH_STATE_UNSPECIFIED", batches.IN_PROGRESS),
        ("BATCH_STATE_SUCCEEDED", batches.ENDED),
        ("BATCH_STATE_FAILED", batches.FAILED),
        ("BATCH_STATE_CANCELLED", batches.CANCELLED),
        ("BATCH_STATE_EXPIRED", batches.EXPIRED),
    ],
)
def test_google_says_where_the_batch_stands(wire: str, state: str) -> None:
    played = Played(lambda request: httpx2.Response(200, json=g_operation(wire)))

    assert google_client(played).status("batches/abc123").state == state
    assert played.requests[0].url.path == "/v1beta/batches/abc123"


def test_google_results_are_keyed_by_the_metadata_and_never_by_position() -> None:
    responses: list[dict[str, object]] = [
        {"metadata": {"key": "k2"}, "response": g_reply()},
        {"metadata": {"key": "k1"}, "error": {"code": 13, "message": "x"}},
        {"metadata": {"key": "k3"}, "response": g_reply(finish="SAFETY")},
        {"metadata": {"key": "k4"}, "response": g_reply("not json")},
        {"response": g_reply()},  # no key of ours: dropped, never matched by its position
        {"metadata": {"other": "k9"}, "response": g_reply()},
    ]
    played = Played(g_ended(*responses))

    items = google_client(played).results("batches/abc123")

    assert [(item.key, item.result) for item in items] == [
        ("k2", "succeeded"),
        ("k1", "errored"),
        ("k3", "succeeded"),
        ("k4", "succeeded"),
    ]
    by_key = {item.key: item.exchange.outcome if item.exchange else None for item in items}
    assert by_key == {"k2": "ok", "k1": None, "k3": "refused", "k4": "invalid_output"}


def test_google_cancel_asks_the_provider() -> None:
    played = Played(lambda request: httpx2.Response(200, json={}))

    google_client(played).cancel("batches/abc123")

    (request,) = played.requests
    assert (request.method, request.url.path) == ("POST", "/v1beta/batches/abc123:cancel")


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, errors.LlmAuthError),
        (429, errors.LlmRateLimitedError),
        (503, errors.LlmProviderError),
        (400, errors.LlmRejectedError),
    ],
)
def test_google_failures_are_the_fixed_error_of_their_outcome(
    status: int, error: type[errors.LlmCallError]
) -> None:
    body = {"error": {"code": status, "status": "X", "message": SECRET}}
    played = Played(lambda request: httpx2.Response(status, json=body))
    client = google_client(played)

    for call in (
        lambda: client.submit(requests_for("k")),
        lambda: client.status("batches/b"),
        lambda: client.cancel("batches/b"),
    ):
        with pytest.raises(error) as raised:
            call()
        assert SECRET not in str(raised.value) and SECRET not in repr(raised.value.__dict__)
        assert raised.value.__cause__ is None and raised.value.__context__ is None


def test_a_batch_that_is_not_named_is_an_invalid_output() -> None:
    played = Played(lambda request: httpx2.Response(200, json={"metadata": {}}))

    with pytest.raises(errors.LlmInvalidOutputError):
        google_client(played).submit(requests_for("k"))


def test_the_limits_of_one_batch() -> None:
    assert not batches.too_large_for_one_batch("anthropic", count=10_000, request_bytes=100 << 20)
    assert batches.too_large_for_one_batch("anthropic", count=100_001, request_bytes=1)
    assert batches.too_large_for_one_batch("anthropic", count=1, request_bytes=257 << 20)
    assert not batches.too_large_for_one_batch("google", count=2_000, request_bytes=19 << 20)
    assert batches.too_large_for_one_batch("google", count=1, request_bytes=21 << 20)
    assert batches.too_large_for_one_batch("openai_compatible", count=1, request_bytes=1)


def test_what_a_batchs_results_may_weigh_follows_the_batch_up_to_a_ceiling() -> None:
    for provider in ("anthropic", "google"):
        assert batches.results_cap(provider, 0) == batches.RESULT_BYTES_FLOOR
        assert batches.results_cap(provider, 150) == (
            batches.RESULT_BYTES_FLOOR + 150 * batches.RESULT_BYTES_PER_REQUEST
        )
        ceiling = batches.results_cap(provider, None)
        assert batches.results_cap(provider, 10**9) == ceiling
        # the largest batch the provider takes is one its results fit
        largest = batches.max_requests(provider)
        assert batches.results_cap(provider, largest) <= ceiling
        assert not batches.too_large_for_one_batch(provider, count=largest, request_bytes=1)
        assert batches.too_large_for_one_batch(provider, count=largest + 1, request_bytes=1)
    assert batches.max_requests("anthropic") >= 10_000  # a backfill's own limit fits


def _google_responses(count: int) -> Handler:
    """A finished Gemini job whose one GET carries `count` inlined responses, each with a
    rationale a few hundred characters long (what a real answer holds)."""
    answer = g_reply(
        json.dumps({**ANSWER, "rationale": ("The customer asked for details. " * 12)[:280]})
    )
    responses = [{"metadata": {"key": f"k{n}"}, "response": answer} for n in range(count)]
    return g_ended(*responses)


@pytest.mark.parametrize("count", [2, 150, 1_000])
def test_a_finished_gemini_jobs_get_is_read_past_a_single_calls_cap(count: int) -> None:
    """The job's GET holds every response: 150 are more than 64 KiB, and read as an invalid
    output they would have kept a batch waiting for two days."""
    played = Played(_google_responses(count))
    client = google_client(played)

    state = client.status("batches/abc123", expected=count)
    items = client.results("batches/abc123", expected=count)

    assert state.state == batches.ENDED
    assert [item.key for item in items] == [f"k{n}" for n in range(count)]
    assert all(item.exchange is not None and item.exchange.outcome == "ok" for item in items)
    assert len(played.requests[0].content or b"") == 0  # a GET
    if count >= 150:
        assert len(played.requests) == 2  # the job's status and its results, one GET each
        assert len(json.dumps(_body_of(played))) > 64 * 1024  # more than a single call may read


def _body_of(played: Played) -> dict[str, object]:
    out = played._handler(played.requests[0])
    parsed: dict[str, object] = json.loads(out.read())
    return parsed


def test_the_largest_gemini_batch_is_read_in_full() -> None:
    largest = batches.max_requests("google")
    played = Played(_google_responses(largest))

    items = google_client(played).results("batches/abc123", expected=largest)

    assert len(items) == largest and items[-1].key == f"k{largest - 1}"


def test_a_read_that_outgrows_the_batchs_bound_is_refused_not_kept_waiting() -> None:
    played = Played(_google_responses(1_000))

    with pytest.raises(errors.LlmInvalidOutputError):
        google_client(played).results("batches/abc123", expected=2)  # far more than two came


def test_anthropics_results_stream_is_bounded_by_the_batch_too() -> None:
    lines = [a_line(f"k{n}", "canceled") for n in range(2_000)]
    played = Played(a_results(*lines))

    assert len(anthropic_client(played).results("msgbatch_01", expected=2_000)) == 2_000
    with pytest.raises(errors.LlmInvalidOutputError):
        anthropic_client(Played(a_results(*lines))).results("msgbatch_01", expected=1)


def _unused(*_: Any) -> None:  # keeps the typing import honest
    return None

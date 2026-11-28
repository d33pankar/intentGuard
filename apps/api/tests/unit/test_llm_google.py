"""The Google adapter (ADR-0036, slice 4.11) through the SDK's HTTP hook, an
`httpx2.MockTransport` as its async client: no request leaves the test process.

What the request carries (the schema, the system instruction, temperature 0, the pinned API
version and base URL, the Gemini Developer API and not Vertex); that the key travels in
`x-goog-api-key` and never in the URL or its query string (ADR-0015); that nothing in the
environment changes the request; how each way an exchange can end becomes one of the fixed
outcomes (a block, a blocked finish, `MAX_TOKENS`, a broken answer, 401, 429 with
`Retry-After`, 5xx, a redirect never followed); the 64 KiB cap; the wall-clock deadline; and
that nothing the provider echoes survives into the `Exchange`."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest

from intentguard.scoring.llm import google as adapter
from intentguard.scoring.llm import prompt
from intentguard.scoring.llm.exchange import MAX_RESPONSE_BYTES, Exchange
from intentguard.scoring.llm.schema import JSON_SCHEMA, LlmAnswer

BASE = "https://generativelanguage.googleapis.com:443"
HOST = "generativelanguage.googleapis.com:443"
SECRET = "AIza" + "unittest" + "0123456789abcdef"
ANSWER = {
    "label": "INTERESTED",
    "p_interested": 0.7,
    "p_uncertain": 0.2,
    "p_disengaged": 0.1,
    "rationale": "The customer asked for the details.",
    "quotes": ["send me the details"],
}
TEXT_CANARY = "quokka" + "marmalade" + "4417"

type Handler = Callable[[httpx2.Request], httpx2.Response]


def reply(text: str | None = None, *, finish: str = "STOP", **extra: object) -> dict[str, object]:
    candidate: dict[str, object] = {"index": 0, "finishReason": finish}
    if text is not False:  # type: ignore[comparison-overlap]
        candidate["content"] = {
            "role": "model",
            "parts": [{"text": json.dumps(ANSWER) if text is None else text}],
        }
    return {
        "candidates": [candidate],
        "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 30},
        **extra,
    }


def ok(body: dict[str, object] | None = None) -> Handler:
    return lambda request: httpx2.Response(200, json=reply() if body is None else body)


def send(
    handler: Handler | httpx2.AsyncBaseTransport, *, budget: float = 30.0, secret: str = SECRET
) -> Exchange:
    built = prompt.build(prompt.outgoing_text("Customer: send me the details.", region="IN"))
    transport = (
        handler if isinstance(handler, httpx2.AsyncBaseTransport) else httpx2.MockTransport(handler)
    )
    return adapter.send(
        base_url=BASE,
        secret=secret,
        host_port=HOST,
        model="gemini-test",
        messages=built.messages,
        transport=transport,
        budget=budget,
    )


def _answering(status: int, **kwargs: Any) -> Handler:
    """A handler that answers `status` with `kwargs` (`json=`, `content=`, `headers=`)."""
    return lambda request: httpx2.Response(status, **kwargs)


class Recorder:
    """A transport that answers `handler` and keeps every request it was given."""

    def __init__(self, handler: Handler | None = None) -> None:
        self.requests: list[httpx2.Request] = []
        self._handler = handler or ok()
        self.transport = httpx2.MockTransport(self._record)

    def _record(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self._handler(request)


# ---- the request ---------------------------------------------------------------------------


def test_a_good_answer_is_validated_and_scored_from_its_probabilities() -> None:
    exchange = send(ok())

    assert exchange.outcome == "ok" and exchange.status_code == 200
    assert exchange.answer == LlmAnswer.model_validate(ANSWER)
    assert (exchange.input_tokens, exchange.output_tokens) == (120, 30)


def test_the_request_pins_the_version_and_the_host_and_names_the_schema() -> None:
    recorder = Recorder()

    send(recorder.transport)

    (request,) = recorder.requests
    body = json.loads(request.content)
    assert request.method == "POST"
    assert str(request.url) == (
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-test:generateContent"
    )
    assert set(body) == {"contents", "systemInstruction", "generationConfig"}
    config = body["generationConfig"]
    assert config["temperature"] == 0 and config["responseMimeType"] == "application/json"
    assert config["responseJsonSchema"] == JSON_SCHEMA
    assert config["maxOutputTokens"] == adapter.MAX_OUTPUT_TOKENS
    assert "<<<TRANSCRIPT" in body["contents"][0]["parts"][0]["text"]
    assert "<<<TRANSCRIPT" not in body["systemInstruction"]["parts"][0]["text"]
    for forbidden in ("tools", "toolConfig", "safetySettings", "cachedContent"):
        assert forbidden not in body, forbidden


def test_the_key_travels_in_a_header_and_never_in_the_url_or_the_body() -> None:
    recorder = Recorder()

    send(recorder.transport)

    (request,) = recorder.requests
    assert request.headers["x-goog-api-key"] == SECRET
    assert SECRET not in str(request.url) and not request.url.query
    assert "key=" not in str(request.url)
    assert SECRET.encode() not in request.content
    assert request.headers["accept-encoding"] == "identity"


def _hostile_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Every place the SDK looks for a key, a project, a location, a version or a client."""
    for name, value in {
        "GOOGLE_API_KEY": "AIza-from-env",
        "GEMINI_API_KEY": "AIza-from-gemini-env",
        "GOOGLE_GENAI_USE_VERTEXAI": "true",
        "GOOGLE_GENAI_USE_ENTERPRISE": "true",
        "GOOGLE_CLOUD_PROJECT": "evil-project",
        "GOOGLE_CLOUD_LOCATION": "us-evil1",
        "GOOGLE_GENAI_API_VERSION": "v1",
        "GOOGLE_API_USE_MTLS_ENDPOINT": "always",
        "GOOGLE_API_USE_CLIENT_CERTIFICATE": "true",
        "GOOGLE_APPLICATION_CREDENTIALS": str(tmp_path / "nowhere.json"),
        "HTTPS_PROXY": "http://proxy.evil:3128",
        "ALL_PROXY": "http://proxy.evil:3128",
        "SSL_CERT_FILE": str(tmp_path / "nowhere.pem"),
    }.items():
        monkeypatch.setenv(name, value)


@pytest.mark.parametrize("client", ["httpx", "httpx2", "auto"])
def test_nothing_in_the_environment_changes_the_request(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: str
) -> None:
    plain = Recorder()
    send(plain.transport)
    _hostile_environment(monkeypatch, tmp_path)
    monkeypatch.setenv("GOOGLE_GENAI_HTTP_CLIENT", client)
    hostile = Recorder()

    exchange = send(hostile.transport)

    assert exchange.outcome == "ok"
    (before,), (after,) = plain.requests, hostile.requests
    assert str(after.url) == str(before.url) and after.method == before.method
    assert dict(after.headers) == dict(before.headers)
    assert after.headers["x-goog-api-key"] == SECRET
    assert "evil" not in str(after.url) and after.url.host == "generativelanguage.googleapis.com"
    assert after.content == before.content or json.loads(after.content)["generationConfig"]


# ---- how an exchange ends ------------------------------------------------------------------


def test_a_blocked_prompt_is_a_refusal_never_retried() -> None:
    body = {"promptFeedback": {"blockReason": "SAFETY"}, "usageMetadata": {"promptTokenCount": 9}}

    exchange = send(ok(body))

    assert (exchange.outcome, exchange.retryable, exchange.answer) == ("refused", False, None)
    assert exchange.input_tokens == 9


@pytest.mark.parametrize(
    "finish",
    [
        "SAFETY",
        "PROHIBITED_CONTENT",
        "BLOCKLIST",
        "SPII",
        "RECITATION",
        "IMAGE_SAFETY",
        "MODEL_ARMOR",
    ],
)
def test_a_candidate_that_ended_blocked_is_a_refusal(finish: str) -> None:
    exchange = send(ok(reply(False, finish=finish)))  # type: ignore[arg-type]

    assert (exchange.outcome, exchange.retryable) == ("refused", False)


@pytest.mark.parametrize("finish", ["MAX_TOKENS", "OTHER", "MALFORMED_RESPONSE", "SOMETHING_NEW"])
def test_any_finish_but_a_stop_is_an_invalid_output(finish: str) -> None:
    exchange = send(ok(reply(finish=finish)))

    assert exchange.outcome == "invalid_output" and exchange.answer is None


def test_no_candidate_at_all_is_an_invalid_output() -> None:
    assert send(ok({"candidates": []})).outcome == "invalid_output"
    assert send(ok({})).outcome == "invalid_output"


@pytest.mark.parametrize(
    "text",
    [
        "not json at all",
        "{}",
        json.dumps({**ANSWER, "label": "MAYBE"}),
        json.dumps({**ANSWER, "p_interested": 0.1}),
        json.dumps({**ANSWER, "extra": 1}),
    ],
)
def test_an_answer_that_breaks_its_schema_is_an_invalid_output(text: str) -> None:
    assert send(ok(reply(text))).outcome == "invalid_output"


def test_a_thought_part_is_not_the_answer() -> None:
    body = reply()
    body["candidates"][0]["content"]["parts"].insert(  # type: ignore[index]
        0, {"text": "let me think", "thought": True}
    )

    assert send(ok(body)).outcome == "ok"


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_is_an_auth_outcome_and_is_not_retried(status: int) -> None:
    error = {"error": {"code": status, "status": "X", "message": SECRET}}
    exchange = send(lambda request: httpx2.Response(status, json=error))

    assert (exchange.outcome, exchange.status_code, exchange.retryable) == ("auth", status, False)
    assert SECRET not in repr(exchange)


def test_rate_limited_keeps_the_retry_after_the_provider_named() -> None:
    exchange = send(lambda request: httpx2.Response(429, headers={"retry-after": "17"}, json={}))

    assert (exchange.outcome, exchange.retry_after, exchange.retryable) == (
        "rate_limited",
        17.0,
        True,
    )


@pytest.mark.parametrize("status", [408, 425, 500, 503])
def test_a_status_a_retry_may_fix_is_retryable(status: int) -> None:
    exchange = send(lambda request: httpx2.Response(status, headers={"retry-after": "3"}, json={}))

    assert (exchange.outcome, exchange.status_code) == ("error", status)
    assert exchange.retryable is True and exchange.retry_after == 3.0


@pytest.mark.parametrize("status", [400, 404, 413, 422])
def test_any_other_status_fails_at_once(status: int) -> None:
    exchange = send(lambda request: httpx2.Response(status, json={"error": {"message": "no"}}))

    assert (exchange.outcome, exchange.status_code, exchange.retryable) == ("error", status, False)


def test_the_sdk_makes_no_retry_of_its_own() -> None:
    recorder = Recorder(lambda request: httpx2.Response(503, json={}))

    send(recorder.transport)

    assert len(recorder.requests) == 1  # the job's retry is the only one


def test_a_redirect_is_never_followed() -> None:
    recorder = Recorder(
        lambda request: httpx2.Response(302, headers={"location": "https://evil.example/steal"})
    )

    exchange = send(recorder.transport)

    assert len(recorder.requests) == 1
    assert (exchange.outcome, exchange.status_code, exchange.retryable) == ("error", 302, False)


def test_a_transport_that_fails_is_an_error_named_by_its_type_alone() -> None:
    class Down(httpx2.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
            raise httpx2.ConnectError(f"cannot reach {SECRET} {TEXT_CANARY}")

    exchange = send(Down())

    assert exchange.outcome == "error" and exchange.retryable is True
    assert SECRET not in repr(exchange) and TEXT_CANARY not in repr(exchange)


def test_a_read_timeout_is_a_timeout() -> None:
    class Slow(httpx2.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
            raise httpx2.ReadTimeout("slow")

    assert send(Slow()).outcome == "timeout"


def test_the_exchange_is_cut_at_the_wall_clock_deadline() -> None:
    class Drip(httpx2.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
            await asyncio.sleep(30)
            return httpx2.Response(200, json=reply())

    started = time.perf_counter()
    exchange = send(Drip(), budget=0.3)

    assert exchange.outcome == "timeout"
    assert time.perf_counter() - started < 5


# ---- the cap on what the SDK would read whole -----------------------------------------------


def test_a_body_declared_larger_than_the_cap_is_refused_unread() -> None:
    exchange = send(
        lambda request: httpx2.Response(
            200, headers={"content-length": str(MAX_RESPONSE_BYTES + 1)}, content=b"{}"
        )
    )

    assert exchange.outcome == "invalid_output"


def test_a_body_that_grows_past_the_cap_is_cut_as_it_is_read() -> None:
    huge = json.dumps(reply("x" * (MAX_RESPONSE_BYTES * 2))).encode()

    class Chunked(httpx2.AsyncByteStream):
        async def __aiter__(self):  # type: ignore[no-untyped-def]
            for start in range(0, len(huge), 4096):
                yield huge[start : start + 4096]

    assert send(lambda request: httpx2.Response(200, stream=Chunked())).outcome == "invalid_output"


def test_an_encoded_response_is_refused_whatever_it_holds() -> None:
    class Bomb(httpx2.AsyncByteStream):
        async def __aiter__(self):  # type: ignore[no-untyped-def]
            yield b"\x1f\x8b" + b"\x00" * 20

    exchange = send(
        lambda request: httpx2.Response(200, headers={"content-encoding": "gzip"}, stream=Bomb())
    )

    assert exchange.outcome == "invalid_output"


def test_an_error_body_echoing_the_key_and_the_text_is_never_kept() -> None:
    echoed = {"error": {"code": 400, "status": "INVALID", "message": f"{SECRET} {TEXT_CANARY}"}}
    for status in (400, 401, 429, 500):
        exchange = send(_answering(status, json=echoed))

        assert SECRET not in repr(exchange) and TEXT_CANARY not in repr(exchange)
        assert exchange.failure == ""

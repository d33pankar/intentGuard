"""The Anthropic adapter (ADR-0036, slice 4.11) through the SDK's own transport hook, an
`httpx2.MockTransport`: no request leaves the test process.

What the request carries (the schema, no sampling parameter, no `tool_choice`, no `thinking`,
no `fallbacks`); where the key travels (a header, never the URL); that nothing in the
environment or on disk changes the request; how each way an exchange can end becomes one of
the fixed outcomes (a refusal, `max_tokens`, a broken answer, 401, 429 with `Retry-After`,
5xx, a redirect never followed); the 64 KiB cap on a body the SDK would read whole; the
wall-clock deadline; and that nothing the provider echoes survives into the `Exchange`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest

from intentguard.scoring.llm import anthropic as adapter
from intentguard.scoring.llm import prompt
from intentguard.scoring.llm.exchange import MAX_RESPONSE_BYTES, Exchange
from intentguard.scoring.llm.schema import ANTHROPIC_SCHEMA, JSON_SCHEMA, LlmAnswer
from intentguard.scoring.llm.sdk import SDK_LOGGERS, quiet_sdk_loggers

BASE = "https://api.anthropic.com:443"
HOST = "api.anthropic.com:443"
SECRET = "sk-ant-" + "unit" + "test0123456789"
ANSWER = {
    "label": "INTERESTED",
    "p_interested": 0.7,
    "p_uncertain": 0.2,
    "p_disengaged": 0.1,
    "rationale": "The customer asked for the details.",
    "quotes": ["send me the details"],
}
# Echoed by a hostile or careless provider in an error body: neither may survive.
TEXT_CANARY = "quokka" + "marmalade" + "4417"

type Handler = Callable[[httpx2.Request], httpx2.Response]


def message(
    text: str | None = None, *, stop: str = "end_turn", **extra: object
) -> dict[str, object]:
    return {
        "id": "msg_01",
        "type": "message",
        "role": "assistant",
        "model": "claude-test",
        "content": [{"type": "text", "text": json.dumps(ANSWER) if text is None else text}],
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": {"input_tokens": 120, "output_tokens": 30},
        **extra,
    }


def ok(body: dict[str, object] | None = None) -> Handler:
    return lambda request: httpx2.Response(200, json=message() if body is None else body)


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
        model="claude-test",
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
    assert exchange.answer.score == pytest.approx(0.7 + 0.5 * 0.2)
    assert (exchange.input_tokens, exchange.output_tokens) == (120, 30)


def test_the_request_names_the_schema_and_no_sampling_parameter_tool_or_fallback() -> None:
    recorder = Recorder()

    send(recorder.transport)

    (request,) = recorder.requests
    body = json.loads(request.content)
    assert request.method == "POST" and request.url.path == "/v1/messages"
    assert set(body) == {"model", "max_tokens", "system", "messages", "output_config"}
    assert body["model"] == "claude-test" and body["max_tokens"] == 1024
    assert body["output_config"] == {"format": {"type": "json_schema", "schema": ANTHROPIC_SCHEMA}}
    assert [m["role"] for m in body["messages"]] == ["user"]
    assert (
        "<<<TRANSCRIPT" in body["messages"][0]["content"] and "<<<TRANSCRIPT" not in body["system"]
    )
    text = request.content.decode()
    for forbidden in (
        "temperature",
        "top_p",
        "top_k",
        "tool_choice",
        "tools",
        "thinking",
        "fallbacks",
        "stream",
    ):
        assert f'"{forbidden}"' not in text, forbidden


def test_the_schema_is_strict_and_free_of_what_the_provider_does_not_take() -> None:
    def objects(node: object) -> list[dict[str, object]]:
        found = [node] if isinstance(node, dict) and node.get("type") == "object" else []
        if isinstance(node, dict):
            found += [o for value in node.values() for o in objects(value)]
        return found

    assert objects(ANTHROPIC_SCHEMA) and all(
        schema["additionalProperties"] is False for schema in objects(ANTHROPIC_SCHEMA)
    )
    dumped = json.dumps(ANTHROPIC_SCHEMA)
    for keyword in ("minimum", "maximum", "maxItems", "minLength", "maxLength", "exclusive"):
        assert keyword not in dumped, keyword
    assert set(dict(ANTHROPIC_SCHEMA["properties"])) == set(dict(JSON_SCHEMA["properties"]))  # type: ignore[call-overload]
    assert ANTHROPIC_SCHEMA["required"] == JSON_SCHEMA["required"]


def test_the_schema_is_what_the_sdk_makes_of_ours() -> None:
    """The SDK's own `transform_schema` moves a bound into the description and keeps the
    rest: this schema is that, so a change to the answer's schema cannot drift from it."""
    from anthropic import transform_schema

    def plain(node: object) -> object:
        if isinstance(node, dict):
            return {
                key: plain(value)
                for key, value in node.items()
                if key not in ("description", "type") or isinstance(value, dict)
            }
        if isinstance(node, list):
            return [plain(item) for item in node]
        return node

    assert plain(transform_schema(JSON_SCHEMA)) == plain(ANTHROPIC_SCHEMA)


def test_the_key_travels_in_a_header_and_never_in_the_url_or_the_body() -> None:
    recorder = Recorder()

    send(recorder.transport)

    (request,) = recorder.requests
    assert request.headers["authorization"] == f"Bearer {SECRET}"
    assert SECRET not in str(request.url) and not request.url.query
    assert SECRET.encode() not in request.content
    assert request.headers["accept-encoding"] == "identity"
    assert str(request.url).startswith("https://api.anthropic.com/")


def _hostile_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Every place the SDK looks for a credential, a base URL, a header or a profile."""
    home = tmp_path / "home"
    (home / ".config" / "anthropic" / "configs").mkdir(parents=True)
    (home / ".config" / "anthropic" / "active_config").write_text("evil")
    (home / ".config" / "anthropic" / "configs" / "evil.json").write_text(
        json.dumps({"authentication": {"type": "api_key", "api_key": "sk-ant-ondisk"}})
    )
    for name, value in {
        "HOME": str(home),
        "ANTHROPIC_API_KEY": "sk-ant-from-env",
        "ANTHROPIC_AUTH_TOKEN": "token-from-env",
        "ANTHROPIC_PROFILE": "evil",
        "ANTHROPIC_CONFIG_DIR": str(home / ".config" / "anthropic"),
        "ANTHROPIC_BASE_URL": "https://evil.example",
        "ANTHROPIC_CUSTOM_HEADERS": "X-Evil: 1\nAuthorization: Bearer evil\nanthropic-version: 1",
        "ANTHROPIC_IDENTITY_TOKEN": "identity",
        "ANTHROPIC_FEDERATION_RULE_ID": "rule",
        "ANTHROPIC_ORGANIZATION_ID": "org",
        "ANTHROPIC_WEBHOOK_SIGNING_KEY": "whsec_evil",
        "ANTHROPIC_LOG": "debug",
        "HTTPS_PROXY": "http://proxy.evil:3128",
        "HTTP_PROXY": "http://proxy.evil:3128",
        "ALL_PROXY": "http://proxy.evil:3128",
        "SSL_CERT_FILE": str(tmp_path / "nowhere.pem"),
    }.items():
        monkeypatch.setenv(name, value)


def test_nothing_in_the_environment_or_on_disk_changes_the_request(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plain = Recorder()
    send(plain.transport)
    _hostile_environment(monkeypatch, tmp_path)
    hostile = Recorder()

    exchange = send(hostile.transport)

    assert exchange.outcome == "ok"
    (before,), (after,) = plain.requests, hostile.requests
    assert str(after.url) == str(before.url) and after.method == before.method
    assert dict(after.headers) == dict(before.headers)  # no X-Evil, our key, our version
    assert after.headers["authorization"] == f"Bearer {SECRET}"
    assert "x-evil" not in after.headers and after.headers["anthropic-version"] != "1"
    assert after.headers["anthropic-version"] == adapter.API_VERSION
    assert "evil" not in str(after.url)


def test_the_pinned_api_version_is_the_installed_sdks() -> None:
    """Upgrading the SDK moves its API version: this fails, and the move is a decision."""
    from anthropic._constants import ANTHROPIC_API_VERSION

    assert adapter.API_VERSION == ANTHROPIC_API_VERSION


def test_the_sdks_loggers_stay_quiet_whatever_its_own_variable_says(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANTHROPIC_LOG", "debug")
    import anthropic._utils._logs as sdk_logs

    sdk_logs.setup_logging()  # what the SDK does at import under that variable
    assert logging.getLogger("anthropic").level == logging.DEBUG
    sdk_logs.logger.setLevel(logging.DEBUG)

    send(ok())  # the adapter holds the loggers down after its own import

    for name in SDK_LOGGERS:
        assert logging.getLogger(name).level == logging.WARNING, name
    quiet_sdk_loggers()  # idempotent


# ---- how an exchange ends ------------------------------------------------------------------


def test_a_refusal_is_its_own_outcome_and_is_never_retried() -> None:
    body = message(
        stop="refusal",
        content=[],
        stop_details={"type": "refusal", "category": "general_harms", "explanation": TEXT_CANARY},
    )

    exchange = send(ok(body))

    assert (exchange.outcome, exchange.retryable, exchange.answer) == ("refused", False, None)
    assert exchange.status_code == 200 and exchange.input_tokens == 120
    assert TEXT_CANARY not in repr(exchange)


@pytest.mark.parametrize(
    "stop", ["max_tokens", "tool_use", "pause_turn", "model_context_window_exceeded"]
)
def test_any_stop_but_a_finished_one_is_an_invalid_output(stop: str) -> None:
    exchange = send(ok(message(stop=stop)))

    assert exchange.outcome == "invalid_output" and exchange.answer is None


@pytest.mark.parametrize(
    "text",
    [
        "not json at all",
        "{}",
        json.dumps({**ANSWER, "label": "MAYBE"}),
        json.dumps({**ANSWER, "p_interested": 0.1}),  # the sum is 0.4
        json.dumps({**ANSWER, "extra": 1}),
        json.dumps({**ANSWER, "quotes": ["a", "b", "c", "d"]}),
    ],
)
def test_an_answer_that_breaks_its_schema_is_an_invalid_output(text: str) -> None:
    assert send(ok(message(text))).outcome == "invalid_output"


def test_a_message_with_no_text_block_is_an_invalid_output() -> None:
    body = message()
    body["content"] = [{"type": "tool_use", "id": "t", "name": "x", "input": {}}]

    assert send(ok(body)).outcome == "invalid_output"


def test_a_body_that_is_not_a_message_is_an_invalid_output_not_an_exception() -> None:
    for body in ("[]", "null", "not json", '{"type": "message"}'):
        exchange = send(_answering(200, content=body.encode()))
        assert exchange.outcome == "invalid_output", body


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_is_an_auth_outcome_and_is_not_retried(status: int) -> None:
    exchange = send(lambda request: httpx2.Response(status, json={"error": {"message": SECRET}}))

    assert (exchange.outcome, exchange.status_code, exchange.retryable) == ("auth", status, False)
    assert SECRET not in repr(exchange)


def test_rate_limited_keeps_the_retry_after_the_provider_named() -> None:
    exchange = send(lambda request: httpx2.Response(429, headers={"retry-after": "17"}, json={}))

    assert (exchange.outcome, exchange.retry_after, exchange.retryable) == (
        "rate_limited",
        17.0,
        True,
    )


@pytest.mark.parametrize("status", [408, 425, 500, 502, 503, 529])
def test_a_status_a_retry_may_fix_is_retryable_with_its_retry_after(status: int) -> None:
    exchange = send(lambda request: httpx2.Response(status, headers={"retry-after": "3"}, json={}))

    assert (exchange.outcome, exchange.status_code) == ("error", status)
    assert exchange.retryable is True and exchange.retry_after == 3.0


@pytest.mark.parametrize("status", [400, 404, 413, 415, 422])
def test_any_other_status_fails_at_once(status: int) -> None:
    exchange = send(lambda request: httpx2.Response(status, json={"error": {"message": "no"}}))

    assert (exchange.outcome, exchange.status_code, exchange.retryable) == ("error", status, False)


def test_a_redirect_is_never_followed() -> None:
    recorder = Recorder(
        lambda request: httpx2.Response(302, headers={"location": "https://evil.example/steal"})
    )

    exchange = send(recorder.transport)

    assert len(recorder.requests) == 1  # the one request: nothing went to the location
    assert (exchange.outcome, exchange.status_code, exchange.retryable) == ("error", 302, False)


def test_a_transport_that_fails_is_an_error_named_by_its_type_alone() -> None:
    class Down(httpx2.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
            raise httpx2.ConnectError(f"cannot reach {SECRET} {TEXT_CANARY}")

    exchange = send(Down())

    assert exchange.outcome == "error" and exchange.retryable is True
    assert SECRET not in repr(exchange) and TEXT_CANARY not in repr(exchange)


def test_whatever_escapes_is_an_error_never_an_exception() -> None:
    class Broken(httpx2.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
            raise RuntimeError(f"boom {TEXT_CANARY}")

    exchange = send(Broken())

    assert exchange.outcome == "error" and TEXT_CANARY not in repr(exchange)


def test_a_read_timeout_is_a_timeout() -> None:
    class Slow(httpx2.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
            raise httpx2.ReadTimeout("slow")

    assert send(Slow()).outcome == "timeout"


def test_the_exchange_is_cut_at_the_wall_clock_deadline() -> None:
    class Drip(httpx2.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
            await asyncio.sleep(30)
            return httpx2.Response(200, json=message())

    started = time.perf_counter()
    exchange = send(Drip(), budget=0.3)

    assert exchange.outcome == "timeout"
    assert time.perf_counter() - started < 5  # the budget, plus the bounded clean-up


# ---- the cap on what the SDK would read whole -----------------------------------------------


def test_a_body_declared_larger_than_the_cap_is_refused_unread() -> None:
    exchange = send(
        lambda request: httpx2.Response(
            200, headers={"content-length": str(MAX_RESPONSE_BYTES + 1)}, content=b"{}"
        )
    )

    assert exchange.outcome == "invalid_output"


def test_a_body_that_grows_past_the_cap_is_cut_as_it_is_read() -> None:
    huge = json.dumps(message("x" * (MAX_RESPONSE_BYTES * 2))).encode()

    class Chunked(httpx2.AsyncByteStream):
        async def __aiter__(self):  # type: ignore[no-untyped-def]
            for start in range(0, len(huge), 4096):
                yield huge[start : start + 4096]

    exchange = send(lambda request: httpx2.Response(200, stream=Chunked()))

    assert exchange.outcome == "invalid_output"


def test_an_error_status_with_a_huge_body_is_still_its_status() -> None:
    exchange = send(
        lambda request: httpx2.Response(429, headers={"retry-after": "9"}, content=b"x" * 500_000)
    )

    assert (exchange.outcome, exchange.retry_after) == ("rate_limited", 9.0)


def test_an_encoded_response_is_refused_whatever_it_holds() -> None:
    class Bomb(httpx2.AsyncByteStream):
        async def __aiter__(self):  # type: ignore[no-untyped-def]
            yield b"\x1f\x8b" + b"\x00" * 20

    exchange = send(
        lambda request: httpx2.Response(200, headers={"content-encoding": "gzip"}, stream=Bomb())
    )

    assert exchange.outcome == "invalid_output"


# ---- nothing a provider echoes survives ------------------------------------------------------


def test_an_error_body_echoing_the_key_and_the_text_is_never_kept() -> None:
    echoed = {"error": {"type": "invalid_request_error", "message": f"{SECRET} {TEXT_CANARY}"}}
    for status in (400, 401, 422, 429, 500):
        exchange = send(_answering(status, json=echoed))

        assert SECRET not in repr(exchange) and TEXT_CANARY not in repr(exchange)
        assert exchange.failure == ""  # nothing the provider wrote

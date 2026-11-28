"""The OpenAI-compatible adapter (ADR-0036) through `httpx.MockTransport`: no request
leaves the test process. A good answer; invalid JSON; a schema violation; 401 and 403;
429 with `Retry-After`; 5xx; a timeout; an oversized body; a redirect, never followed; an
encoded body; the model's refusal; which statuses may be retried; hostile headers, which
end as an outcome and never escape. The request carries the schema, temperature 0, a
seed, `max_tokens` 1024 and no tools, and the key in its header alone. The wall-clock
deadline over a whole exchange is held against real sockets in
`test_llm_adapter_deadline.py`."""

from __future__ import annotations

import asyncio
import importlib.util
import inspect
import json
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest

from intentguard.config import telemetry
from intentguard.scoring.llm import errors, prompt
from intentguard.scoring.llm import openai_compatible as adapter
from intentguard.scoring.llm.schema import RESPONSE_FORMAT, LlmAnswer

BASE = "https://api.openai.com:443/v1"
SECRET = "sk-test-adapter-0123456789"
ANSWER = {
    "label": "INTERESTED",
    "p_interested": 0.7,
    "p_uncertain": 0.2,
    "p_disengaged": 0.1,
    "rationale": "The customer asked for the details.",
    "quotes": ["send me the details"],
}

type Handler = Callable[[httpx.Request], httpx.Response]


def completion(content: object, **extra: object) -> dict[str, object]:
    message = {"role": "assistant", "content": content, "refusal": None, **extra}
    return {
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 120, "completion_tokens": 30},
    }


def ok(content: object, **extra: object) -> Handler:
    return lambda request: httpx.Response(200, json=completion(content, **extra))


def send(handler: Handler) -> adapter.Exchange:
    built = prompt.build(prompt.outgoing_text("Customer: send me the details.", region="IN"))
    return adapter.send(
        base_url=BASE,
        secret=SECRET,
        model="gpt-test",
        messages=built.messages,
        transport=httpx.MockTransport(handler),
    )


async def _chunks(*parts: bytes) -> AsyncIterator[bytes]:
    for part in parts:
        yield part


def test_a_good_answer_is_validated_and_scored_from_its_probabilities() -> None:
    exchange = send(ok(json.dumps(ANSWER)))

    assert exchange.outcome == "ok" and exchange.status_code == 200
    assert exchange.answer == LlmAnswer.model_validate(ANSWER)
    assert exchange.answer.score == pytest.approx(0.7 + 0.5 * 0.2)
    assert (exchange.input_tokens, exchange.output_tokens) == (120, 30)
    assert exchange.latency_ms >= 0


def test_the_request_names_the_schema_temperature_zero_a_seed_and_no_tools() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=completion(json.dumps(ANSWER)))

    send(handler)

    (request,) = seen
    body = json.loads(request.content)
    assert request.method == "POST"
    assert (request.url.scheme, request.url.host, request.url.port) == (
        "https",
        "api.openai.com",
        None,
    )
    assert request.url.path == "/v1/chat/completions" and not request.url.query
    assert request.headers["Authorization"] == f"Bearer {SECRET}"
    assert request.headers["Accept-Encoding"] == "identity"
    assert body["response_format"] == RESPONSE_FORMAT
    assert body["temperature"] == 0 and body["seed"] == adapter.SEED
    assert body["max_tokens"] == adapter.MAX_TOKENS == 1024
    assert "tools" not in body and "tool_choice" not in body and "functions" not in body
    assert SECRET not in request.content.decode()


def test_no_key_no_authorization_header() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=completion(json.dumps(ANSWER)))

    built = prompt.build(prompt.outgoing_text("Customer: ok then.", region="IN"))
    adapter.send(
        base_url=BASE,
        secret="",
        model="m",
        messages=built.messages,
        transport=httpx.MockTransport(handler),
    )

    assert "Authorization" not in seen[0].headers


@pytest.mark.parametrize(
    "content",
    [
        "not json at all",
        '{"label": "INTERESTED"',
        json.dumps({**ANSWER, "label": "MAYBE"}),
        json.dumps({**ANSWER, "p_interested": 0.9}),  # sums to 1.2
        json.dumps({**ANSWER, "p_interested": 0.73}),  # sums to 1.03: past the 0.02 slack
        json.dumps({**ANSWER, "p_interested": -0.1, "p_disengaged": 0.9}),
        json.dumps({**ANSWER, "rationale": "x" * 301}),
        json.dumps({**ANSWER, "quotes": ["a", "b", "c", "d"]}),
        json.dumps({**ANSWER, "quotes": ["q" * 301]}),
        json.dumps({**ANSWER, "extra": "field"}),
        json.dumps({k: v for k, v in ANSWER.items() if k != "quotes"}),
        '{"label": "INTERESTED", "p_interested": NaN, "p_uncertain": 0, "p_disengaged": 0,'
        ' "rationale": "", "quotes": []}',
        None,
        42,
    ],
)
def test_an_answer_that_breaks_the_schema_is_invalid_output(content: object) -> None:
    exchange = send(ok(content))

    assert exchange.outcome == "invalid_output" and exchange.answer is None


@pytest.mark.parametrize(
    "body",
    [b"", b"<html>", b"[]", b'{"choices": []}', b'{"choices": [{"message": "x"}]}', b"[" * 5000],
)
def test_an_envelope_that_is_not_a_completion_is_invalid_output(body: bytes) -> None:
    exchange = send(lambda request: httpx.Response(200, content=body))

    assert exchange.outcome == "invalid_output"


def test_the_models_refusal_is_its_own_outcome() -> None:
    exchange = send(ok(None, refusal="I can't help with that."))

    assert exchange.outcome == "refused" and exchange.answer is None


@pytest.mark.parametrize("status", [401, 403])
def test_an_auth_failure_is_auth_and_its_body_is_never_read(status: int) -> None:
    exchange = send(lambda request: httpx.Response(status, json={"error": SECRET}))

    assert exchange.outcome == "auth" and exchange.status_code == status
    assert exchange.retry_after is None


def test_rate_limited_honours_retry_after_in_seconds() -> None:
    exchange = send(lambda request: httpx.Response(429, headers={"Retry-After": "17"}))

    assert exchange.outcome == "rate_limited" and exchange.retry_after == 17.0


def test_retry_after_as_a_date_and_capped_at_ten_minutes() -> None:
    later = format_datetime(datetime.now(UTC) + timedelta(seconds=120), usegmt=True)
    dated = send(lambda request: httpx.Response(429, headers={"Retry-After": later}))
    huge = send(lambda request: httpx.Response(503, headers={"Retry-After": "86400"}))
    junk = send(lambda request: httpx.Response(429, headers={"Retry-After": "soon"}))

    assert dated.retry_after is not None and 100 <= dated.retry_after <= 120
    assert huge.outcome == "error" and huge.retry_after == adapter.RETRY_AFTER_MAX
    assert junk.retry_after is None


def test_a_server_error_is_error() -> None:
    exchange = send(lambda request: httpx.Response(500, text="boom: " + SECRET))

    assert exchange.outcome == "error" and exchange.status_code == 500


def test_a_timeout_is_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out reading https://api.openai.com", request=request)

    assert send(handler).outcome == "timeout"


def test_a_connection_failure_is_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    assert send(handler).outcome == "error"


def test_an_oversized_body_is_refused_by_its_length_or_as_it_streams() -> None:
    big = json.dumps(completion(json.dumps({**ANSWER, "rationale": ""}) + " " * 70_000))
    declared = send(lambda request: httpx.Response(200, content=big.encode()))

    def streamed(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_chunks(*[b"x" * 8192] * 20))  # no length

    assert declared.outcome == "invalid_output"
    assert send(streamed).outcome == "invalid_output"


def test_a_redirect_is_never_followed() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.host == "api.openai.com":
            return httpx.Response(307, headers={"Location": "http://169.254.169.254/latest"})
        return httpx.Response(200, json=completion(json.dumps(ANSWER)))

    exchange = send(handler)

    assert exchange.outcome == "error" and exchange.status_code == 307
    assert exchange.retryable is False
    assert calls == ["https://api.openai.com/v1/chat/completions"]  # one request, no other


def test_an_encoded_body_is_refused() -> None:
    exchange = send(
        lambda request: httpx.Response(
            200, content=_chunks(b"\x1f\x8b..."), headers={"Content-Encoding": "gzip"}
        )
    )

    assert exchange.outcome == "invalid_output"


def test_the_client_reads_nothing_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    monkeypatch.setenv("NETRC", "/nonexistent")

    client = adapter.egress_client()
    assert client.trust_env is False
    assert client.follow_redirects is False
    assert client.timeout.connect == adapter.CONNECT_TIMEOUT
    assert client.timeout.read == adapter.READ_TIMEOUT
    asyncio.run(client.aclose())


def test_no_instrumentation_traces_httpx() -> None:
    """An httpx instrumentation would record each request's URL and headers on a span:
    none is installed, and only Django and psycopg are instrumented. The call path's own
    span carries the provider, the host and the outcome alone (`test_llm_leak`)."""
    assert importlib.util.find_spec("opentelemetry.instrumentation.httpx") is None
    assert "httpx" not in inspect.getsource(telemetry.instrument)


@pytest.mark.parametrize("status", [408, 425, 500, 502, 503, 504, 599])
def test_a_timeout_too_early_or_a_server_error_may_be_retried(status: int) -> None:
    exchange = send(lambda request: httpx.Response(status))

    assert (exchange.outcome, exchange.status_code, exchange.retryable) == ("error", status, True)


@pytest.mark.parametrize("status", [301, 302, 307, 400, 404, 405, 409, 413, 415, 422, 451])
def test_any_other_status_fails_at_once_and_is_recorded(status: int) -> None:
    """A retry cannot fix a malformed request, a missing route or a refused model: it
    would spend paid or capped calls for nothing."""
    exchange = send(lambda request: httpx.Response(status, headers={"Location": "https://x/"}))

    assert (exchange.outcome, exchange.status_code, exchange.retryable) == ("error", status, False)
    assert errors.error_for(exchange.outcome, retryable=exchange.retryable).code == "llm_rejected"


@pytest.mark.parametrize(
    "value",
    [
        "²".encode(),  # str.isdigit() accepts it, float() does not
        "①".encode(),
        "٣".encode(),
        b"-5",
        b"1e9",
        b"9999999999",
        b"Mon, 01 Jan 2024 00:00:00 +99999999999999999999",
        b"Mon, 99 Foo 2024 25:61:61 GMT",
        b"\xff\xfe",
        b"",
    ],
)
def test_a_hostile_retry_after_is_ignored_never_raised(value: bytes) -> None:
    exchange = send(lambda request: httpx.Response(429, headers=[(b"retry-after", value)]))

    assert exchange.outcome == "rate_limited" and exchange.retry_after is None


@pytest.mark.parametrize("value", ["²".encode(), b"-1", b"\xff", b"12345678901234567890"])
def test_a_hostile_content_length_never_escapes(value: bytes) -> None:
    exchange = send(
        lambda request: httpx.Response(
            200, content=_chunks(b"{}"), headers=[(b"content-length", value)]
        )
    )

    assert exchange.outcome in {"invalid_output", "error"}


def test_whatever_escapes_the_exchange_is_an_error_named_by_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The catch-all: one outcome per attempt, so one call row, and nothing the provider
    wrote in an exception's message reaches an error field (its type only)."""

    async def broken(**kwargs: object) -> adapter.Exchange:
        raise ValueError("provider text: " + SECRET)

    monkeypatch.setattr(adapter, "_exchange", broken)

    exchange = send(answering_never)

    assert (exchange.outcome, exchange.failure) == ("error", "ValueError")
    assert SECRET not in repr(exchange)


def answering_never(request: httpx.Request) -> httpx.Response:  # pragma: no cover - unused
    raise AssertionError("no request is made")


def test_a_sum_within_two_hundredths_is_renormalised_and_says_so() -> None:
    exchange = send(ok(json.dumps({**ANSWER, "p_interested": 0.715})))  # sums to 1.015

    assert exchange.outcome == "ok" and exchange.answer is not None
    answer = exchange.answer
    assert answer.renormalised is True
    assert answer.p_interested + answer.p_uncertain + answer.p_disengaged == pytest.approx(1.0)
    assert answer.p_interested == pytest.approx(0.715 / 1.015)
    assert send(ok(json.dumps(ANSWER))).answer.renormalised is False  # type: ignore[union-attr]


def test_control_and_format_characters_are_stripped_from_the_answers_words() -> None:
    """A NUL would make Postgres refuse the evidence and the job spend four paid calls;
    ESC and bidi overrides would mislead a reader."""
    dirty = {
        **ANSWER,
        "rationale": "reads as\x00 interested\x1b[31m \u202ekcab\u202c\nsecond line\tok",
        "quotes": ["send me\u200b the details\x00"],
    }
    exchange = send(ok(json.dumps(dirty)))

    assert exchange.answer is not None
    assert exchange.answer.rationale == "reads as interested[31m kcab\nsecond line\tok"
    assert exchange.answer.quotes == ["send me the details"]


def test_the_send_runs_inside_a_caller_that_already_runs_an_event_loop() -> None:
    async def caller() -> adapter.Exchange:
        return send(ok(json.dumps(ANSWER)))

    assert asyncio.run(caller()).outcome == "ok"

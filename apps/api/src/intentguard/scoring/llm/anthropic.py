"""The Anthropic adapter (ADR-0036, slice 4.11): the official `anthropic` SDK, imported inside
the call, for one Messages request and for the Message Batches API.

**The request** (`request_params`): `model`, `max_tokens`, the system prompt, one user message,
and `output_config.format` of type `json_schema` with `ANTHROPIC_SCHEMA`; with a format set the
first `text` block holds the JSON. Nothing else: no `temperature`, `top_p` or `top_k` (API
version 2026-10-21 rejects them on every model), no `tool_choice` (a forced choice is a 400 on
current models), no `thinking` (omitting it is valid on every current model), and no server-side
`fallbacks`: the version that scores is pinned (ADR-0030), so no other model may answer.

**What it is given** (`sdk`): the key, the base URL and `max_retries=0` explicitly, so the SDK
looks in no environment variable (`ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`,
`ANTHROPIC_PROFILE`, the workload-identity variables, `ANTHROPIC_BASE_URL`,
`ANTHROPIC_CUSTOM_HEADERS`) and on no disk (`~/.config/anthropic`), makes no retry and
traces nothing (`open_telemetry=False`); an HTTP client of ours (no redirect, nothing from the
environment) over a transport that holds each request to the credential's host and a fixed set
of headers, sets the key last (the SDK sends it as `Authorization: Bearer`) and pins the API
version, and cuts a response at 64 KiB as it is read. A request goes to the credential's own
scheme, host and port and to `/v1/messages` only; a batch's to `/v1/messages/batches`, where a
batch's `results_url` (provider-supplied, and followed with the key) must lead too.

**Outcomes** (`Exchange`, as every adapter's): `stop_reason` is read first. `refusal` is
`refused` (never retried, and no other model tried); `max_tokens`, and any stop other than
`end_turn` or `stop_sequence`, is `invalid_output`; otherwise the first `text` block is parsed
and validated. Errors are made from the status the transport saw, never from the SDK's
exception: 401 and 403 `auth`, 429 `rate_limited` with `Retry-After`, 408, 425 and 5xx
`error` (retried), any other status `error` (not retried). A provider's error body is never
read here.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, Final

import httpx2

from intentguard.scoring.llm import batch as batches
from intentguard.scoring.llm.exchange import (
    CONNECT_TIMEOUT,
    INVALID_OUTPUT,
    MAX_TOKENS,
    OK,
    READ_TIMEOUT,
    REFUSED,
    TOTAL_TIMEOUT,
    Exchange,
    run_exchange,
    token_count,
)
from intentguard.scoring.llm.prompt import split_system
from intentguard.scoring.llm.schema import ANTHROPIC_SCHEMA, parse_answer
from intentguard.scoring.llm.sdk import (
    MAX_LINE_BYTES,
    Bounds,
    Pin,
    Seen,
    failed_exchange,
    quiet_sdk_loggers,
    run_sdk_call,
    sealed_client,
)

if TYPE_CHECKING:
    from anthropic import AsyncAnthropic

PROVIDER: Final = "anthropic"
# The API version the adapter speaks, set on every request by the sealed transport (the
# environment could otherwise replace it): a test holds it to the installed SDK's.
API_VERSION: Final = "2026-10-21"
# Where each way out may go (the sealed transport refuses any other path, whatever the SDK or
# the provider names): a request under `/v1/messages`, the batch interface under
# `/v1/messages/batches`, which is also where its `results_url` must lead.
MESSAGES_PATH: Final = "/v1/messages"
BATCHES_PATH: Final = "/v1/messages/batches"
BATCH_TIMEOUT: Final = 600.0  # a submission or a results read moves megabytes: ten minutes
FINISHED_STOPS: Final = frozenset({"end_turn", "stop_sequence"})


def request_params(
    model: str, messages: Sequence[Mapping[str, str]], *, max_tokens: int = MAX_TOKENS
) -> dict[str, Any]:
    """The keyword arguments of one `messages.create` (and of one batch request's `params`):
    exactly these, and no sampling parameter, `tool_choice`, `thinking` or `fallbacks`."""
    system, user = split_system(messages)
    return {
        "model": model,
        "max_tokens": max_tokens,
        "system": system,
        "messages": [{"role": "user", "content": user}],
        "output_config": {"format": {"type": "json_schema", "schema": ANTHROPIC_SCHEMA}},
    }


def send(
    *,
    base_url: str,
    secret: str,
    host_port: str,
    model: str,
    messages: Sequence[Mapping[str, str]],
    transport: httpx2.AsyncBaseTransport | None = None,
    budget: float = TOTAL_TIMEOUT,
) -> Exchange:
    """One Messages request under the wall-clock `budget`; its outcome, never an exception."""
    return run_exchange(
        _exchange(
            base_url=base_url,
            secret=secret,
            host_port=host_port,
            model=model,
            messages=messages,
            transport=transport,
            budget=budget,
        )
    )


def _forced(secret: str) -> dict[str, str]:
    """The headers the transport sets last: the key (the SDK sends it as a bearer token) and
    the API version."""
    return {"authorization": f"Bearer {secret}", "anthropic-version": API_VERSION}


def _client(base_url: str, secret: str, http: httpx2.AsyncClient) -> AsyncAnthropic:
    """The SDK's async client, given everything explicitly (see the module docstring)."""
    import anthropic

    quiet_sdk_loggers()
    return anthropic.AsyncAnthropic(
        api_key=secret,
        base_url=base_url,
        max_retries=0,
        http_client=http,
        timeout=httpx2.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT),
        open_telemetry=False,
    )


def _timeout_types() -> tuple[type[BaseException], ...]:
    import anthropic

    return (anthropic.APITimeoutError,)


async def _exchange(
    *,
    base_url: str,
    secret: str,
    host_port: str,
    model: str,
    messages: Sequence[Mapping[str, str]],
    transport: httpx2.AsyncBaseTransport | None,
    budget: float,
) -> Exchange:
    seen = Seen()
    http = sealed_client(
        transport=transport,
        pin=Pin.of(base_url, host_port, MESSAGES_PATH),
        forced=_forced(secret),
        seen=seen,
    )
    deadline = asyncio.timeout(budget)
    try:
        async with deadline, http:
            client = _client(base_url, secret, http)
            message = await client.messages.create(**request_params(model, messages))
            return parsed_message(message, seen.status_code)
    except Exception as exc:  # an SDK's own error classes, wrapped or not: only what was seen
        return failed_exchange(exc, seen, timeouts=_timeout_types(), expired=deadline.expired())


def parsed_message(message: object, status: int | None) -> Exchange:
    """The outcome of a Messages answer, or of a batch request's `succeeded` message:
    `stop_reason` first, then the first text block."""
    usage = getattr(message, "usage", None)
    tokens_in = token_count(getattr(usage, "input_tokens", None))
    tokens_out = token_count(getattr(usage, "output_tokens", None))
    stop = getattr(message, "stop_reason", None)
    if stop == "refusal":
        return Exchange(REFUSED, status, tokens_in, tokens_out, retryable=False)
    if stop not in FINISHED_STOPS:  # `max_tokens`, a tool call, a paused turn, nothing
        return Exchange(INVALID_OUTPUT, status, tokens_in, tokens_out)
    text = next(
        (
            block.text
            for block in getattr(message, "content", None) or []
            if getattr(block, "type", None) == "text"
            and isinstance(getattr(block, "text", None), str)
        ),
        None,
    )
    if text is None:
        return Exchange(INVALID_OUTPUT, status, tokens_in, tokens_out)
    try:
        answer = parse_answer(text)
    except ValueError:  # pydantic's ValidationError among them
        return Exchange(INVALID_OUTPUT, status, tokens_in, tokens_out)
    return Exchange(OK, status, tokens_in, tokens_out, answer=answer)


# ---- Message Batches -----------------------------------------------------------------------


class AnthropicBatches:
    """`BatchClient` over the Message Batches API: `create`, `retrieve`, `results`, `cancel`.
    Each call runs under its own wall-clock budget and its own client; a failure raises the
    `LlmCallError` of its outcome (`errors.error_for`), a fixed code with no SDK exception
    behind it. A results stream is bounded per line and in all (`batch.results_cap`)."""

    def __init__(
        self,
        *,
        base_url: str,
        secret: str,
        host_port: str,
        model: str,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url
        self._secret = secret
        self._host_port = host_port
        self._model = model
        self._transport = transport

    def submit(self, requests: Sequence[batches.BatchRequest]) -> str:
        params = [
            {
                "custom_id": request.key,
                "params": request_params(self._model, request.messages),
            }
            for request in requests
        ]

        async def call(client: AsyncAnthropic) -> str:
            created = await client.messages.batches.create(requests=params)  # type: ignore[arg-type]
            return str(created.id)

        return self._run(call, budget=BATCH_TIMEOUT)

    def status(self, batch_id: str, *, expected: int | None = None) -> batches.BatchStatus:
        async def call(client: AsyncAnthropic) -> batches.BatchStatus:
            found = await client.messages.batches.retrieve(batch_id)
            if found.processing_status == "ended":
                return batches.BatchStatus(batches.ENDED)
            return batches.BatchStatus(batches.IN_PROGRESS)

        return self._run(call)

    def cancel(self, batch_id: str) -> None:
        async def call(client: AsyncAnthropic) -> None:
            await client.messages.batches.cancel(batch_id)

        self._run(call)

    def results(self, batch_id: str, *, expected: int | None = None) -> list[batches.BatchItem]:
        async def call(client: AsyncAnthropic) -> list[batches.BatchItem]:
            items: list[batches.BatchItem] = []
            stream = await client.messages.batches.results(batch_id)
            try:
                async for line in stream:
                    items.append(_item(line))
            except ValueError:
                # A line the SDK could not read ends the stream; what was read stands, and
                # the requests it did not reach are the caller's to settle as missing.
                if not items:
                    raise
            return items

        bounds = Bounds(batches.results_cap(PROVIDER, expected), MAX_LINE_BYTES)
        return self._run(call, budget=BATCH_TIMEOUT, bounds=bounds)

    def _run[T](
        self,
        call: Callable[[AsyncAnthropic], Awaitable[T]],
        *,
        budget: float = TOTAL_TIMEOUT,
        bounds: Bounds | None = None,
    ) -> T:
        return run_sdk_call(
            lambda http: call(_client(self._base_url, self._secret, http)),
            transport=self._transport,
            pin=Pin.of(self._base_url, self._host_port, BATCHES_PATH),
            forced=_forced(self._secret),
            bounds=bounds or Bounds(),
            budget=budget,
            timeouts=_timeout_types,
        )


def _item(line: object) -> batches.BatchItem:
    """One results line: the key it was submitted under and how its request ended."""
    key = str(getattr(line, "custom_id", ""))
    result = getattr(line, "result", None)
    kind = getattr(result, "type", None)
    if kind == "succeeded":
        exchange = parsed_message(getattr(result, "message", None), 200)
        return batches.BatchItem(key, batches.SUCCEEDED, exchange)
    if kind == "canceled":
        return batches.BatchItem(key, batches.CANCELED)
    if kind == "expired":
        return batches.BatchItem(key, batches.EXPIRED_ITEM)
    return batches.BatchItem(key, batches.ERRORED)  # `errored`, or a kind this build lacks

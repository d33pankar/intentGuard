"""The OpenAI-compatible adapter (ADR-0036): one `POST {base_url}/chat/completions`.

The request asks for the answer's JSON schema (`response_format` of type `json_schema`),
`temperature` 0, a fixed `seed` and `max_tokens`, and no tool calls. The client
(`egress_client`, httpx's `AsyncClient`) follows no redirect, reads nothing from the
environment (`trust_env=False`: no proxy variable, no `.netrc`), verifies certificates,
and waits at most 5 seconds to connect and 60 for each read. Over all of it, from the
connection to the last byte of the body, runs a wall-clock deadline (`TOTAL_TIMEOUT`,
under `asyncio.timeout`): a server that drips its headers or its body, or floods `1xx`
interim responses, is cut there, whatever each read waits. `send` runs the exchange on
an event loop of its own in the caller's thread (`exchange.run_exchange`: `asyncio.run` without
its wait for the default executor's threads, which a DNS lookup that stalls would make it
sit through), so the job, the shadow job or the API thread that called it is held for at
most the budget, plus a bounded clean-up (`CLEANUP_TIMEOUT`).

The response is read raw, uncompressed (`Accept-Encoding: identity`; any other encoding
is refused) and capped at `MAX_RESPONSE_BYTES`. What the adapter gives back is an
`Exchange`: a fixed `outcome`, whether running again may help (`retryable`), the status
code, the token counts and the latency, and the validated answer when there is one. It
never raises: whatever the provider sends (a hostile header, a broken protocol) or a
transport does ends as an outcome (`error` at worst), so the call path writes exactly one
call row per attempt and nothing provider-controlled reaches an error field. The body of
an error response is never read: it may echo the request (the transcript, the key).

The `Authorization` header is built here, inside the request, from the secret the call
service opened for this call alone; nothing else ever sees it.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Mapping, Sequence
from typing import Final

import httpx

from intentguard.scoring.llm.exchange import (
    AUTH,
    CONNECT_TIMEOUT,
    ERROR,
    INVALID_OUTPUT,
    MAX_RESPONSE_BYTES,
    MAX_TOKENS,
    OK,
    OUTCOMES,
    RATE_LIMITED,
    READ_TIMEOUT,
    REFUSED,
    RETRY_AFTER_MAX,
    TIMEOUT,
    TOTAL_TIMEOUT,
    Exchange,
    run_exchange,
    status_failure,
    token_count,
)
from intentguard.scoring.llm.schema import RESPONSE_FORMAT, parse_answer

PROVIDER: Final = "openai_compatible"
CHAT_PATH: Final = "/chat/completions"
SEED: Final = 42
_SECONDS = re.compile(r"[0-9]{1,9}", re.ASCII)

# What the call path and the tests read from here: the outcomes and bounds every adapter
# shares live in `exchange`.
__all__ = [
    "AUTH",
    "CONNECT_TIMEOUT",
    "ERROR",
    "INVALID_OUTPUT",
    "MAX_RESPONSE_BYTES",
    "MAX_TOKENS",
    "OK",
    "OUTCOMES",
    "RATE_LIMITED",
    "READ_TIMEOUT",
    "REFUSED",
    "RETRY_AFTER_MAX",
    "SEED",
    "TIMEOUT",
    "TOTAL_TIMEOUT",
    "Exchange",
    "egress_client",
    "request_body",
    "send",
]


class _TooLargeError(Exception):
    pass


def egress_client(*, transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """The only client an LLM call uses: no redirects, nothing from the environment."""
    return httpx.AsyncClient(
        transport=transport,
        follow_redirects=False,
        trust_env=False,
        timeout=httpx.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT),
    )


def request_body(
    model: str, messages: Sequence[Mapping[str, str]], *, max_tokens: int = MAX_TOKENS
) -> dict[str, object]:
    return {
        "model": model,
        "messages": [dict(message) for message in messages],
        "response_format": RESPONSE_FORMAT,
        "temperature": 0,
        "seed": SEED,
        "max_tokens": max_tokens,
    }


def send(
    *,
    base_url: str,
    secret: str,
    model: str,
    messages: Sequence[Mapping[str, str]],
    transport: httpx.AsyncBaseTransport | None = None,
    budget: float = TOTAL_TIMEOUT,
) -> Exchange:
    """One request under the wall-clock `budget`; its outcome, never an exception."""
    return run_exchange(
        _exchange(
            base_url=base_url,
            secret=secret,
            model=model,
            messages=messages,
            transport=transport,
            budget=budget,
        )
    )


async def _exchange(
    *,
    base_url: str,
    secret: str,
    model: str,
    messages: Sequence[Mapping[str, str]],
    transport: httpx.AsyncBaseTransport | None,
    budget: float,
) -> Exchange:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Accept-Encoding": "identity",
    }
    if secret:
        headers["Authorization"] = f"Bearer {secret}"
    body = json.dumps(request_body(model, messages)).encode("utf-8")
    try:
        async with (
            asyncio.timeout(budget),
            egress_client(transport=transport) as client,
            client.stream(
                "POST", f"{base_url}{CHAT_PATH}", content=body, headers=headers
            ) as response,
        ):
            return await _read(response)
    except TimeoutError, httpx.TimeoutException:
        return Exchange(outcome=TIMEOUT)
    except httpx.HTTPError:
        # Connection refused, a protocol error: its message may name the URL, so only
        # the outcome is kept. Worth another run.
        return Exchange(outcome=ERROR)


def _failed(response: httpx.Response) -> Exchange | None:
    """The outcome of a response that is not a success, its body never read; None for a
    2xx (`exchange.status_failure`)."""
    return status_failure(response.status_code, response.headers.get("retry-after", ""))


async def _read(response: httpx.Response) -> Exchange:
    failed = _failed(response)
    if failed is not None:
        return failed
    status = response.status_code
    encoding = response.headers.get("content-encoding", "identity").strip().lower()
    if encoding not in ("", "identity"):
        return Exchange(outcome=INVALID_OUTPUT, status_code=status)
    try:
        raw = await _capped(response)
    except _TooLargeError:
        return Exchange(outcome=INVALID_OUTPUT, status_code=status)
    return _parsed(raw, status)


async def _capped(response: httpx.Response) -> bytes:
    declared = response.headers.get("content-length", "").strip()
    if _SECONDS.fullmatch(declared) and int(declared) > MAX_RESPONSE_BYTES:
        raise _TooLargeError
    if response.is_stream_consumed:  # a transport that read the body already
        if len(response.content) > MAX_RESPONSE_BYTES:
            raise _TooLargeError
        return response.content
    received = bytearray()
    async for chunk in response.aiter_raw():
        received.extend(chunk)
        if len(received) > MAX_RESPONSE_BYTES:
            raise _TooLargeError
    return bytes(received)


def _parsed(raw: bytes, status: int) -> Exchange:
    try:
        envelope = json.loads(raw)
        message = envelope["choices"][0]["message"]
    except ValueError, KeyError, IndexError, TypeError, RecursionError:
        return Exchange(outcome=INVALID_OUTPUT, status_code=status)
    usage = envelope.get("usage") if isinstance(envelope, dict) else None
    tokens_in, tokens_out = _tokens(usage)
    if not isinstance(message, dict):
        return Exchange(INVALID_OUTPUT, status, tokens_in, tokens_out)
    refusal = message.get("refusal")
    if isinstance(refusal, str) and refusal.strip():
        return Exchange(REFUSED, status, tokens_in, tokens_out, retryable=False)
    content = message.get("content")
    if not isinstance(content, str):
        return Exchange(INVALID_OUTPUT, status, tokens_in, tokens_out)
    try:
        answer = parse_answer(content)
    except ValueError:  # pydantic's ValidationError among them
        return Exchange(INVALID_OUTPUT, status, tokens_in, tokens_out)
    return Exchange(OK, status, tokens_in, tokens_out, answer=answer)


def _tokens(usage: object) -> tuple[int | None, int | None]:
    if not isinstance(usage, dict):
        return None, None
    return token_count(usage.get("prompt_tokens")), token_count(usage.get("completion_tokens"))

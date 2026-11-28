"""The Google adapter (ADR-0036, slice 4.11): the official `google-genai` SDK, imported inside
the call, for one `generateContent` request and for the Gemini API's batch interface.

**The request** (`generation_config`): the system prompt as `system_instruction`, one user
message, `response_mime_type` `application/json` with `response_json_schema` (the answer's
schema), `temperature` 0 and `max_output_tokens`. The client is the Gemini Developer API's
(`vertexai=False`, so `GOOGLE_GENAI_USE_VERTEXAI`, `GOOGLE_CLOUD_PROJECT` and
`GOOGLE_CLOUD_LOCATION` change nothing, and no application default credential is looked for),
and its base URL and API version are pinned explicitly (`API_VERSION`): `GOOGLE_GENAI_API_VERSION`
changes nothing either.

**What it is given** (`sdk`): the key explicitly (`GOOGLE_API_KEY` and `GEMINI_API_KEY` are not
read), retries off (`HttpRetryOptions(attempts=1)`; ours are the job's), and an HTTP client of
ours (no redirect, nothing from the environment) over a transport that holds each request to the
credential's host and a fixed set of headers, sets the key last in `x-goog-api-key` (never in
the URL or its query string, ADR-0015) and cuts a response at 64 KiB as it is read.
`GOOGLE_GENAI_HTTP_CLIENT` may name either HTTP library for the SDK's own, unused, synchronous
client; the one that makes requests is ours.

**Outcomes** (`Exchange`, as every adapter's): a `prompt_feedback.block_reason`, or a
candidate's `finish_reason` in the blocked set (`REFUSAL_FINISHES`: safety, a blocklist,
prohibited content, sensitive personal information, recitation, language, image safety, model
armor), is `refused` (never retried, no other model tried); `MAX_TOKENS`, any other finish and
no candidate at all is `invalid_output`; otherwise the candidate's text is parsed and
validated. Errors are made from the status the transport saw, never from the SDK's exception
(whose message holds the provider's error body, which is never read here).

**Batches** (`GoogleBatches`): `batches.create` with `inlined_requests`, each carrying our key
in its `metadata` (`KEY_METADATA`); the results come back in `dest.inlined_responses`, each
with the `metadata` it was submitted with, and are keyed by it, never by position: a result
without our key is dropped, and the request it would have answered settles as missing. The API
reference documents that a response echoes its request's metadata; this build was not run
against the live service (no real call is made in a test), so the keying fails safe: if the
echo ever stopped, every request would settle failed, never against another's answer.
"""

from __future__ import annotations

import asyncio
import ssl
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, Final

import httpx2

from intentguard.scoring.llm import batch as batches
from intentguard.scoring.llm import errors
from intentguard.scoring.llm.exchange import (
    INVALID_OUTPUT,
    OK,
    READ_TIMEOUT,
    REFUSED,
    TOTAL_TIMEOUT,
    Exchange,
    run_exchange,
    token_count,
)
from intentguard.scoring.llm.prompt import split_system
from intentguard.scoring.llm.schema import JSON_SCHEMA, parse_answer
from intentguard.scoring.llm.sdk import (
    Bounds,
    Pin,
    SealedError,
    Seen,
    failed_exchange,
    quiet_sdk_loggers,
    run_sdk_call,
    sealed_client,
)

if TYPE_CHECKING:
    from google.genai import Client

PROVIDER: Final = "google"
API_VERSION: Final = "v1beta"
KEY_HEADER: Final = "x-goog-api-key"
KEY_METADATA: Final = "key"
BATCH_TIMEOUT: Final = 600.0  # a submission or a results read moves megabytes: ten minutes
# A thinking model's thoughts count against the output budget, so it is wide: the answer
# itself is a few hundred tokens, and a larger budget costs only what is used.
MAX_OUTPUT_TOKENS: Final = 8192
# A candidate that ended for one of these declined to answer (the SDK's `FinishReason` names).
REFUSAL_FINISHES: Final = frozenset(
    {
        "SAFETY",
        "RECITATION",
        "LANGUAGE",
        "BLOCKLIST",
        "PROHIBITED_CONTENT",
        "SPII",
        "IMAGE_SAFETY",
        "IMAGE_PROHIBITED_CONTENT",
        "IMAGE_RECITATION",
        "MODEL_ARMOR",
    }
)
UNBLOCKED: Final = "BLOCKED_REASON_UNSPECIFIED"
# The SDK's `JobState` names: a batch that is over, and what it ended as.
_ENDED_STATES: Final = frozenset({"JOB_STATE_SUCCEEDED", "JOB_STATE_PARTIALLY_SUCCEEDED"})


def generation_config(system: str, *, max_output_tokens: int = MAX_OUTPUT_TOKENS) -> dict[str, Any]:
    """The `GenerateContentConfig` of one request (and of each batch request)."""
    return {
        "system_instruction": system,
        "response_mime_type": "application/json",
        "response_json_schema": JSON_SCHEMA,
        "temperature": 0,
        "max_output_tokens": max_output_tokens,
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
    """One `generateContent` request under the wall-clock `budget`; its outcome, never an
    exception."""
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


def _client(base_url: str, secret: str, http: httpx2.AsyncClient) -> Client:
    """The SDK's client, given everything explicitly (see the module docstring)."""
    from google import genai
    from google.genai import client as genai_client
    from google.genai import types

    quiet_sdk_loggers()
    return genai.Client(
        api_key=secret,
        vertexai=False,
        # The SDK's own test mode (`GOOGLE_GENAI_CLIENT_MODE` with a replays directory and an
        # id) records each request and response to disk, or answers from a file and sends
        # nothing: its three settings default to the environment, so each is given as `None`.
        debug_config=genai_client.DebugConfig(
            client_mode=None, replays_directory=None, replay_id=None
        ),
        http_options=types.HttpOptions(
            base_url=base_url,
            api_version=API_VERSION,
            # Both clients are ours: given only the async one, the SDK builds a synchronous
            # client of its own and reads `SSL_CERT_FILE` to do it (a bad path would stop it).
            # No synchronous request is made here, and none can be.
            httpx_client=httpx2.Client(
                transport=httpx2.MockTransport(_no_synchronous_request),
                trust_env=False,
                follow_redirects=False,
            ),
            httpx_async_client=http,
            # The SDK builds a TLS context for its websocket (Live API) and its optional
            # aiohttp transport from `SSL_CERT_FILE` and `SSL_CERT_DIR` unless it is handed
            # one: neither is ever used here, and a bad path in the environment would stop
            # the client from being built at all.
            async_client_args={"ssl": ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)},
            retry_options=types.HttpRetryOptions(attempts=1),
            timeout=int(READ_TIMEOUT * 1000),
        ),
    )


def _no_synchronous_request(request: httpx2.Request) -> httpx2.Response:
    raise SealedError("a synchronous request")


async def _close(client: Client) -> None:
    await client.aio.aclose()
    client.close()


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
    from google.genai import types

    seen = Seen()
    http = sealed_client(
        transport=transport,
        pin=Pin.of(base_url, host_port, f"/{API_VERSION}/"),
        forced={KEY_HEADER: secret},
        seen=seen,
    )
    system, user = split_system(messages)
    deadline = asyncio.timeout(budget)
    try:
        async with deadline, http:
            client = _client(base_url, secret, http)
            try:
                response = await client.aio.models.generate_content(
                    model=model,
                    contents=user,
                    config=types.GenerateContentConfig(**generation_config(system)),
                )
            finally:
                await _close(client)
            return parsed_response(response, seen.status_code)
    except Exception as exc:  # an SDK's own error classes, wrapped or not: only what was seen
        return failed_exchange(exc, seen, expired=deadline.expired())


def _name(value: object) -> str:
    """An enum's name, or the text a value is."""
    return str(getattr(value, "name", value))


def _ended_badly(response: object) -> tuple[str | None, object]:
    """How the answer ended when it gave no text to read, and the candidate it would come
    from: `refused` for a block or a blocked finish, `invalid_output` for no candidate or an
    unfinished one; (None, candidate) when the candidate finished with `STOP`."""
    block = getattr(getattr(response, "prompt_feedback", None), "block_reason", None)
    if block is not None and _name(block) != UNBLOCKED:
        return REFUSED, None
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        return INVALID_OUTPUT, None
    candidate = candidates[0]
    finish = _name(getattr(candidate, "finish_reason", None))
    if finish in REFUSAL_FINISHES:
        return REFUSED, candidate
    # `MAX_TOKENS`, `OTHER`, and a finish this build does not know are not an answer.
    return (None if finish == "STOP" else INVALID_OUTPUT), candidate


def parsed_response(response: object, status: int | None) -> Exchange:
    """The outcome of a `generateContent` answer, or of a batch request's response: a block
    first, then the candidate's finish, then its text."""
    usage = getattr(response, "usage_metadata", None)
    tokens_in = token_count(getattr(usage, "prompt_token_count", None))
    tokens_out = token_count(getattr(usage, "candidates_token_count", None))
    declined, candidate = _ended_badly(response)
    if declined == REFUSED:
        return Exchange(REFUSED, status, tokens_in, tokens_out, retryable=False)
    parts = getattr(getattr(candidate, "content", None), "parts", None) or []
    texts = [
        part.text
        for part in parts
        if isinstance(getattr(part, "text", None), str) and not getattr(part, "thought", None)
    ]
    if declined is not None or not texts:
        return Exchange(INVALID_OUTPUT, status, tokens_in, tokens_out)
    try:
        answer = parse_answer("".join(texts))
    except ValueError:  # pydantic's ValidationError among them
        return Exchange(INVALID_OUTPUT, status, tokens_in, tokens_out)
    return Exchange(OK, status, tokens_in, tokens_out, answer=answer)


# ---- batches -------------------------------------------------------------------------------


def batch_state(state: object) -> str:
    """A batch's state as `scoring.llm.batch` names it, from the SDK's `JobState`."""
    name = _name(state)
    if name in _ENDED_STATES:
        return batches.ENDED
    if name == "JOB_STATE_FAILED":
        return batches.FAILED
    if name == "JOB_STATE_EXPIRED":
        return batches.EXPIRED
    if name == "JOB_STATE_CANCELLED":
        return batches.CANCELLED
    return batches.IN_PROGRESS  # queued, pending, running, cancelling, paused, unknown


class GoogleBatches:
    """`BatchClient` over the Gemini API's batches: `create` with inlined requests, `get`,
    `cancel`. Each call runs under its own wall-clock budget and its own client; a failure
    raises the `LlmCallError` of its outcome (`errors.error_for`), a fixed code with no SDK
    exception behind it. A job's GET carries every inlined response once it is done: it is
    read under the batch's own bound (`batch.results_cap`, from `expected`), which the SDK
    parses whole, so only what the caller needs is kept of it (the state; the items)."""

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
        async def call(client: Client) -> str:
            from google.genai import types

            inlined = []
            for request in requests:
                system, user = split_system(request.messages)
                inlined.append(
                    types.InlinedRequest(
                        contents=user,
                        metadata={KEY_METADATA: request.key},
                        config=types.GenerateContentConfig(**generation_config(system)),
                    )
                )
            job = await client.aio.batches.create(
                model=self._model, src=types.BatchJobSource(inlined_requests=inlined)
            )
            if not job.name:
                raise batches_error()
            return str(job.name)

        return self._run(call, budget=BATCH_TIMEOUT)

    def status(self, batch_id: str, *, expected: int | None = None) -> batches.BatchStatus:
        async def call(client: Client) -> batches.BatchStatus:
            job = await client.aio.batches.get(name=batch_id)
            return batches.BatchStatus(batch_state(job.state))

        return self._run(call, bounds=_read_bounds(expected))

    def cancel(self, batch_id: str) -> None:
        async def call(client: Client) -> None:
            await client.aio.batches.cancel(name=batch_id)

        self._run(call)

    def results(self, batch_id: str, *, expected: int | None = None) -> list[batches.BatchItem]:
        async def call(client: Client) -> list[batches.BatchItem]:
            job = await client.aio.batches.get(name=batch_id)
            responses = getattr(getattr(job, "dest", None), "inlined_responses", None) or []
            items = [item for item in (_item(entry) for entry in responses) if item is not None]
            del job, responses  # the parsed job goes before the items are returned
            return items

        return self._run(call, budget=BATCH_TIMEOUT, bounds=_read_bounds(expected))

    def _run[T](
        self,
        call: Callable[[Client], Awaitable[T]],
        *,
        budget: float = TOTAL_TIMEOUT,
        bounds: Bounds | None = None,
    ) -> T:
        async def operate(http: httpx2.AsyncClient) -> T:
            client = _client(self._base_url, self._secret, http)
            try:
                return await call(client)
            finally:
                await _close(client)

        return run_sdk_call(
            operate,
            transport=self._transport,
            pin=Pin.of(self._base_url, self._host_port, f"/{API_VERSION}/"),
            forced={KEY_HEADER: self._secret},
            bounds=bounds or Bounds(),
            budget=budget,
            timeouts=lambda: (),
        )


def _read_bounds(expected: int | None) -> Bounds:
    """What a read of a batch job may weigh: its results come with it once it is done."""
    return Bounds(batches.results_cap(PROVIDER, expected))


def batches_error() -> errors.LlmCallError:
    """A batch the provider accepted without naming it: an invalid answer."""
    return errors.error_for(INVALID_OUTPUT)


def _item(entry: object) -> batches.BatchItem | None:
    """One inlined response: the key it was submitted under, read from its metadata and
    nowhere else (a response without our key is dropped), and how its request ended."""
    metadata = getattr(entry, "metadata", None)
    key = metadata.get(KEY_METADATA) if isinstance(metadata, dict) else None
    if not isinstance(key, str) or not key:
        return None
    response = getattr(entry, "response", None)
    if response is not None:
        return batches.BatchItem(key, batches.SUCCEEDED, parsed_response(response, 200))
    return batches.BatchItem(key, batches.ERRORED)

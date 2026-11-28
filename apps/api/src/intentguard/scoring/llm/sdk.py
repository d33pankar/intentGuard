"""What an official provider SDK is held to (ADR-0036, slice 4.11).

The Anthropic and Google adapters call their vendor's SDK instead of writing the protocol
by hand, and an SDK is code this repository does not own: it reads environment variables
for credentials, base URLs and headers, follows redirects by default, retries, logs, traces,
and reads a response whole. Every property 4.10 holds for the OpenAI-compatible adapter is
held here by what the SDK is *given*, not by what it is trusted to do:

- **The client is ours.** An `httpx2.AsyncClient` that follows no redirect and reads nothing
  from the environment (`trust_env=False`: no proxy variable, no certificate variable), with
  5 s to connect and 60 s per read, handed to the SDK as its HTTP client. The SDK is given the
  key, the base URL and `max_retries=0` explicitly, so nothing is looked up in the environment
  or on disk and no retry is made but the job's own (`CallAwareRetry`).
- **The transport is sealed** (`SealedTransport`), wrapped round the real one (or a test's):
  every request that goes out is checked to be for the credential's own scheme, `host:port`
  and the vendor's API path (a provider-supplied URL, such as a batch's `results_url`, can name
  no other host, no cleartext scheme and no other path); its headers are **built here, from
  nothing**: `Host`, `Content-Length` and `Content-Type` from the request itself, `Accept` from
  a short list, a fixed `User-Agent` and `Connection`, `Accept-Encoding: identity`, and the
  credential's key and the API version the adapter pins (so an `ANTHROPIC_CUSTOM_HEADERS` in the
  environment, which the SDK would add and let replace any header, reaches nothing, and the
  SDK's own telemetry headers never leave); and every response is refused when
  it is encoded, and is cut at `MAX_RESPONSE_BYTES` (or, for a batch's results, at a line and
  a total bound) as it is read, so a body the SDK would read whole never grows past it.
- **What the transport saw** (`Seen`: the status code, `Retry-After`, a refused response) is
  what an outcome is made from, whatever exception the SDK wraps a failure in; a provider's
  error body is never read by this code and never kept.
- **The SDK is quiet** (`quiet_sdk_loggers`): the loggers an SDK writes to (`anthropic`,
  `google_genai`, `httpx2`, `httpcore2`) are held at WARNING after each import, since an SDK
  may switch itself to DEBUG from its own environment variable (`ANTHROPIC_LOG`), at which it
  logs request options (the transcript) and headers (the key). `config.logging` keeps them at
  WARNING too (`QUIET_LOGGERS`).
- **The deadline is 4.10's**: the SDK's async client runs under `exchange.run_exchange`, one
  event loop of the caller's thread, 90 s from the connection to the last byte.

Framework-free: the SDKs are imported inside the calls, never at import time.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Final
from urllib.parse import unquote

import httpx2

from intentguard.domain.egress import DEFAULT_PORTS, host_port
from intentguard.scoring.llm import errors
from intentguard.scoring.llm.exchange import (
    CONNECT_TIMEOUT,
    ERROR,
    INVALID_OUTPUT,
    MAX_RESPONSE_BYTES,
    READ_TIMEOUT,
    TIMEOUT,
    Exchange,
    run,
    status_failure,
)

# The loggers an SDK or its HTTP library writes to. `google_genai` is Google's own;
# `httpx2` and `httpcore2` are what both SDKs run on.
SDK_LOGGERS: Final = ("anthropic", "google_genai", "google.genai", "httpx2", "httpcore2")
# A batch's results are read as a stream of lines, each at most one response's size; the whole
# is bounded by the batch (`batch.results_cap`), not by a constant here.
MAX_LINE_BYTES: Final = MAX_RESPONSE_BYTES

# What a request may carry when it leaves, whatever the SDK or the environment added.
USER_AGENT: Final = "intentguard-llm"
# The `Accept` values an SDK may ask for (a batch's results are a JSON-lines file): any other
# value, an environment's among them, is replaced.
_ACCEPTED: Final = frozenset({"application/json", "application/binary", "*/*"})
IDENTITY: Final = "identity"


class SealedError(httpx2.TransportError):
    """The sealed transport refused a request or a response; the reason is in `Seen`, never
    in the message."""


@dataclass(slots=True)
class Seen:
    """What the transport saw of one exchange, for the adapter to make an outcome from."""

    status_code: int | None = None
    retry_after: str = ""
    too_large: bool = False  # a body over its bound, or a declared length over it
    encoded: bool = False  # a `Content-Encoding` other than identity
    wrong_host: bool = False  # a request for a scheme, host, port or path the credential's is not
    bytes_read: int = 0

    @property
    def refused(self) -> bool:
        return self.too_large or self.encoded or self.wrong_host


def failed_exchange(
    exc: BaseException,
    seen: Seen,
    *,
    timeouts: tuple[type[BaseException], ...] = (),
    expired: bool = False,
) -> Exchange:
    """The outcome of an exchange that raised, made from what the transport saw and not from
    the SDK's exception, whatever that wrapped (the SDKs' own error classes differ, and
    their messages may quote the provider's body, which is never read here): a deadline that
    fired (`expired`: the SDK may turn the cancellation into an error of its own) is a
    `timeout`; a status that
    is not a success is its status's outcome; a refused response (encoded, too large) is an
    invalid output; a timeout (`timeouts`: the SDK's own timeout class among them) is a
    `timeout`; a 2xx the SDK could not read is an invalid output; anything else, a
    transport that never answered, is an `error` named by its exception's type."""
    if expired:  # the deadline fired: whatever the SDK made of the cancellation, it is this
        return Exchange(outcome=TIMEOUT)
    answered = _answered(exc, seen)
    if answered is not None:
        return answered
    if isinstance(exc, (TimeoutError, httpx2.TimeoutException, *timeouts)):
        return Exchange(outcome=TIMEOUT)
    if seen.status_code is not None:  # a 2xx the SDK could not read
        return Exchange(outcome=INVALID_OUTPUT, status_code=seen.status_code)
    return Exchange(outcome=ERROR, failure=type(exc).__name__)


def _answered(exc: BaseException, seen: Seen) -> Exchange | None:
    """The outcome when the transport saw enough to say: a request for another host, a status
    that is not a success, or a response it refused; None when it did not."""
    status = seen.status_code
    if seen.wrong_host:
        return Exchange(outcome=ERROR, retryable=False, failure=type(exc).__name__)
    if status is not None and not 200 <= status < 300:
        return status_failure(status, seen.retry_after) or Exchange(
            outcome=ERROR, status_code=status
        )
    if seen.refused:
        return Exchange(outcome=INVALID_OUTPUT, status_code=status)
    return None


def quiet_sdk_loggers() -> None:
    """Hold the SDKs' loggers at WARNING. Called after each SDK import: an SDK may have just
    raised its own logger to DEBUG or INFO from an environment variable."""
    for name in SDK_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


class _Capped(httpx2.AsyncByteStream):
    """The response's bytes as they are read, refused past the bound (`Seen.too_large`):
    in total, and with `max_line` also on any one line without a newline."""

    def __init__(
        self,
        inner: httpx2.AsyncByteStream,
        seen: Seen,
        *,
        max_body: int,
        max_line: int | None,
    ) -> None:
        self._inner = inner
        self._seen = seen
        self._max_body = max_body
        self._max_line = max_line

    async def __aiter__(self) -> AsyncIterator[bytes]:
        line = 0
        async for chunk in self._inner:
            self._seen.bytes_read += len(chunk)
            if self._seen.bytes_read > self._max_body:
                self._seen.too_large = True
                raise SealedError("response too large")
            if self._max_line is not None:
                pieces = chunk.split(b"\n")
                line += len(pieces[0])
                longest = max([line, *(len(piece) for piece in pieces[1:])])
                if longest > self._max_line:
                    self._seen.too_large = True
                    raise SealedError("response line too large")
                if len(pieces) > 1:
                    line = len(pieces[-1])  # the start of the next line
            yield chunk

    async def aclose(self) -> None:
        await self._inner.aclose()


@dataclass(frozen=True, slots=True)
class Pin:
    """Where an SDK may send: the credential's scheme, `host:port` and the vendor's API path
    (`path_prefix`, the credential's own base path then the vendor's `/v1/` or `/v1beta/`)."""

    scheme: str
    host_port: str
    path_prefix: str

    @classmethod
    def of(cls, base_url: str, host_port_allowed: str, api_path: str) -> Pin:
        url = httpx2.URL(base_url)
        return cls(url.scheme, host_port_allowed, f"{url.path.rstrip('/')}{api_path}")

    def allows(self, url: httpx2.URL) -> bool:
        port = url.port or DEFAULT_PORTS.get(url.scheme, 0)
        if url.scheme != self.scheme or host_port(url.host, port) != self.host_port:
            return False
        raw = unquote(url.raw_path.split(b"?", 1)[0].decode("ascii", "replace"))
        base = self.path_prefix.rstrip("/")
        inside = raw == base or raw.startswith(f"{base}/")  # whole path segments, not a prefix
        return inside and not {".", ".."} & set(raw.split("/"))


@dataclass(frozen=True, slots=True)
class Bounds:
    """How much one response may hold: in all, and, for a JSON-lines stream, per line."""

    max_body: int = MAX_RESPONSE_BYTES
    max_line: int | None = None


class SealedTransport(httpx2.AsyncBaseTransport):
    """`inner` (the network, or a test's transport) with every request held to the credential's
    scheme, host, port and the vendor's path, its headers built here from nothing and the key
    set last, and every response refused when encoded and cut at its bound as it is read (see
    the module docstring)."""

    def __init__(
        self,
        inner: httpx2.AsyncBaseTransport,
        *,
        pin: Pin,
        forced: Mapping[str, str],
        seen: Seen,
        bounds: Bounds | None = None,
    ) -> None:
        self._inner = inner
        self._pin = pin
        self._forced = dict(forced)
        self._seen = seen
        self._bounds = bounds or Bounds()

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if not self._pin.allows(request.url):
            self._seen.wrong_host = True
            raise SealedError("request for another place")
        request.headers = await self._headers(request)
        response = await self._inner.handle_async_request(request)
        self._seen.status_code = response.status_code
        self._seen.retry_after = response.headers.get("retry-after", "")
        encoding = response.headers.get("content-encoding", IDENTITY).strip().lower()
        if encoding not in ("", IDENTITY):
            self._seen.encoded = True
            await response.aclose()
            raise SealedError("encoded response")
        declared = response.headers.get("content-length", "").strip()
        if declared.isascii() and declared.isdigit() and int(declared) > self._bounds.max_body:
            self._seen.too_large = True
            await response.aclose()
            raise SealedError("response too large")
        if not isinstance(response.stream, httpx2.AsyncByteStream):
            return response
        return httpx2.Response(
            response.status_code,
            headers=response.headers,
            stream=_Capped(
                response.stream,
                self._seen,
                max_body=self._bounds.max_body,
                max_line=self._bounds.max_line,
            ),
            extensions=response.extensions,
        )

    async def _headers(self, request: httpx2.Request) -> httpx2.Headers:
        """The request's headers as this layer makes them: nothing an SDK or the environment
        added survives but what is derived from the request itself (its host, its body's
        length) or taken from a short list (`Accept`)."""
        body = await request.aread()
        accept = request.headers.get("accept", "").strip().lower()
        headers = {
            "host": request.url.netloc.decode("ascii"),
            "user-agent": USER_AGENT,
            "accept": accept if accept in _ACCEPTED else "application/json",
            "accept-encoding": IDENTITY,
            "connection": "keep-alive",
        }
        if body:
            headers["content-type"] = "application/json"
            headers["content-length"] = str(len(body))
        headers.update(self._forced)
        return httpx2.Headers(headers)

    async def aclose(self) -> None:
        await self._inner.aclose()


def sealed_client(
    *,
    transport: httpx2.AsyncBaseTransport | None,
    pin: Pin,
    forced: Mapping[str, str],
    seen: Seen,
    bounds: Bounds | None = None,
) -> httpx2.AsyncClient:
    """The only HTTP client an SDK is given: ours, over a sealed transport. `transport` is
    a test's; None is the network, with no environment read."""
    inner = transport if transport is not None else httpx2.AsyncHTTPTransport(trust_env=False)
    return httpx2.AsyncClient(
        transport=SealedTransport(inner, pin=pin, forced=forced, seen=seen, bounds=bounds),
        follow_redirects=False,
        trust_env=False,
        timeout=httpx2.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT),
    )


def run_sdk_call[T](
    operate: Callable[[httpx2.AsyncClient], Awaitable[T]],
    *,
    transport: httpx2.AsyncBaseTransport | None,
    pin: Pin,
    forced: Mapping[str, str],
    bounds: Bounds,
    budget: float,
    timeouts: Callable[[], tuple[type[BaseException], ...]],
) -> T:
    """One SDK operation under the wall-clock `budget` on a loop of its own, over a sealed
    client: its result, or the fixed `LlmCallError` of the outcome the transport's view of it
    makes (`failed_exchange`). The error is raised **outside** the handler that caught the SDK's
    exception, so it carries neither `__cause__` nor `__context__`: an SDK's message (the
    provider's body, a key it echoed) is gone with the exception."""
    seen = Seen()
    deadlines: list[asyncio.Timeout] = []  # made on the loop, read after it

    async def exchange() -> T:
        http = sealed_client(transport=transport, pin=pin, forced=forced, seen=seen, bounds=bounds)
        deadlines.append(asyncio.timeout(budget))
        async with deadlines[0], http:
            return await operate(http)

    try:
        return run(exchange())
    except Exception as exc:
        failed = failed_exchange(
            exc,
            seen,
            timeouts=timeouts(),
            expired=bool(deadlines) and deadlines[0].expired(),
        )
    raise errors.error_for(failed.outcome, failed.retry_after, retryable=failed.retryable)

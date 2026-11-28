"""What every provider adapter shares (ADR-0036): the `Exchange` a call ends as, the
vocabulary of its outcomes, the bounds on time and size, the reading of a failed status and
of `Retry-After`, and the way an exchange is run: on an event loop of its own in the caller's
thread, under a wall-clock deadline, never raising.

An `Exchange` is a fixed `outcome`, whether running again may help (`retryable`), the status
code, the token counts and the latency, and the validated answer when there is one. It never
holds a provider's words: whatever the provider sends, a hostile header or a broken protocol
included, ends as an outcome (`error` at worst), so the call path writes exactly one call row
per attempt and nothing provider-controlled reaches an error field.

`run_exchange` is where the 90 second budget lives. It runs the coroutine on a selector loop
built directly (`asyncio.SelectorEventLoop`, not `new_event_loop()`, so no event loop policy,
a uvloop one included, can lengthen it) and closes that loop without waiting for its default
executor, whose threads a stalled DNS lookup would hold for minutes (see
`_on_new_loop`). The adapters of `openai_compatible`, `anthropic` and `google` all run
through it, so one deadline holds for all three.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from collections.abc import Coroutine
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Final

from intentguard.scoring.llm.schema import LlmAnswer

MAX_RESPONSE_BYTES: Final = 64 * 1024
CONNECT_TIMEOUT: Final = 5.0
READ_TIMEOUT: Final = 60.0
# The whole exchange's wall-clock budget, headers and interim responses included.
TOTAL_TIMEOUT: Final = 90.0
CLEANUP_TIMEOUT: Final = 2.0  # seconds, for closing what the exchange left open
MAX_TOKENS: Final = 1024
RETRY_AFTER_MAX: Final = 600.0  # seconds: a provider's Retry-After is honoured up to 10 min
# A status worth trying again: a timeout, too early, rate limited, or the server's fault.
RETRYABLE_STATUSES: Final = frozenset({408, 425, 429})
_SECONDS = re.compile(r"[0-9]{1,9}", re.ASCII)

OK: Final = "ok"
INVALID_OUTPUT: Final = "invalid_output"
REFUSED: Final = "refused"
RATE_LIMITED: Final = "rate_limited"
AUTH: Final = "auth"
TIMEOUT: Final = "timeout"
ERROR: Final = "error"
OUTCOMES: Final = (OK, INVALID_OUTPUT, REFUSED, RATE_LIMITED, AUTH, TIMEOUT, ERROR)


@dataclass(frozen=True, slots=True)
class Exchange:
    outcome: str
    status_code: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int = 0
    answer: LlmAnswer | None = None
    retry_after: float | None = None
    retryable: bool = True  # an `error` that running again may fix (a 5xx, a transport)
    failure: str = ""  # an unexpected exception's type, for the operator's log line


def status_failure(status: int, retry_after: str = "") -> Exchange | None:
    """The outcome of a response that is not a success, its body never read; None for a
    2xx. Only a timeout, too early, rate limited or a server error is retryable: any other
    status (a 3xx, never followed; a 400, 404, 413, 415, 422) fails at once."""
    if status in (401, 403):
        return Exchange(outcome=AUTH, status_code=status, retryable=False)
    if status == 429:
        return Exchange(
            outcome=RATE_LIMITED, status_code=status, retry_after=parse_retry_after(retry_after)
        )
    if status in RETRYABLE_STATUSES or 500 <= status <= 599:
        return Exchange(
            outcome=ERROR, status_code=status, retry_after=parse_retry_after(retry_after)
        )
    if not 200 <= status < 300:
        return Exchange(outcome=ERROR, status_code=status, retryable=False)
    return None


def parse_retry_after(value: str) -> float | None:
    """`Retry-After` in seconds, capped at 10 minutes: ASCII digits, or an HTTP date that
    parses cleanly; anything else (a Unicode digit, an absurd zone, garbage) is ignored."""
    try:
        text = value.strip()
        if not text:
            return None
        if _SECONDS.fullmatch(text):
            return min(float(text), RETRY_AFTER_MAX)
        moment = parsedate_to_datetime(text)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        seconds = (moment - datetime.now(UTC)).total_seconds()
    except Exception:  # a hostile header is ignored, never raised
        return None
    return min(max(seconds, 0.0), RETRY_AFTER_MAX)


def token_count(value: object) -> int | None:
    """A usage figure a provider reported, when it is a plausible count."""
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 2**31:
        return value
    return None


def timed(started: float, exchange: Exchange) -> Exchange:
    """`exchange` with its latency, measured from `started` (`time.perf_counter()`)."""
    return Exchange(
        outcome=exchange.outcome,
        status_code=exchange.status_code,
        input_tokens=exchange.input_tokens,
        output_tokens=exchange.output_tokens,
        latency_ms=int((time.perf_counter() - started) * 1000),
        answer=exchange.answer,
        retry_after=exchange.retry_after,
        retryable=exchange.retryable,
        failure=exchange.failure,
    )


def run_exchange(coroutine: Coroutine[object, object, Exchange]) -> Exchange:
    """The coroutine run to its `Exchange`, timed, and never raising: whatever escaped it
    is an `error` named by its exception's type alone."""
    started = time.perf_counter()
    try:
        exchange = run(coroutine)
    except Exception as exc:  # whatever escaped: never the provider's words, its type only
        exchange = Exchange(outcome=ERROR, failure=type(exc).__name__)
    return timed(started, exchange)


def run[T](coroutine: Coroutine[object, object, T]) -> T:
    """The coroutine on an event loop of its own: this thread's, or, when the caller's
    thread already runs one, a helper thread's."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return _on_new_loop(coroutine)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(_on_new_loop, coroutine).result()


def _on_new_loop[T](coroutine: Coroutine[object, object, T]) -> T:
    """`asyncio.run`, but never waiting for the loop's default executor. On exit
    `asyncio.run` joins the executor's threads (up to five minutes), and the resolver's
    is one of them: a DNS lookup that stalls would hold the caller long after the budget
    had cut the exchange. Here the loop is closed without that wait. A lookup still
    running keeps its own thread until the resolver returns, then the thread ends; it
    holds nothing the call needs.

    The loop is the standard library's selector loop, built directly: `new_event_loop()`
    asks the event loop policy, and a global uvloop policy would hand out a loop whose
    native resolver is waited for on close (a 1 s budget took 5 s under it, ADR-0036). The
    stack sets no such policy (uvicorn takes a loop factory, not a policy), so this is the
    same loop `new_event_loop()` returns here; it holds if one is ever set."""
    loop = asyncio.SelectorEventLoop()
    try:
        return loop.run_until_complete(coroutine)
    finally:
        try:
            _finish(loop)
        finally:
            loop.close()  # shuts the default executor down without waiting for its threads


def _finish(loop: asyncio.AbstractEventLoop) -> None:
    """What `asyncio.run` does before it closes the loop, bar the executor's join and each
    step bounded: tasks the exchange left are cancelled, and the async generators still
    open are closed. Nothing in the exchange awaits the network here, so the bound is for
    certainty, not for a case seen."""
    leftovers = asyncio.all_tasks(loop)
    for task in leftovers:
        task.cancel()
    if leftovers:
        loop.run_until_complete(asyncio.wait(leftovers, timeout=CLEANUP_TIMEOUT))
    with contextlib.suppress(TimeoutError):
        loop.run_until_complete(
            asyncio.wait_for(loop.shutdown_asyncgens(), timeout=CLEANUP_TIMEOUT)
        )

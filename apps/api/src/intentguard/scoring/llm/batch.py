"""A provider's batch interface (ADR-0036, slice 4.11): many requests submitted at once, a
batch id to poll, the results read when it ends, and a cancel.

The backfill service talks to a `BatchClient`, never to an SDK: the Anthropic and Google
adapters implement it (`anthropic.AnthropicBatches`, `google.GoogleBatches`), and the
tests play it with a fake. Every method is synchronous and bounded (each runs its SDK call
under `exchange.run` and a wall-clock budget), raises an `LlmCallError` from
`scoring.llm.errors` (a fixed code, never the provider's words) when the provider could not
be reached or refused, and holds no database state: the caller holds no lock while it waits.

What a batch holds. A request is keyed by `BatchRequest.key`, the communication's id (at
most 64 characters, Anthropic's `custom_id` limit); its text is the prompt `prompt.build`
makes of the masked, cut and escaped text, exactly as a live call sends it. Results come back
in any order, each keyed by what it was submitted under: a result with a key this caller did
not submit, or twice, is the caller's to ignore, and no result is ever matched by position.
A request the provider processed ends `succeeded` (with the `Exchange` its answer parses to,
which may itself be `refused` or `invalid_output`), `errored`, `canceled` or `expired`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Protocol

from intentguard.scoring.llm.exchange import Exchange

# The most requests and bytes one submission may hold, by the vendor's documentation.
ANTHROPIC_MAX_REQUESTS: Final = 100_000
ANTHROPIC_MAX_BYTES: Final = 256 * 1024 * 1024
GOOGLE_MAX_INLINE_BYTES: Final = 20 * 1024 * 1024  # a batch of inlined requests

# What a batch's results may weigh when they are read. A finished Gemini job's GET carries
# every inlined response in one body, and Anthropic's results are a stream of lines: both are
# bounded by the batch's own size, a floor and a fixed ceiling, never by the 64 KiB a single
# answer is held to. A response holds one answer (a few hundred characters of rationale and
# quotes, in an envelope with its usage): `RESULT_BYTES_PER_REQUEST` is generous for it.
RESULT_BYTES_PER_REQUEST: Final = 6 * 1024
RESULT_BYTES_FLOOR: Final = 64 * 1024
# Anthropic's results are read line by line, so the ceiling is a bound on what a hostile or
# broken endpoint may send. Google's are parsed whole by the SDK (a body, its JSON and its
# models are held at once), so its ceiling is lower, and with it the largest batch it takes.
ANTHROPIC_MAX_RESULT_BYTES: Final = 64 * 1024 * 1024
GOOGLE_MAX_RESULT_BYTES: Final = 48 * 1024 * 1024

# A batch as a whole.
IN_PROGRESS: Final = "in_progress"  # still processing (or being cancelled): look again later
ENDED: Final = "ended"  # processing is over; its results can be read
FAILED: Final = "failed"  # the provider's batch failed as a whole; no results
EXPIRED: Final = "expired"  # the provider let it lapse before processing it
CANCELLED: Final = "cancelled"  # cancelled; results of requests already processed may remain
BATCH_STATES: Final = (IN_PROGRESS, ENDED, FAILED, EXPIRED, CANCELLED)

# One request's result.
SUCCEEDED: Final = "succeeded"
ERRORED: Final = "errored"
CANCELED: Final = "canceled"
EXPIRED_ITEM: Final = "expired"
ITEM_RESULTS: Final = (SUCCEEDED, ERRORED, CANCELED, EXPIRED_ITEM)


@dataclass(frozen=True, slots=True)
class BatchRequest:
    key: str  # the communication's id: how the result comes back
    messages: tuple[Mapping[str, str], ...]  # `prompt.build(...).messages`


@dataclass(frozen=True, slots=True)
class BatchStatus:
    state: str  # one of `BATCH_STATES`


@dataclass(frozen=True, slots=True)
class BatchItem:
    key: str
    result: str  # one of `ITEM_RESULTS`
    # What a `succeeded` request's answer parsed to (the same outcomes a live call has:
    # `ok`, `refused`, `invalid_output`); None for any other result.
    exchange: Exchange | None = None


class BatchClient(Protocol):
    """The provider's batch interface for one credential."""

    def submit(self, requests: Sequence[BatchRequest]) -> str:
        """Submit the requests as one batch; the provider's batch id."""
        ...

    def status(self, batch_id: str, *, expected: int | None = None) -> BatchStatus:
        """Where the batch stands. `expected` is how many requests it holds: Gemini's answer
        carries every response once it is done, so it is read under that batch's own bound
        (`results_cap`)."""
        ...

    def results(self, batch_id: str, *, expected: int | None = None) -> list[BatchItem]:
        """The results of an ended batch, in the order the provider gave them (any)."""
        ...

    def cancel(self, batch_id: str) -> None:
        """Ask the provider to cancel the batch, best effort."""
        ...


def _result_ceiling(provider: str) -> int:
    return GOOGLE_MAX_RESULT_BYTES if provider == "google" else ANTHROPIC_MAX_RESULT_BYTES


def results_cap(provider: str, expected: int | None) -> int:
    """The bytes a read of a batch's results may weigh: the floor plus a share for each of the
    `expected` requests, never past the provider's ceiling (the ceiling when the number is not
    known). Larger and the read is refused as an invalid output."""
    ceiling = _result_ceiling(provider)
    if expected is None:
        return ceiling
    return min(ceiling, RESULT_BYTES_FLOOR + max(expected, 0) * RESULT_BYTES_PER_REQUEST)


def max_requests(provider: str) -> int:
    """The most requests one batch of the provider may hold: its documented limit, and what
    its results' ceiling can carry."""
    carried = (_result_ceiling(provider) - RESULT_BYTES_FLOOR) // RESULT_BYTES_PER_REQUEST
    return min(ANTHROPIC_MAX_REQUESTS if provider == "anthropic" else carried, carried)


def too_large_for_one_batch(provider: str, *, count: int, request_bytes: int) -> bool:
    """Whether `count` requests of `request_bytes` in all do not fit one batch of the
    provider's, by its documented limits and the bound on reading its results back (`google`:
    inlined requests only; a larger one would be a file upload, which this build does not
    make)."""
    if provider == "anthropic":
        return count > max_requests(provider) or request_bytes > ANTHROPIC_MAX_BYTES
    if provider == "google":
        return count > max_requests(provider) or request_bytes > GOOGLE_MAX_INLINE_BYTES
    return True

"""Which adapter speaks to which provider (ADR-0036): the one place a credential's
`provider` is turned into code. `openai_compatible` is hand-written over httpx; `anthropic`
and `google` use their vendors' SDKs (`scoring.llm.anthropic`, `scoring.llm.google`), over
httpx2, under the same bounds (`scoring.llm.sdk`). `transport` is a test's: an
`httpx.MockTransport` for the first, an `httpx2.MockTransport` for the other two; None is
the network. A transport of the wrong library is a programming error (`TypeError`), never an
outcome."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final

import httpx
import httpx2

from intentguard.scoring.llm import anthropic, google, openai_compatible
from intentguard.scoring.llm.batch import BatchClient
from intentguard.scoring.llm.exchange import TOTAL_TIMEOUT, Exchange

OPENAI_COMPATIBLE: Final = openai_compatible.PROVIDER
ANTHROPIC: Final = anthropic.PROVIDER
GOOGLE: Final = google.PROVIDER
type Transport = httpx.AsyncBaseTransport | httpx2.AsyncBaseTransport


class UnknownProviderError(ValueError):
    """A credential names a provider this build has no adapter for."""


def _httpx(transport: Transport | None) -> httpx.AsyncBaseTransport | None:
    if transport is not None and not isinstance(transport, httpx.AsyncBaseTransport):
        msg = "this provider's adapter takes an httpx transport"
        raise TypeError(msg)
    return transport


def _httpx2(transport: Transport | None) -> httpx2.AsyncBaseTransport | None:
    if transport is not None and not isinstance(transport, httpx2.AsyncBaseTransport):
        msg = "this provider's adapter takes an httpx2 transport"
        raise TypeError(msg)
    return transport


def send(
    provider: str,
    *,
    base_url: str,
    secret: str,
    host_port: str,
    model: str,
    messages: Sequence[Mapping[str, str]],
    transport: Transport | None = None,
    budget: float = TOTAL_TIMEOUT,
) -> Exchange:
    """One request to the provider's adapter: its outcome, never an exception."""
    if provider == OPENAI_COMPATIBLE:
        return openai_compatible.send(
            base_url=base_url,
            secret=secret,
            model=model,
            messages=messages,
            transport=_httpx(transport),
            budget=budget,
        )
    if provider == ANTHROPIC:
        return anthropic.send(
            base_url=base_url,
            secret=secret,
            host_port=host_port,
            model=model,
            messages=messages,
            transport=_httpx2(transport),
            budget=budget,
        )
    if provider == GOOGLE:
        return google.send(
            base_url=base_url,
            secret=secret,
            host_port=host_port,
            model=model,
            messages=messages,
            transport=_httpx2(transport),
            budget=budget,
        )
    raise UnknownProviderError


def batch_client(
    provider: str,
    *,
    base_url: str,
    secret: str,
    host_port: str,
    model: str,
    transport: Transport | None = None,
) -> BatchClient:
    """The provider's batch interface (`anthropic` and `google` have one)."""
    if provider == ANTHROPIC:
        return anthropic.AnthropicBatches(
            base_url=base_url,
            secret=secret,
            host_port=host_port,
            model=model,
            transport=_httpx2(transport),
        )
    if provider == GOOGLE:
        return google.GoogleBatches(
            base_url=base_url,
            secret=secret,
            host_port=host_port,
            model=model,
            transport=_httpx2(transport),
        )
    raise UnknownProviderError

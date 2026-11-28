"""Helpers for the LLM scorer tests (ADR-0036): settings with a key and an allowlist, a
provider played by `httpx.MockTransport` (no request leaves the test process), and the
credential, consent and model-version rows a scoring test needs."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

import httpx

from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import register_llm_scorer
from intentguard.orgs.models import Membership, ProviderCredential
from intentguard.orgs.services import create_credential, grant_consent
from intentguard.scoring.llm import prompt

HOST = "llm.example:443"
BASE_URL = "https://llm.example/v1"
# The vendors' own endpoints (slice 4.11): the SDK adapters append their paths to these.
ANTHROPIC_HOST = "api.anthropic.com:443"
ANTHROPIC_URL = "https://api.anthropic.com"
GOOGLE_HOST = "generativelanguage.googleapis.com:443"
GOOGLE_URL = "https://generativelanguage.googleapis.com"
VENDORS = {
    "anthropic": (ANTHROPIC_URL, ANTHROPIC_HOST, "claude-test"),
    "google": (GOOGLE_URL, GOOGLE_HOST, "gemini-test"),
}
# Put together here, so no source line holds it whole: a log line can only get it from
# the credential, never from a traceback quoting this file.
SECRET = "sk-" + "canary" + "key" + "0123456789abcdef"
ANSWER = {
    "label": "INTERESTED",
    "p_interested": 0.8,
    "p_uncertain": 0.1,
    "p_disengaged": 0.1,
    "rationale": "The customer asked for the details.",
    "quotes": ["send me the details", "an invented sentence"],
}

type Handler = Callable[[httpx.Request], httpx.Response]


def completion(content: object = None, **message: object) -> dict[str, object]:
    return {
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": json.dumps(ANSWER) if content is None else content,
                    "refusal": None,
                    **message,
                },
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 50, "completion_tokens": 20},
    }


def answering(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json=completion())


@dataclass
class Provider:
    """The provider the tests talk to: what it was sent, and how it answers."""

    handler: Handler = answering
    requests: list[httpx.Request] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        with self._lock:
            self.requests.append(request)
        return self.handler(request)

    def bodies(self) -> list[dict[str, object]]:
        return [json.loads(request.content) for request in self.requests]

    def sent_text(self) -> str:
        """Everything the provider was sent, as text: bodies and headers."""
        parts = []
        for request in self.requests:
            parts.append(request.content.decode("utf-8"))
            parts.extend(f"{k}: {v}" for k, v in request.headers.items())
        return "\n".join(parts)

    def transcripts(self) -> list[str]:
        """The data blocks the provider was sent."""
        blocks = []
        for body in self.bodies():
            user = body["messages"][1]["content"]  # type: ignore[index]
            boundary = user.split("<<<TRANSCRIPT ", 1)[1].split(">>>", 1)[0]
            blocks.append(prompt.data_block(user, boundary))
        return blocks


@contextmanager
def answering_with(provider: Provider, handler: Handler) -> Iterator[None]:
    before = provider.handler
    provider.handler = handler
    try:
        yield
    finally:
        provider.handler = before


def credential(
    owner: Membership,
    *,
    label: str = "primary",
    cap: int = 200,
    secret: str = SECRET,
    provider: str = "openai_compatible",
) -> ProviderCredential:
    """A credential of the owner's organization; `anthropic` and `google` name their vendor's
    own endpoint and a model id."""
    base_url, _, model = VENDORS.get(provider, (BASE_URL, HOST, "gpt-test"))
    return create_credential(
        actor=owner,
        label=label,
        base_url=base_url,
        model=model,
        secret=secret,
        daily_request_cap=cap,
        provider=provider,
    )


def consent(owner: Membership, host: str = HOST) -> None:
    grant_consent(actor=owner, host=host, slug=owner.org.slug)


def llm_model(
    owner: Membership, chosen: ProviderCredential, *, name: str = "acme-llm", version: str = "v1"
) -> ModelVersion:
    return register_llm_scorer(actor=owner, credential_id=chosen.pk, name=name, version=version)

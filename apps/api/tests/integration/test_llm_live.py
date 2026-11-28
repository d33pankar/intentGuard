"""The adapter against a real OpenAI-compatible server (ADR-0036): opt-in, never in CI.

    IG_TEST_LLM_ENDPOINT=http://localhost:11434/v1 IG_TEST_LLM_MODEL=llama3.2:3b \\
        uv run pytest tests/integration/test_llm_live.py

Meant for a local model already on the laptop (no download, no money): a paid endpoint
needs the product owner's approval first. Only invented text is sent. The key, when the
server needs one, comes from IG_TEST_LLM_KEY and is never printed.
"""

from __future__ import annotations

import os

import pytest

from intentguard.scoring.llm import openai_compatible as adapter
from intentguard.scoring.llm import prompt
from intentguard.scoring.llm.grounding import ground

ENDPOINT = os.environ.get("IG_TEST_LLM_ENDPOINT", "")
MODEL = os.environ.get("IG_TEST_LLM_MODEL", "")
INVENTED = "Agent: Shall I send the Aurora card details? Customer: Yes, send me the details."

pytestmark = pytest.mark.skipif(
    not (ENDPOINT and MODEL), reason="opt-in: set IG_TEST_LLM_ENDPOINT and IG_TEST_LLM_MODEL"
)


def test_a_real_server_answers_through_the_schema() -> None:  # pragma: no cover - opt-in
    outgoing = prompt.outgoing_text(INVENTED, region="IN")
    built = prompt.build(outgoing)
    exchange = adapter.send(
        base_url=ENDPOINT.rstrip("/"),
        secret=os.environ.get("IG_TEST_LLM_KEY", ""),
        model=MODEL,
        messages=built.messages,
    )

    assert exchange.outcome == "ok", exchange.outcome
    assert exchange.answer is not None
    assert 0.0 <= exchange.answer.score <= 1.0
    ground(exchange.answer.quotes, outgoing.text)  # grounding never fails, it drops

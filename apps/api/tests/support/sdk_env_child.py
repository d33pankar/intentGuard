"""The child of `tests/unit/test_llm_sdk_environment.py`: a fresh interpreter that runs the
Anthropic or the Google adapter (one request, then a batch submission) over an in-memory
`httpx2.MockTransport`, once per environment it is given, and prints what the transport saw as
one JSON line per environment. A fresh interpreter, because an SDK reads some of its
environment when it is imported.

Nothing here reaches a network: the only transport is the in-memory one. Run as
`python -I sdk_env_child.py <anthropic|google> '<json list of [name, {VAR: value}]>'`."""

from __future__ import annotations

import json
import os
import sys
import warnings
from typing import Any

import httpx2

from intentguard.scoring.llm import anthropic, batch, google, prompt

SECRET = "sk-" + "canary" + "key" + "0123456789abcdef"
ANSWER = {
    "label": "INTERESTED",
    "p_interested": 0.8,
    "p_uncertain": 0.1,
    "p_disengaged": 0.1,
    "rationale": "ok",
    "quotes": [],
}
KEY = "00000000-0000-0000-0000-000000000001"
ANTHROPIC = "https://api.anthropic.com"
GOOGLE = "https://generativelanguage.googleapis.com"
BATCH_ANTHROPIC: dict[str, Any] = {
    "id": "msgbatch_1",
    "type": "message_batch",
    "processing_status": "in_progress",
    "request_counts": {"processing": 1, "succeeded": 0, "errored": 0, "canceled": 0, "expired": 0},
    "created_at": "2026-01-01T00:00:00Z",
    "expires_at": "2026-01-02T00:00:00Z",
    "ended_at": None,
    "cancel_initiated_at": None,
    "results_url": None,
}


def _recorder(sink: list[dict[str, Any]], vendor: str) -> Any:
    def handler(request: httpx2.Request) -> httpx2.Response:
        sink.append(
            {
                "method": request.method,
                "url": str(request.url),
                "headers": {k.lower(): v for k, v in request.headers.items()},
                "body_len": len(request.content or b""),
            }
        )
        path = request.url.path
        if vendor == "anthropic":
            if path.endswith("/messages"):
                return httpx2.Response(
                    200,
                    json={
                        "id": "msg_1",
                        "type": "message",
                        "role": "assistant",
                        "model": "claude-test",
                        "content": [{"type": "text", "text": json.dumps(ANSWER)}],
                        "stop_reason": "end_turn",
                        "stop_sequence": None,
                        "usage": {"input_tokens": 5, "output_tokens": 5},
                    },
                )
            return httpx2.Response(200, json=BATCH_ANTHROPIC)
        if path.endswith(":generateContent"):
            return httpx2.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {"role": "model", "parts": [{"text": json.dumps(ANSWER)}]},
                            "finishReason": "STOP",
                        }
                    ],
                    "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 5},
                },
            )
        return httpx2.Response(200, json={"name": "batches/abc", "state": "JOB_STATE_PENDING"})

    return handler


def observe(vendor: str) -> dict[str, Any]:
    messages = prompt.build(
        prompt.outgoing_text("Agent: hi Customer: send me the details", region="IN")
    ).messages
    seen: list[dict[str, Any]] = []
    result: dict[str, Any] = {}
    module, base, host, model = (
        (anthropic, ANTHROPIC, "api.anthropic.com:443", "claude-test")
        if vendor == "anthropic"
        else (google, GOOGLE, "generativelanguage.googleapis.com:443", "gemini-test")
    )
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            exchange = module.send(
                base_url=base,
                secret=SECRET,
                host_port=host,
                model=model,
                messages=messages,
                transport=httpx2.MockTransport(_recorder(seen, vendor)),
                budget=20,
            )
            result["send"] = f"{exchange.outcome}:{exchange.failure or ''}"
            result["label"] = exchange.answer.label if exchange.answer else None
            client_class = (
                anthropic.AnthropicBatches if vendor == "anthropic" else google.GoogleBatches
            )
            client = client_class(
                base_url=base,
                secret=SECRET,
                host_port=host,
                model=model,
                transport=httpx2.MockTransport(_recorder(seen, vendor)),
            )
            try:
                client.submit([batch.BatchRequest(KEY, tuple(messages))])
                result["submit"] = "ok"
            except Exception as exc:  # a probe: say what happened, by type
                result["submit"] = type(exc).__name__
        except BaseException as exc:
            result["raised"] = type(exc).__name__
    result["requests"] = [
        {**r, "headers": {k: v for k, v in r["headers"].items() if k != "content-length"}}
        for r in seen
    ]
    result["warnings"] = sorted({w.category.__name__ for w in caught})
    return result


def main() -> None:
    vendor = sys.argv[1]
    cases: list[tuple[str, dict[str, str]]] = json.loads(sys.argv[2])
    for name, env in cases:
        before = dict(os.environ)
        os.environ.update(env)
        try:
            outcome = observe(vendor)
        finally:
            os.environ.clear()
            os.environ.update(before)
        sys.stdout.write("RESULT " + json.dumps({"case": name, **outcome}, sort_keys=True) + "\n")


main()

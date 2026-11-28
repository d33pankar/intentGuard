"""The e2e stub's Anthropic and Google shapes (ADR-0036, slice 4.11), canned and plain HTTP.

`manage.py llm_stub` already answers an OpenAI-compatible `POST /v1/chat/completions`. A
credential of provider `anthropic` or `google` pointed at the same stub (`http://llm-stub:8090`,
on the allowlist as `http://llm-stub:8090`) is answered in its vendor's shape, so a journey can
score a call and backfill a past period against it, in `jobs` mode and through the batch
interface, with no real provider and no key:

- Anthropic: `POST /v1/messages`; the Message Batches API at `/v1/messages/batches` (create,
  retrieve, `/results` as JSON lines in reverse order, `/cancel`).
- Google: `POST /v1beta/models/{model}:generateContent`; `:batchGenerateContent`,
  `GET /v1beta/batches/{id}`, `POST /v1beta/batches/{id}:cancel`.

The answer follows the transcript the request carries, exactly as the OpenAI-compatible one
does (`llm_stub.canned_content`). A key equal to `stub-reject` gets the vendor's 401. A
transcript holding `stub-refusal` is answered with the vendor's refusal (`stop_reason`
`refusal`; finish `SAFETY`); one in a batch holding `stub-batch-error` is that request's
`errored` result. A batch ends `BATCH_ENDS_AFTER` seconds after it was created and can be
cancelled before: its requests then end `canceled`. Nothing a request holds is logged.
"""

from __future__ import annotations

import itertools
import json
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final

BATCH_ENDS_AFTER: Final = 1.0  # seconds from creation to a batch's end
REFUSAL_MARKER: Final = "stub-refusal"
BATCH_ERROR_MARKER: Final = "stub-batch-error"
_counter = itertools.count(1)


@dataclass(slots=True)
class StubBatch:
    """A batch the stub holds: what it was asked, when, and whether it was cancelled."""

    identifier: str
    created: float
    requests: list[dict[str, Any]]
    cancelled: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)

    def ended(self, now: float) -> bool:
        return self.cancelled or now >= self.created + BATCH_ENDS_AFTER


class Batches:
    """The stub's batches, by id, for both vendors."""

    def __init__(self) -> None:
        self._by_id: dict[str, StubBatch] = {}
        self._lock = threading.Lock()

    def add(self, prefix: str, requests: list[dict[str, Any]]) -> StubBatch:
        batch = StubBatch(f"{prefix}{next(_counter)}", time.monotonic(), requests)
        with self._lock:
            self._by_id[batch.identifier] = batch
        return batch

    def get(self, identifier: str) -> StubBatch | None:
        with self._lock:
            return self._by_id.get(identifier)


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


# ---- Anthropic -----------------------------------------------------------------------------


def anthropic_text(body: dict[str, Any]) -> str:
    """The user message's text of a Messages request (a string, or text blocks)."""
    messages = body.get("messages")
    if not isinstance(messages, list):
        return ""
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "user":
            content = message.get("content")
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                return "".join(
                    str(block.get("text", "")) for block in content if isinstance(block, dict)
                )
    return ""


def anthropic_message(
    body: dict[str, Any], transcript: str, content: dict[str, object]
) -> dict[str, Any]:
    """A Messages response: the answer as a text block, or a refusal."""
    refused = REFUSAL_MARKER in transcript.lower()
    return {
        "id": "msg_stub",
        "type": "message",
        "role": "assistant",
        "model": str(body.get("model", "stub")),
        "content": [] if refused else [{"type": "text", "text": json.dumps(content)}],
        "stop_reason": "refusal" if refused else "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": max(1, len(transcript) // 4), "output_tokens": 40},
        **({"stop_details": {"type": "refusal", "category": "general_harms"}} if refused else {}),
    }


def anthropic_batch(batch: StubBatch, origin: str, now: float) -> dict[str, Any]:
    ended = batch.ended(now)
    created = datetime.now(UTC) - timedelta(seconds=now - batch.created)
    count = len(batch.requests)
    return {
        "id": batch.identifier,
        "type": "message_batch",
        "processing_status": "ended" if ended else "in_progress",
        "request_counts": {
            "processing": 0 if ended else count,
            "succeeded": 0 if batch.cancelled or not ended else count,
            "errored": 0,
            "canceled": count if batch.cancelled else 0,
            "expired": 0,
        },
        "created_at": _iso(created),
        "ended_at": _iso(datetime.now(UTC)) if ended else None,
        "expires_at": _iso(created + timedelta(hours=24)),
        "archived_at": None,
        "cancel_initiated_at": _iso(datetime.now(UTC)) if batch.cancelled else None,
        "results_url": f"{origin}/v1/messages/batches/{batch.identifier}/results"
        if ended
        else None,
    }


def anthropic_results(batch: StubBatch, answer_for: Any) -> bytes:
    """The batch's results as JSON lines, last request first: results are keyed by
    `custom_id`, never by position."""
    lines = []
    for request in reversed(batch.requests):
        custom_id = str(request.get("custom_id", ""))
        params = request.get("params", {})
        transcript = anthropic_text(params if isinstance(params, dict) else {})
        if batch.cancelled:
            result: dict[str, Any] = {"type": "canceled"}
        elif BATCH_ERROR_MARKER in transcript.lower():
            result = {
                "type": "errored",
                "error": {"type": "error", "error": {"type": "api_error", "message": "stub"}},
            }
        else:
            body = params if isinstance(params, dict) else {}
            result = {
                "type": "succeeded",
                "message": anthropic_message(body, transcript, answer_for(transcript)),
            }
        lines.append(json.dumps({"custom_id": custom_id, "result": result}))
    return ("\n".join(lines) + "\n").encode("utf-8")


# ---- Google --------------------------------------------------------------------------------


def gemini_text(body: dict[str, Any]) -> str:
    """The user's text of a `generateContent` request."""
    contents = body.get("contents")
    if not isinstance(contents, list):
        return ""
    for content in reversed(contents):
        if isinstance(content, dict):
            parts = content.get("parts")
            if isinstance(parts, list):
                return "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict))
    return ""


def gemini_response(transcript: str, content: dict[str, object]) -> dict[str, Any]:
    """A `generateContent` response: the answer as a text part, or a safety stop."""
    refused = REFUSAL_MARKER in transcript.lower()
    candidate: dict[str, Any] = {"index": 0, "finishReason": "SAFETY" if refused else "STOP"}
    if not refused:
        candidate["content"] = {"role": "model", "parts": [{"text": json.dumps(content)}]}
    return {
        "candidates": [candidate],
        "usageMetadata": {
            "promptTokenCount": max(1, len(transcript) // 4),
            "candidatesTokenCount": 40,
        },
    }


def gemini_error(code: int, status: str) -> dict[str, Any]:
    return {"error": {"code": code, "message": "stub", "status": status}}


def gemini_batch(batch: StubBatch, now: float, answer_for: Any) -> dict[str, Any]:
    """The batch as the Gemini API's operation: its state, and once it ended its inlined
    responses (last request first), each with the metadata it was submitted with."""
    ended = batch.ended(now)
    state = "BATCH_STATE_CANCELLED" if batch.cancelled else "BATCH_STATE_SUCCEEDED"
    metadata: dict[str, Any] = {
        "@type": "type.googleapis.com/google.ai.generativelanguage.v1main.GenerateContentBatch",
        "state": state if ended else "BATCH_STATE_RUNNING",
    }
    if ended and not batch.cancelled:
        responses = []
        for entry in reversed(batch.requests):
            request = entry.get("request", {})
            transcript = gemini_text(request if isinstance(request, dict) else {})
            item: dict[str, Any] = {"metadata": entry.get("metadata", {})}
            if BATCH_ERROR_MARKER in transcript.lower():
                item["error"] = {"code": 13, "message": "stub"}
            else:
                item["response"] = gemini_response(transcript, answer_for(transcript))
            responses.append(item)
        metadata["output"] = {"inlinedResponses": {"inlinedResponses": responses}}
    return {"name": f"batches/{batch.identifier}", "done": ended, "metadata": metadata}

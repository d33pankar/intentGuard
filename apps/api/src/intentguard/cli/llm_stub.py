"""A local stand-in for an LLM provider, for e2e journeys (ADR-0036).

`manage.py llm_stub --port N` serves `POST /v1/chat/completions` over plain HTTP with
canned answers that meet the scorer's schema; `GET /health` answers 200. Since slice 4.11 it
also answers in Anthropic's and Google's shapes, their batch interfaces included
(`llm_stub_vendors`: `/v1/messages`, `/v1/messages/batches`, `/v1beta/models/...`,
`/v1beta/batches/...`). It is never the image's entrypoint: only the e2e Compose override
(`infra/compose.e2e.yaml`) starts it, and lists it in `LLM_ALLOWED_HOSTS` as
`http://llm-stub:8090`.

The answer depends on the transcript the request carries (the block between its
delimiter lines), so a journey can predict it: words of interest ("send me", "sign me
up", "interested") answer INTERESTED, words of refusal ("not interested", "no thanks",
"stop calling") DISENGAGED, and anything else is one of the three by a hash of the text.
The first sentence of the transcript is quoted word for word, so the rationale is
grounded; a transcript holding `ungrounded` gets an invented quote instead, which the
scorer drops. A key equal to `stub-reject` gets a 401. Nothing a request holds is
logged.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Final

from intentguard.cli import llm_stub_vendors as vendors

CHAT_PATH: Final = "/v1/chat/completions"
MAX_REQUEST_BYTES: Final = 64 * 1024 * 1024  # a batch of a few thousand requests
REJECTED_KEY: Final = "stub-reject"
_BLOCK = re.compile(
    r"<<<TRANSCRIPT (?P<b>[0-9a-f]+)>>>\n(?P<text>.*)\n<<<END TRANSCRIPT (?P=b)>>>", re.S
)
_INTEREST = ("send me", "sign me up", "interested", "sounds good", "call me")
_REFUSAL = ("not interested", "no thanks", "stop calling", "no longer", "not for me")
_LABELS: Final = ("INTERESTED", "UNCERTAIN", "DISENGAGED")
_PROBABILITIES: Final = {
    "INTERESTED": (0.8, 0.15, 0.05),
    "UNCERTAIN": (0.2, 0.6, 0.2),
    "DISENGAGED": (0.05, 0.15, 0.8),
}


def transcript_of(body: dict[str, object]) -> str:
    """The data block of the request's last user message, or ""."""
    messages = body.get("messages")
    if not isinstance(messages, list):
        return ""
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "user":
            content = message.get("content")
            found = _BLOCK.search(content) if isinstance(content, str) else None
            return found.group("text") if found else ""
    return ""


def label_for(text: str) -> str:
    lowered = text.lower()
    if any(cue in lowered for cue in _REFUSAL):
        return "DISENGAGED"
    if any(cue in lowered for cue in _INTEREST):
        return "INTERESTED"
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return _LABELS[digest[0] % len(_LABELS)]


def first_sentence(text: str) -> str:
    """The text's first sentence, word for word, at most 120 characters."""
    stripped = text.strip()
    match = re.search(r"[.!?]", stripped)
    sentence = stripped[: match.end()] if match else stripped
    return sentence[:120].strip()


def canned_content(text: str) -> dict[str, object]:
    """The answer the scorer's schema wants for `text` (a transcript): what a journey
    predicts from the transcript, as every vendor's response carries it."""
    label = label_for(text)
    p_interested, p_uncertain, p_disengaged = _PROBABILITIES[label]
    quote = (
        "The customer asked for a platinum upgrade."
        if "ungrounded" in text.lower()
        else first_sentence(text)
    )
    return {
        "label": label,
        "p_interested": p_interested,
        "p_uncertain": p_uncertain,
        "p_disengaged": p_disengaged,
        "rationale": f"The stub read the customer as {label.lower()}.",
        "quotes": [quote] if quote else [],
    }


def vendor_transcript(text: str) -> str:
    """The data block of a user message in any vendor's request (or "")."""
    found = _BLOCK.search(text)
    return found.group("text") if found else ""


def answer_for(body: dict[str, object]) -> dict[str, object]:
    """The chat completion for a request body."""
    text = transcript_of(body)
    content = canned_content(text)
    return {
        "id": "chatcmpl-stub",
        "object": "chat.completion",
        "model": str(body.get("model", "stub")),
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": json.dumps(content), "refusal": None},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": max(1, len(text) // 4), "completion_tokens": 40},
    }


def vendor_answer(user_text: str) -> dict[str, object]:
    """The canned answer for a vendor's user message (the transcript between its delimiters)."""
    return canned_content(vendor_transcript(user_text))


class StubHandler(BaseHTTPRequestHandler):
    server_version = "intentguard-llm-stub"
    batches = vendors.Batches()

    def log_message(self, format: str, *args: object) -> None:
        return  # never the request line or a body

    # ---- routing --------------------------------------------------------------------------

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self._send(HTTPStatus.OK, {"status": "ok"})
        elif path.startswith("/v1/messages/batches/"):
            self._anthropic_batch_get(path.removeprefix("/v1/messages/batches/"))
        elif path.startswith("/v1beta/batches/"):
            self._gemini_batch_get(path.removeprefix("/v1beta/batches/"))
        else:
            self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == CHAT_PATH:
            self._chat()
        elif path == "/v1/messages":
            self._anthropic_message()
        elif path == "/v1/messages/batches":
            self._anthropic_batch_create()
        elif path.startswith("/v1/messages/batches/") and path.endswith("/cancel"):
            self._anthropic_batch_cancel(
                path.removeprefix("/v1/messages/batches/")[: -len("/cancel")]
            )
        elif path.startswith("/v1beta/models/") and path.endswith(":generateContent"):
            self._gemini_generate()
        elif path.startswith("/v1beta/models/") and path.endswith(":batchGenerateContent"):
            self._gemini_batch_create()
        elif path.startswith("/v1beta/batches/") and path.endswith(":cancel"):
            self._gemini_batch_cancel(path.removeprefix("/v1beta/batches/")[: -len(":cancel")])
        else:
            self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})

    # ---- OpenAI-compatible ----------------------------------------------------------------

    def _chat(self) -> None:
        if self.headers.get("Authorization", "") == f"Bearer {REJECTED_KEY}":
            self._send(HTTPStatus.UNAUTHORIZED, {"error": "invalid key"})
            return
        body = self._json_body()
        if body is not None:
            self._send(HTTPStatus.OK, answer_for(body))

    # ---- Anthropic ------------------------------------------------------------------------

    def _anthropic_rejected(self) -> bool:
        if self.headers.get("Authorization", "") == f"Bearer {REJECTED_KEY}":
            self._send(
                HTTPStatus.UNAUTHORIZED,
                {"type": "error", "error": {"type": "authentication_error", "message": "stub"}},
            )
            return True
        return False

    def _anthropic_message(self) -> None:
        if self._anthropic_rejected():
            return
        body = self._json_body()
        if body is not None:
            text = vendors.anthropic_text(body)
            self._send(HTTPStatus.OK, vendors.anthropic_message(body, text, vendor_answer(text)))

    def _anthropic_batch_create(self) -> None:
        if self._anthropic_rejected():
            return
        body = self._json_body()
        requests = body.get("requests") if body is not None else None
        if body is None:
            return
        if not isinstance(requests, list):
            self._send(HTTPStatus.BAD_REQUEST, {"error": "no requests"})
            return
        batch = self.batches.add("msgbatch_stub", [r for r in requests if isinstance(r, dict)])
        self._send(HTTPStatus.OK, vendors.anthropic_batch(batch, self._origin(), time.monotonic()))

    def _anthropic_batch_get(self, tail: str) -> None:
        if self._anthropic_rejected():
            return
        results = tail.endswith("/results")
        batch = self.batches.get(tail.removesuffix("/results"))
        if batch is None:
            self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})
        elif results:
            self._raw(
                HTTPStatus.OK,
                vendors.anthropic_results(batch, vendor_answer),
                "application/x-jsonl",
            )
        else:
            self._send(
                HTTPStatus.OK, vendors.anthropic_batch(batch, self._origin(), time.monotonic())
            )

    def _anthropic_batch_cancel(self, identifier: str) -> None:
        if self._anthropic_rejected():
            return
        batch = self.batches.get(identifier)
        if batch is None:
            self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return
        batch.cancelled = True
        self._send(HTTPStatus.OK, vendors.anthropic_batch(batch, self._origin(), time.monotonic()))

    # ---- Google ---------------------------------------------------------------------------

    def _gemini_rejected(self) -> bool:
        if self.headers.get("x-goog-api-key", "") == REJECTED_KEY:
            self._send(HTTPStatus.UNAUTHORIZED, vendors.gemini_error(401, "UNAUTHENTICATED"))
            return True
        return False

    def _gemini_generate(self) -> None:
        if self._gemini_rejected():
            return
        body = self._json_body()
        if body is not None:
            text = vendors.gemini_text(body)
            self._send(HTTPStatus.OK, vendors.gemini_response(text, vendor_answer(text)))

    def _gemini_batch_create(self) -> None:
        if self._gemini_rejected():
            return
        body = self._json_body()
        if body is None:
            return
        found: Any = body.get("batch", {})
        entries: Any = (
            found.get("inputConfig", {}).get("requests", {}).get("requests")
            if isinstance(found, dict)
            else None
        )
        if not isinstance(entries, list):
            self._send(HTTPStatus.BAD_REQUEST, vendors.gemini_error(400, "INVALID_ARGUMENT"))
            return
        batch = self.batches.add("stubbatch", [e for e in entries if isinstance(e, dict)])
        self._send(HTTPStatus.OK, vendors.gemini_batch(batch, time.monotonic(), vendor_answer))

    def _gemini_batch_get(self, identifier: str) -> None:
        if self._gemini_rejected():
            return
        batch = self.batches.get(identifier)
        if batch is None:
            self._send(HTTPStatus.NOT_FOUND, vendors.gemini_error(404, "NOT_FOUND"))
        else:
            self._send(HTTPStatus.OK, vendors.gemini_batch(batch, time.monotonic(), vendor_answer))

    def _gemini_batch_cancel(self, identifier: str) -> None:
        if self._gemini_rejected():
            return
        batch = self.batches.get(identifier)
        if batch is None:
            self._send(HTTPStatus.NOT_FOUND, vendors.gemini_error(404, "NOT_FOUND"))
            return
        batch.cancelled = True
        self._send(HTTPStatus.OK, {})

    # ---- plumbing -------------------------------------------------------------------------

    def _origin(self) -> str:
        """The stub's own address as the client reached it: the results URL points back here."""
        return f"http://{self.headers.get('Host', 'localhost')}"

    def _json_body(self) -> dict[str, Any] | None:
        """The request's JSON object, or None after the error answer has been sent."""
        length = self.headers.get("Content-Length", "")
        if not length.isdigit() or int(length) > MAX_REQUEST_BYTES:
            self._send(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "too large"})
            return None
        try:
            body = json.loads(self.rfile.read(int(length)))
        except ValueError:
            self._send(HTTPStatus.BAD_REQUEST, {"error": "not json"})
            return None
        if not isinstance(body, dict):
            self._send(HTTPStatus.BAD_REQUEST, {"error": "not an object"})
            return None
        return body

    def _send(self, status: HTTPStatus, payload: dict[str, object]) -> None:
        self._raw(status, json.dumps(payload).encode("utf-8"), "application/json")

    def _raw(self, status: HTTPStatus, data: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def server(host: str, port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), StubHandler)

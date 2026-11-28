"""The e2e stub (ADR-0036): its answers meet the scorer's schema, follow the transcript
it is sent, quote it word for word (so the scorer keeps the quote), and an
`ungrounded` transcript gets an invented quote the scorer drops. Served over a real
socket on the loopback, as the e2e override runs it."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator

import httpx
import pytest

from intentguard.cli import llm_stub, llm_stub_vendors
from intentguard.scoring.llm import openai_compatible as adapter
from intentguard.scoring.llm import prompt
from intentguard.scoring.llm.grounding import ground
from intentguard.scoring.llm.schema import LlmAnswer


def _body(text: str) -> dict[str, object]:
    built = prompt.build(prompt.outgoing_text(text, region="IN"))
    return adapter.request_body("stub-model", built.messages)


@pytest.mark.parametrize(
    ("text", "label"),
    [
        ("Customer: Yes, send me the details.", "INTERESTED"),
        ("Customer: No thanks, I am not interested.", "DISENGAGED"),
    ],
)
def test_the_answer_follows_the_transcript_and_meets_the_schema(text: str, label: str) -> None:
    answer = llm_stub.answer_for(_body(text))
    content = answer["choices"][0]["message"]["content"]  # type: ignore[index]

    parsed = LlmAnswer.model_validate_json(content)
    assert parsed.label == label
    assert ground(parsed.quotes, prompt.outgoing_text(text, region="IN").text).grounded


def test_an_ungrounded_transcript_gets_a_quote_the_scorer_drops() -> None:
    text = "Customer: ungrounded reply, maybe later."
    content = llm_stub.answer_for(_body(text))["choices"][0]["message"]["content"]  # type: ignore[index]

    assert not ground(LlmAnswer.model_validate_json(content).quotes, text).grounded


@pytest.fixture
def stub() -> Iterator[str]:
    server = llm_stub.server("127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    finally:
        server.shutdown()
        server.server_close()


def test_the_adapter_reads_the_stub_over_a_socket(stub: str) -> None:
    built = prompt.build(prompt.outgoing_text("Customer: please sign me up.", region="IN"))
    exchange = adapter.send(base_url=stub, secret="stub-key", model="stub", messages=built.messages)
    rejected = adapter.send(
        base_url=stub, secret=llm_stub.REJECTED_KEY, model="stub", messages=built.messages
    )
    with httpx.Client(trust_env=False) as client:
        health = client.get(stub.removesuffix("/v1") + "/health")

    assert exchange.outcome == "ok" and exchange.answer is not None
    assert exchange.answer.label == "INTERESTED"
    assert rejected.outcome == "auth"
    assert health.status_code == 200 and json.loads(health.content) == {"status": "ok"}


def test_the_stub_refuses_what_is_not_a_completion(stub: str) -> None:
    with httpx.Client(trust_env=False) as client:
        assert client.post(stub + "/other", content=b"{}").status_code == 404
        assert client.post(stub + "/chat/completions", content=b"not json").status_code == 400


# ---- the vendors' shapes (slice 4.11) -------------------------------------------------------


@pytest.fixture
def origin(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[str, str]]:
    """The stub on the loopback, its base URL and its `host:port`; a batch ends at once."""
    monkeypatch.setattr(llm_stub_vendors, "BATCH_ENDS_AFTER", 0.0)
    server = llm_stub.server("127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        yield f"http://127.0.0.1:{port}", f"127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


def _messages(text: str) -> tuple[dict[str, str], ...]:
    return prompt.build(prompt.outgoing_text(text, region="IN")).messages


def test_the_vendors_adapters_read_the_stub_over_a_socket(origin: tuple[str, str]) -> None:
    from intentguard.scoring.llm import anthropic, google

    base, host = origin
    for send in (anthropic.send, google.send):
        good = send(
            base_url=base,
            secret="stub-key",
            host_port=host,
            model="stub",
            messages=_messages("Customer: please sign me up."),
        )
        rejected = send(
            base_url=base,
            secret=llm_stub.REJECTED_KEY,
            host_port=host,
            model="stub",
            messages=_messages("Customer: please sign me up."),
        )
        refused = send(
            base_url=base,
            secret="stub-key",
            host_port=host,
            model="stub",
            messages=_messages("Customer: stub-refusal."),
        )

        assert (
            good.outcome == "ok" and good.answer is not None and good.answer.label == "INTERESTED"
        )
        assert ground(good.answer.quotes, "Customer: please sign me up.").grounded
        assert rejected.outcome == "auth"
        assert (refused.outcome, refused.retryable) == ("refused", False)


def test_a_batch_through_the_stub_comes_back_keyed_last_request_first(
    origin: tuple[str, str],
) -> None:
    from intentguard.scoring.llm import anthropic, batch, google

    base, host = origin
    texts = {
        "k1": "Customer: sign me up.",
        "k2": "Customer: no thanks, not interested.",
        "k3": "Customer: stub-batch-error.",
    }
    requests = [batch.BatchRequest(key, _messages(text)) for key, text in texts.items()]
    clients = (
        anthropic.AnthropicBatches(base_url=base, secret="k", host_port=host, model="stub"),
        google.GoogleBatches(base_url=base, secret="k", host_port=host, model="stub"),
    )

    for client in clients:
        batch_id = client.submit(requests)
        assert client.status(batch_id).state == batch.ENDED
        items = client.results(batch_id)

        assert [item.key for item in items] == ["k3", "k2", "k1"]  # not the order submitted
        by_key = {item.key: item for item in items}
        assert by_key["k3"].result == batch.ERRORED
        assert by_key["k1"].exchange is not None and by_key["k1"].exchange.answer is not None
        assert by_key["k1"].exchange.answer.label == "INTERESTED"
        assert by_key["k2"].exchange is not None and by_key["k2"].exchange.answer is not None
        assert by_key["k2"].exchange.answer.label == "DISENGAGED"


def test_a_cancelled_batch_through_the_stub_ends_canceled(origin: tuple[str, str]) -> None:
    from intentguard.scoring.llm import anthropic, batch

    base, host = origin
    client = anthropic.AnthropicBatches(base_url=base, secret="k", host_port=host, model="stub")
    batch_id = client.submit([batch.BatchRequest("k1", _messages("Customer: sign me up."))])

    client.cancel(batch_id)

    assert [item.result for item in client.results(batch_id)] == [batch.CANCELED]


def test_the_vendor_routes_refuse_what_is_not_theirs(origin: tuple[str, str]) -> None:
    base, _ = origin
    with httpx.Client(trust_env=False) as client:
        assert client.post(base + "/v1/messages/batches", content=b"{}").status_code == 400
        assert client.get(base + "/v1/messages/batches/nope").status_code == 404
        assert client.get(base + "/v1beta/batches/nope").status_code == 404
        assert client.post(base + "/v1/messages", content=b"not json").status_code == 400
        assert (
            client.post(base + "/v1beta/models/m:generateContent", content=b"[]").status_code == 400
        )

"""The wall-clock deadline over a whole SDK exchange (ADR-0036, slice 4.11), against raw
sockets on the loopback and a name lookup that stalls: the Anthropic and Google adapters run
under the same `exchange.run_exchange` as the OpenAI-compatible one, so a server that drips
its body, drips its headers or floods `102` interim responses, and a resolver that never
answers, are cut at the budget whatever each read waits (the 60 s read timeout never helps)."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Callable, Iterator

import anthropic as vendor_anthropic  # noqa: F401 - imported now, so no test pays for it
import pytest
from google import genai as vendor_genai  # noqa: F401

from intentguard.scoring.llm import anthropic, google, prompt
from intentguard.scoring.llm.exchange import Exchange

BUDGET = 1.5
SLACK = 2.0
SERVED_FOR = 8.0

type Behaviour = Callable[[socket.socket, threading.Event], None]
type Send = Callable[..., Exchange]


class RawServer:
    """One TCP server on the loopback: reads a request, then runs `behaviour`."""

    def __init__(self, behaviour: Behaviour) -> None:
        self.behaviour = behaviour
        self.stop = threading.Event()
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.sock.settimeout(0.2)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while not self.stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except OSError:
                continue
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        with conn:
            conn.settimeout(5)
            data = b""
            try:
                while b"\r\n\r\n" not in data:
                    chunk = conn.recv(65536)
                    if not chunk:
                        return
                    data += chunk
                self.behaviour(conn, self.stop)
            except OSError:
                return

    def close(self) -> None:
        self.stop.set()
        self.sock.close()


@pytest.fixture
def serve() -> Iterator[Callable[[Behaviour], RawServer]]:
    servers: list[RawServer] = []

    def start(behaviour: Behaviour) -> RawServer:
        servers.append(RawServer(behaviour))
        return servers[-1]

    yield start
    for server in servers:
        server.close()


def _until_stopped(conn: socket.socket, stop: threading.Event, data: bytes) -> None:
    started = time.monotonic()
    while not stop.is_set() and time.monotonic() - started < SERVED_FOR:
        time.sleep(0.25)
        conn.sendall(data)


def body_drip(conn: socket.socket, stop: threading.Event) -> None:
    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 60000\r\n\r\n")
    _until_stopped(conn, stop, b"x")


def header_drip(conn: socket.socket, stop: threading.Event) -> None:
    conn.sendall(b"HTTP/1.1 200 OK\r\n")
    _until_stopped(conn, stop, b"X-Pad: 1\r\n")


def interim_flood(conn: socket.socket, stop: threading.Event) -> None:
    _until_stopped(conn, stop, b"HTTP/1.1 102 Processing\r\n\r\n")


def _messages() -> tuple[dict[str, str], ...]:
    return prompt.build(
        prompt.outgoing_text("Customer: send me the details.", region="IN")
    ).messages


def _send(adapter: Send, base_url: str, host_port: str) -> Exchange:
    return adapter(
        base_url=base_url,
        secret="sk-x",
        host_port=host_port,
        model="m",
        messages=_messages(),
        budget=BUDGET,
    )


@pytest.mark.parametrize("adapter", [anthropic.send, google.send], ids=["anthropic", "google"])
@pytest.mark.parametrize("behaviour", [body_drip, header_drip, interim_flood])
def test_a_slow_server_is_cut_at_the_budget(
    serve: Callable[[Behaviour], RawServer], adapter: Send, behaviour: Behaviour
) -> None:
    server = serve(behaviour)
    started = time.monotonic()

    exchange = _send(adapter, f"http://127.0.0.1:{server.port}", f"127.0.0.1:{server.port}")

    took = time.monotonic() - started
    assert exchange.outcome == "timeout"
    assert BUDGET - 0.1 <= took <= BUDGET + SLACK, took


@pytest.mark.parametrize("adapter", [anthropic.send, google.send], ids=["anthropic", "google"])
def test_a_resolver_that_stalls_never_holds_the_caller_past_the_budget(
    monkeypatch: pytest.MonkeyPatch, adapter: Send
) -> None:
    release = threading.Event()
    real = socket.getaddrinfo

    def getaddrinfo(host: object, *args: object, **kwargs: object) -> object:
        name = host.decode() if isinstance(host, bytes) else str(host)
        if name == "dns-stall.test":
            release.wait(30)
            raise socket.gaierror(socket.EAI_NONAME, "stalled")
        return real(host, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    started = time.monotonic()
    try:
        exchange = _send(adapter, "http://dns-stall.test:80", "dns-stall.test:80")
        took = time.monotonic() - started
    finally:
        release.set()

    assert exchange.outcome == "timeout"
    assert BUDGET - 0.1 <= took <= BUDGET + SLACK, took

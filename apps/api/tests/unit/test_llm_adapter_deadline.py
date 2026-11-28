"""The adapter's wall-clock deadline over a whole exchange (ADR-0036), against raw
sockets on the loopback: a server that drips its body, drips its headers, or floods
`102 Processing` interim responses forever is cut at the budget, whatever each read
waits. Each read here comes well within the read timeout, so only the deadline can stop
it. The budget is scaled down to a second and a half.

The deadline holds for the name lookup too: a resolver that stalls keeps its own thread
until it returns, but never the caller, and a call leaves no loop or thread behind."""

from __future__ import annotations

import asyncio
import socket
import threading
import time
from collections.abc import Callable, Iterator

import pytest

from intentguard.scoring.llm import openai_compatible as adapter
from intentguard.scoring.llm import prompt

BUDGET = 1.5
SLACK = 1.5  # scheduling and teardown, never another read timeout (60 s)
SERVED_FOR = 8.0  # each server keeps going long past the budget

type Behaviour = Callable[[socket.socket, threading.Event], None]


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
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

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
        server = RawServer(behaviour)
        servers.append(server)
        return server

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


@pytest.mark.parametrize("behaviour", [body_drip, header_drip, interim_flood])
def test_a_slow_server_is_cut_at_the_budget(
    serve: Callable[[Behaviour], RawServer], behaviour: Behaviour
) -> None:
    server = serve(behaviour)
    built = prompt.build(prompt.outgoing_text("Customer: send me the details.", region="IN"))
    started = time.monotonic()

    exchange = adapter.send(
        base_url=server.url, secret="sk-x", model="m", messages=built.messages, budget=BUDGET
    )

    took = time.monotonic() - started
    assert exchange.outcome == "timeout"
    assert BUDGET - 0.1 <= took <= BUDGET + SLACK, took


def test_a_prompt_server_answers_well_inside_the_budget(
    serve: Callable[[Behaviour], RawServer],
) -> None:
    good = (
        b'{"choices":[{"message":{"content":"{\\"label\\":\\"INTERESTED\\",\\"p_interested\\":0.8,'
        b'\\"p_uncertain\\":0.1,\\"p_disengaged\\":0.1,\\"rationale\\":\\"x\\",\\"quotes\\":[]}"}}]}'
    )

    def answer(conn: socket.socket, stop: threading.Event) -> None:
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(good), good))

    server = serve(answer)
    built = prompt.build(prompt.outgoing_text("Customer: send me the details.", region="IN"))

    exchange = adapter.send(
        base_url=server.url, secret="", model="m", messages=built.messages, budget=BUDGET
    )

    assert exchange.outcome == "ok" and exchange.answer is not None


# ---- the name lookup (ADR-0036, fix round 2) ----------------------------------------------
# `asyncio.run` joins the loop's default executor on exit, resolver thread included, for up
# to five minutes: a lookup that stalled for 12 s returned after 12 s under a 2 s budget.

STALLED = "dns-stall.test"
QUICK = "dns-quick.test"
GOOD = (
    b'{"choices":[{"message":{"content":"{\\"label\\":\\"INTERESTED\\",\\"p_interested\\":0.8,'
    b'\\"p_uncertain\\":0.1,\\"p_disengaged\\":0.1,\\"rationale\\":\\"x\\",\\"quotes\\":[]}"}}]}'
)


def _messages() -> tuple[dict[str, str], ...]:
    return prompt.build(
        prompt.outgoing_text("Customer: send me the details.", region="IN")
    ).messages


def _resolver_threads() -> set[int | None]:
    """The idents of the event loops' default-executor threads (where lookups run)."""
    return {t.ident for t in threading.enumerate() if t.name.startswith("asyncio_")}


def _wait_until(condition: Callable[[], bool], within: float = 5.0) -> bool:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return condition()


def _name(host: object) -> str:
    return host.decode() if isinstance(host, bytes) else str(host)


@pytest.fixture
def resolver(monkeypatch: pytest.MonkeyPatch) -> Iterator[threading.Event]:
    """`socket.getaddrinfo` as the loop's executor calls it: `STALLED` blocks until the
    returned event is set (a safety net frees a failed test's thread), `QUICK` is the
    loopback, every other name goes where it went."""
    release = threading.Event()
    real = socket.getaddrinfo

    def getaddrinfo(host: object, *args: object, **kwargs: object) -> object:
        name = _name(host)
        if name == STALLED:
            release.wait(30)
            raise socket.gaierror(socket.EAI_NONAME, "stalled")
        if name == QUICK:
            return real("127.0.0.1", *args, **kwargs)  # type: ignore[arg-type]
        return real(host, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    yield release
    release.set()


def test_a_lookup_that_stalls_cannot_hold_the_call_past_its_budget(
    resolver: threading.Event,
) -> None:
    before = _resolver_threads()
    started = time.monotonic()

    exchange = adapter.send(
        base_url=f"http://{STALLED}:8080/v1",
        secret="sk-x",
        model="m",
        messages=_messages(),
        budget=BUDGET,
    )

    took = time.monotonic() - started
    assert exchange.outcome == "timeout"
    assert BUDGET - 0.1 <= took <= BUDGET + SLACK, took
    # The lookup is still stalled (the test is not vacuous), in a thread nobody waits for...
    assert _resolver_threads() - before
    resolver.set()
    # ...which ends when the resolver returns, taking nothing with it.
    assert _wait_until(lambda: not _resolver_threads() - before)


def test_the_same_holds_when_the_caller_already_runs_an_event_loop(
    resolver: threading.Event,
) -> None:
    """The helper-thread path: a sync `send` from inside a running loop."""
    before = _resolver_threads()

    async def caller() -> tuple[adapter.Exchange, float]:
        started = time.monotonic()
        exchange = adapter.send(
            base_url=f"http://{STALLED}:8080/v1",
            secret="sk-x",
            model="m",
            messages=_messages(),
            budget=BUDGET,
        )
        return exchange, time.monotonic() - started

    exchange, took = asyncio.run(caller())

    assert exchange.outcome == "timeout"
    assert BUDGET - 0.1 <= took <= BUDGET + SLACK, took
    resolver.set()
    assert _wait_until(lambda: not _resolver_threads() - before)


def test_many_calls_leave_no_loop_or_thread_behind(
    serve: Callable[[Behaviour], RawServer],
    resolver: threading.Event,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each call starts a loop and, through the lookup, a thread of its own: all of them
    are closed and gone once the calls are done, whatever the outcome."""

    def answer(conn: socket.socket, stop: threading.Event) -> None:
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(GOOD), GOOD))

    def refuse(conn: socket.socket, stop: threading.Event) -> None:
        conn.sendall(b"HTTP/1.1 503 Busy\r\nContent-Length: 0\r\n\r\n")

    loops: list[asyncio.AbstractEventLoop] = []
    real_loop = asyncio.SelectorEventLoop

    def recording() -> asyncio.AbstractEventLoop:
        loops.append(real_loop())
        return loops[-1]

    monkeypatch.setattr(asyncio, "SelectorEventLoop", recording)
    before = _resolver_threads()
    outcomes = []
    for n in range(30):
        server = serve(answer if n % 2 else refuse)
        exchange = adapter.send(
            base_url=f"http://{QUICK}:{server.port}/v1",
            secret="sk-x",
            model="m",
            messages=_messages(),
            budget=BUDGET,
        )
        outcomes.append(exchange.outcome)

    assert outcomes == ["error", "ok"] * 15
    assert len(loops) == 30 and all(loop.is_closed() for loop in loops)
    assert _wait_until(lambda: not _resolver_threads() - before)


def test_the_loop_is_the_standard_selector_loop_whatever_the_policy_says(
    monkeypatch: pytest.MonkeyPatch, serve: Callable[[Behaviour], RawServer]
) -> None:
    """Under a global uvloop policy `new_event_loop()` would give a loop that waits for a
    native resolver stall (5 s under a 1 s budget, measured): `send` never asks the policy."""

    def policy_loop() -> asyncio.AbstractEventLoop:
        raise AssertionError("the event loop policy was asked for a loop")

    monkeypatch.setattr(asyncio, "new_event_loop", policy_loop)

    def answer(conn: socket.socket, stop: threading.Event) -> None:
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(GOOD), GOOD))

    exchange = adapter.send(
        base_url=serve(answer).url, secret="sk-x", model="m", messages=_messages(), budget=BUDGET
    )

    assert exchange.outcome == "ok"

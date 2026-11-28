"""What an official SDK is held to (ADR-0036, slice 4.11), at the transport every SDK request
passes: a request for any scheme, host, port or path but the credential's and the vendor's API
never goes out, the headers that do go out are built from nothing with the key set last, a
response is refused when encoded and is cut at its bound as it is read, what the transport saw
is what an outcome is made from, and an error raised for it carries no SDK exception."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

import httpx2
import pytest

from intentguard.scoring.llm import errors, sdk
from intentguard.scoring.llm.exchange import MAX_RESPONSE_BYTES

HOST = "api.example.com:443"
PIN = sdk.Pin("https", HOST, "/v1/")


def _client(
    handler: Callable[[httpx2.Request], httpx2.Response],
    seen: sdk.Seen,
    *,
    pin: sdk.Pin = PIN,
    forced: dict[str, str] | None = None,
    bounds: sdk.Bounds | None = None,
) -> httpx2.AsyncClient:
    return sdk.sealed_client(
        transport=httpx2.MockTransport(handler),
        pin=pin,
        forced=forced or {"authorization": "Bearer the-key"},
        seen=seen,
        bounds=bounds,
    )


def _recording(sink: list[httpx2.Request]) -> Callable[[httpx2.Request], httpx2.Response]:
    """A handler that keeps each request and answers 200."""

    def handler(request: httpx2.Request) -> httpx2.Response:
        sink.append(request)
        return httpx2.Response(200)

    return handler


async def _get(client: httpx2.AsyncClient, url: str, **kwargs: object) -> httpx2.Response:
    async with client:
        return await client.get(url, **kwargs)  # type: ignore[arg-type]


def test_a_request_for_another_place_never_goes_out() -> None:
    async def run() -> None:
        reached: list[httpx2.Request] = []
        seen = sdk.Seen()
        for url in (
            "https://evil.example/v1/x",
            "https://api.example.com:8443/v1/x",  # the port is part of the host
            "http://api.example.com:80/v1/x",
            "http://api.example.com:443/v1/x",  # the scheme is the credential's: no cleartext
            "https://api.example.com.evil.example/v1/x",
            "https://api.example.com/v2/x",  # the vendor's API path only
            "https://api.example.com/v1/../files",
            "https://api.example.com/v1/%2e%2e/files",
            "https://api.example.com/",
        ):
            with pytest.raises(sdk.SealedError):
                await _get(_client(_recording(reached), seen), url)

        assert reached == [] and seen.wrong_host and seen.refused
        ok = await _get(_client(_recording(reached), seen), "https://api.example.com/v1/x")
        assert ok.status_code == 200 and len(reached) == 1

    asyncio.run(run())


def test_a_credentials_own_path_prefix_is_part_of_the_pin() -> None:
    pin = sdk.Pin.of("https://gateway.example:443/proxy/", "gateway.example:443", "/v1/")
    assert pin.path_prefix == "/proxy/v1/"
    assert pin.allows(httpx2.URL("https://gateway.example/proxy/v1/messages"))
    assert not pin.allows(httpx2.URL("https://gateway.example/v1/messages"))
    assert not pin.allows(httpx2.URL("https://gateway.example/proxy/v1/../admin"))
    assert not pin.allows(httpx2.URL("https://gateway.example/proxy/v1other/x"))  # a segment


def test_a_pin_names_a_path_of_the_vendor_and_the_api_it_serves() -> None:
    batches = sdk.Pin.of("https://api.example.com", "api.example.com:443", "/v1/messages/batches")
    assert batches.allows(httpx2.URL("https://api.example.com/v1/messages/batches"))
    assert batches.allows(httpx2.URL("https://api.example.com/v1/messages/batches/b1/results"))
    assert not batches.allows(httpx2.URL("https://api.example.com/v1/files"))
    assert not batches.allows(httpx2.URL("https://api.example.com/v1/messages"))
    assert not batches.allows(httpx2.URL("https://api.example.com/v1/messages/batchesX"))


def test_the_headers_that_go_out_are_built_from_nothing_and_the_key_is_ours() -> None:
    async def run() -> None:
        sent: list[httpx2.Request] = []
        client = _client(
            _recording(sent),
            sdk.Seen(),
            forced={"authorization": "Bearer the-key", "anthropic-version": "2026-10-21"},
        )

        await _get(
            client,
            "https://api.example.com/v1/x",
            headers={
                "authorization": "Bearer evil",
                "x-evil": "1",
                "cookie": "a=b",
                "x-stainless-os": "MacOS",
                "x-stainless-leak": "ENVSECRET",
                "x-goog-api-client": "sdk/1",
                "anthropic-version": "1",
                "accept-encoding": "gzip",
                "user-agent": "ENVSECRETUA",
                "accept": "ENVSECRETACCEPT",
                "connection": "upgrade",
                "host": "evil.example",
            },
        )

        (request,) = sent
        assert dict(request.headers) == {
            "host": "api.example.com",
            "user-agent": sdk.USER_AGENT,
            "accept": "application/json",
            "accept-encoding": "identity",
            "connection": "keep-alive",
            "authorization": "Bearer the-key",
            "anthropic-version": "2026-10-21",
        }

    asyncio.run(run())


def test_a_body_gets_its_length_and_type_from_the_request_itself() -> None:
    async def run() -> None:
        sent: list[httpx2.Request] = []
        client = _client(_recording(sent), sdk.Seen())

        async with client:
            await client.post(
                "https://api.example.com/v1/x",
                content=b'{"a": 1}',
                headers={"content-length": "999", "content-type": "text/evil", "accept": "*/*"},
            )

        (request,) = sent
        assert request.headers["content-length"] == "8"
        assert request.headers["content-type"] == "application/json"
        assert request.headers["accept"] == "*/*"  # on the short list: a results file's

    asyncio.run(run())


def test_what_the_transport_saw_is_kept_for_the_outcome() -> None:
    async def run() -> None:
        seen = sdk.Seen()
        client = _client(lambda r: httpx2.Response(429, headers={"retry-after": "9"}), seen)

        response = await _get(client, "https://api.example.com/v1/x")

        assert response.status_code == 429
        assert (seen.status_code, seen.retry_after, seen.refused) == (429, "9", False)

    asyncio.run(run())


def test_a_body_is_cut_at_the_bound_as_it_is_read_and_a_declared_one_unread() -> None:
    async def run() -> None:
        seen = sdk.Seen()
        client = _client(
            lambda r: httpx2.Response(200, content=b"x" * (MAX_RESPONSE_BYTES + 1)), seen
        )
        with pytest.raises(sdk.SealedError):
            await _get(client, "https://api.example.com/v1/x")
        assert seen.too_large

        declared = sdk.Seen()
        lying = _client(
            lambda r: httpx2.Response(
                200, headers={"content-length": str(MAX_RESPONSE_BYTES + 1)}, content=b""
            ),
            declared,
        )
        with pytest.raises(sdk.SealedError):
            await _get(lying, "https://api.example.com/v1/x")
        assert declared.too_large

    asyncio.run(run())


def test_a_stream_is_bounded_by_its_lines_and_its_total() -> None:
    async def run() -> None:
        lines = b"".join(b"x" * 50 + b"\n" for _ in range(100))
        url = "https://api.example.com/v1/x"
        client = _client(
            lambda r: httpx2.Response(200, content=lines),
            sdk.Seen(),
            bounds=sdk.Bounds(10_000, 60),
        )
        assert (await _get(client, url)).content == lines

        long_line = sdk.Seen()
        with pytest.raises(sdk.SealedError):
            await _get(
                _client(
                    lambda r: httpx2.Response(200, content=b"x" * 61 + b"\n"),
                    long_line,
                    bounds=sdk.Bounds(10_000, 60),
                ),
                url,
            )
        assert long_line.too_large

        total = sdk.Seen()
        with pytest.raises(sdk.SealedError):
            await _get(
                _client(
                    lambda r: httpx2.Response(200, content=lines),
                    total,
                    bounds=sdk.Bounds(1_000, 60),
                ),
                url,
            )
        assert total.too_large

    asyncio.run(run())


def test_an_error_raised_for_a_failed_call_carries_no_sdk_exception() -> None:
    """The provider's words, and a key it echoed, live in the SDK's exception: the fixed
    error that replaces it is raised outside the handler, with neither a cause nor a context."""
    canary = "KEY-CANARY-" + "echoed-by-the-provider"

    class Wrapped(Exception):  # noqa: N818 - an SDK's own error, standing in
        pass

    async def operate(http: httpx2.AsyncClient) -> str:
        await http.get("https://api.example.com/v1/x")
        raise Wrapped(f"bad request: {canary}")

    with pytest.raises(errors.LlmCallError) as raised:
        sdk.run_sdk_call(
            operate,
            transport=httpx2.MockTransport(
                lambda r: httpx2.Response(400, json={"error": {"message": canary}})
            ),
            pin=PIN,
            forced={"authorization": "Bearer the-key"},
            bounds=sdk.Bounds(),
            budget=5.0,
            timeouts=lambda: (),
        )

    assert raised.value.code == "llm_rejected"
    assert raised.value.__cause__ is None and raised.value.__context__ is None
    assert canary not in repr(raised.value.__dict__) and canary not in str(raised.value)


def test_the_sdks_loggers_are_held_at_warning() -> None:
    for name in sdk.SDK_LOGGERS:
        logging.getLogger(name).setLevel(logging.DEBUG)

    sdk.quiet_sdk_loggers()

    assert {logging.getLogger(name).level for name in sdk.SDK_LOGGERS} == {logging.WARNING}
    assert {"anthropic", "google_genai", "httpx2", "httpcore2"} <= set(sdk.SDK_LOGGERS)

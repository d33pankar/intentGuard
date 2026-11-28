"""Where an LLM scorer may send text (ADR-0036): the operator's allowlist, the scheme and
the port, and URLs with user info, queries, fragments and odd encodings, which are
refused whatever they hold."""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from intentguard.domain.egress import (
    EgressRefusedError,
    is_allowed,
    normalized_host_port,
    parse_allowlist,
    parse_endpoint,
)

ALLOWED = parse_allowlist(
    ["api.openai.com:443", "http://llm-stub:8090", "127.0.0.1:11434", "bücher.example:8443"]
)


def _code(url: str) -> str:
    with pytest.raises(EgressRefusedError) as refused:
        parse_endpoint(url, ALLOWED)
    return refused.value.code


def test_an_allowlisted_https_endpoint_is_rebuilt_from_its_parts() -> None:
    endpoint = parse_endpoint("HTTPS://API.OpenAI.com/v1/", ALLOWED)

    assert endpoint.base_url == "https://api.openai.com:443/v1"
    assert endpoint.host_port == "api.openai.com:443"


def test_the_port_is_explicit_or_the_schemes_default() -> None:
    assert parse_endpoint("https://api.openai.com:443/v1", ALLOWED).port == 443
    assert parse_endpoint("http://llm-stub:8090/v1", ALLOWED).base_url == (
        "http://llm-stub:8090/v1"
    )
    assert _code("https://api.openai.com:8443/v1") == "host_not_allowed"
    assert _code("http://llm-stub/v1") == "host_not_allowed"  # port 80 is not listed


def test_plain_http_only_where_the_operator_wrote_http() -> None:
    assert _code("http://api.openai.com:443/v1") == "scheme_not_allowed"
    assert _code("http://127.0.0.1:11434/v1") == "scheme_not_allowed"
    assert parse_endpoint("https://127.0.0.1:11434/v1", ALLOWED).scheme == "https"
    assert parse_endpoint("http://llm-stub:8090", ALLOWED).scheme == "http"


@pytest.mark.parametrize(
    "url",
    [
        "ftp://api.openai.com/v1",
        "file:///etc/passwd",
        "gopher://api.openai.com:443/",
        "api.openai.com/v1",
        "//api.openai.com/v1",
    ],
)
def test_only_http_and_https(url: str) -> None:
    assert _code(url) == "scheme_not_allowed"


@pytest.mark.parametrize(
    ("url", "code"),
    [
        ("https://user:pass@api.openai.com/v1", "url_has_user_info"),
        ("https://key@api.openai.com/v1", "url_has_user_info"),
        ("https://api.openai.com@evil.example/v1", "url_has_user_info"),
        ("https://api.openai.com/v1?api_key=sk-1", "url_has_query"),
        ("https://api.openai.com/v1#frag", "url_has_query"),
        ("https://api.openai.com/v1/../admin", "path_invalid"),
        ("https://api.openai.com/./v1", "path_invalid"),
        ("https://api.openai.com/v1%2F..%2Fadmin", "path_invalid"),
        ("https://api%2eopenai.com/v1", "url_invalid"),
        ("https://api.openai.com\\@evil.example/", "url_invalid"),
        ("https://api.openai.com /v1", "url_invalid"),
        ("https://api.openai.com:0/v1", "url_invalid"),
        ("https://api.openai.com:99999/v1", "url_invalid"),
        ("https://api.openai.com:44a/v1", "url_invalid"),
        ("https://[::1/v1", "url_invalid"),
        ("https://exa_mple.com/v1", "url_invalid"),
        ("https://-bad.example/v1", "url_invalid"),
        ("https://169.254.169.254/latest", "host_not_allowed"),
        ("https://localhost:5432/", "host_not_allowed"),
        ("https://db:5432/", "host_not_allowed"),
        ("https://999.1.1.1/v1", "url_invalid"),
    ],
)
def test_odd_urls_are_refused(url: str, code: str) -> None:
    assert _code(url) == code


def test_a_unicode_host_is_compared_as_its_idna_name() -> None:
    endpoint = parse_endpoint("https://BÜCHER.example:8443/v1", ALLOWED)

    assert endpoint.host == "xn--bcher-kva.example"
    assert parse_endpoint("https://xn--bcher-kva.example:8443/v1", ALLOWED) == endpoint
    assert "xn--bcher-kva.example:8443" in ALLOWED


def test_a_refusal_never_repeats_the_url() -> None:
    url = "https://sk-secret-in-url@api.openai.com/v1"
    with pytest.raises(EgressRefusedError) as refused:
        parse_endpoint(url, ALLOWED)

    assert "sk-secret" not in str(refused.value) and "api.openai.com" not in str(refused.value)


def test_the_allowlist_is_still_checked_before_a_call() -> None:
    endpoint = parse_endpoint("http://llm-stub:8090/v1", ALLOWED)

    assert is_allowed(endpoint, ALLOWED)
    assert not is_allowed(endpoint, parse_allowlist(["api.openai.com:443"]))
    assert not is_allowed(endpoint, parse_allowlist(["llm-stub:8090"]))  # https only now


@pytest.mark.parametrize("entry", ["api.openai.com", "https://api.openai.com:443", "a b:1"])
def test_a_malformed_allowlist_entry_stops_the_process(entry: str) -> None:
    with pytest.raises(EgressRefusedError):
        parse_allowlist([entry])


def test_a_consents_host_reads_as_the_allowlist_does() -> None:
    assert normalized_host_port(" API.OpenAI.com:443 ") == "api.openai.com:443"
    assert normalized_host_port("[::1]:11434") == "[::1]:11434"
    with pytest.raises(EgressRefusedError):
        normalized_host_port("https://api.openai.com:443")


@settings(max_examples=300, deadline=None)
@given(
    user=st.text(min_size=1, max_size=20),
    host=st.sampled_from(["api.openai.com", "llm-stub:8090", "127.0.0.1:11434"]),
)
def test_any_user_info_is_refused(user: str, host: str) -> None:
    url = f"https://{user}@{host}/v1"
    with pytest.raises(EgressRefusedError):
        parse_endpoint(url, ALLOWED)


@settings(max_examples=300, deadline=None)
@given(tail=st.text(max_size=30), separator=st.sampled_from(["?", "#", "?#", "#?"]))
def test_any_query_or_fragment_is_refused(tail: str, separator: str) -> None:
    with pytest.raises(EgressRefusedError):
        parse_endpoint(f"https://api.openai.com/v1{separator}{tail}", ALLOWED)


@settings(max_examples=500, deadline=None)
@given(url=st.text(max_size=80))
def test_whatever_is_typed_either_meets_every_rule_or_is_refused(url: str) -> None:
    """Any string: refused with a code, or an allowlisted endpoint rebuilt from parts
    that are plain ASCII, with no user info, query, fragment or percent-encoding."""
    try:
        endpoint = parse_endpoint(url, ALLOWED)
    except EgressRefusedError as exc:
        assert exc.code
        return
    rebuilt = endpoint.base_url
    assert endpoint.host_port in ALLOWED
    assert rebuilt.isascii()
    assert not any(mark in rebuilt.split("://", 1)[1] for mark in ("@", "?", "#", "%", "\\"))
    assert parse_endpoint(rebuilt, ALLOWED) == endpoint


@settings(max_examples=300, deadline=None)
@given(
    prefix=st.sampled_from(["https://api.openai.com", "http://llm-stub:8090"]),
    path=st.text(alphabet=st.sampled_from(list("abc/.%2F-_~ \t\n\x00é")), min_size=0, max_size=20),
)
def test_odd_encodings_in_the_path_never_change_where_it_goes(prefix: str, path: str) -> None:
    try:
        endpoint = parse_endpoint(prefix + "/" + path, ALLOWED)
    except EgressRefusedError:
        return
    assert endpoint.host_port in {"api.openai.com:443", "llm-stub:8090"}
    assert ".." not in endpoint.path.split("/") and "%" not in endpoint.path

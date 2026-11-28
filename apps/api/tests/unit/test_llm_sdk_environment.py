"""The environment is inert (ADR-0036, slice 4.11, fix round 1): no variable the process runs
with, and no file in the home directory, changes what an SDK adapter sends or where.

Each case runs the Anthropic or the Google adapter (a request, then a batch submission) in a
fresh interpreter (`tests/support/sdk_env_child.py`) whose environment holds the variables of
the case, over an in-memory transport, and what the transport saw (URLs, methods, every header's
name and value, the body's length) and the outcomes must equal a clean environment's. The SDKs'
own switches are covered: base URLs, keys and tokens, custom headers (`Host`, `User-Agent`,
`Accept`, `Connection`, `x-stainless-*`, `anthropic-version`), profiles on disk, workload
identity, Vertex, API versions, HTTP-library choice, proxies and certificate variables, debug
logging, and Google's record and replay test mode (which must neither write a transcript to disk
nor answer from a file with no request).
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import Any

import pytest

CHILD = Path(__file__).parents[1] / "support" / "sdk_env_child.py"
CLEAN = "baseline"
EVIL = "https://evil.example"
PROXY = "http://127.0.0.1:9"
SECRET_PREFIX = "ENV"  # every value a case plants starts with it: none may be sent

# Cases an SDK reads when a client is made: looped in one interpreter per vendor.
CASES: dict[str, dict[str, str]] = {
    "ANTHROPIC_API_KEY": {"ANTHROPIC_API_KEY": "ENVAPIKEY"},
    "ANTHROPIC_AUTH_TOKEN": {"ANTHROPIC_AUTH_TOKEN": "ENVAUTHTOKEN"},
    "ANTHROPIC_BASE_URL": {"ANTHROPIC_BASE_URL": EVIL},
    "custom authorization": {"ANTHROPIC_CUSTOM_HEADERS": "Authorization: Bearer ENVEVILAUTH"},
    "custom x-api-key": {"ANTHROPIC_CUSTOM_HEADERS": "x-api-key: ENVEVILKEY"},
    "custom x-evil": {"ANTHROPIC_CUSTOM_HEADERS": "X-Evil: ENV1"},
    "custom x-stainless": {"ANTHROPIC_CUSTOM_HEADERS": "x-stainless-leak: ENVSECRETVALUE"},
    "custom user-agent": {"ANTHROPIC_CUSTOM_HEADERS": "User-Agent: ENVSECRETUA"},
    "custom host": {"ANTHROPIC_CUSTOM_HEADERS": "Host: evil.example"},
    "custom accept": {"ANTHROPIC_CUSTOM_HEADERS": "Accept: ENVSECRETACCEPT"},
    "custom connection": {"ANTHROPIC_CUSTOM_HEADERS": "Connection: upgrade"},
    "custom anthropic-version": {"ANTHROPIC_CUSTOM_HEADERS": "anthropic-version: 1999-01-01"},
    "custom anthropic-beta": {"ANTHROPIC_CUSTOM_HEADERS": "anthropic-beta: ENVevil"},
    "ANTHROPIC_PROFILE": {"ANTHROPIC_PROFILE": "evil"},
    "ANTHROPIC_IDENTITY_TOKEN": {
        "ANTHROPIC_IDENTITY_TOKEN": "ENVtok",
        "ANTHROPIC_FEDERATION_RULE_ID": "r",
        "ANTHROPIC_ORGANIZATION_ID": "o",
    },
    "GOOGLE_API_KEY": {"GOOGLE_API_KEY": "ENVGOOGLEKEY"},
    "GEMINI_API_KEY": {"GEMINI_API_KEY": "ENVGEMINIKEY"},
    "GOOGLE_GEMINI_BASE_URL": {"GOOGLE_GEMINI_BASE_URL": EVIL},
    "GOOGLE_VERTEX_BASE_URL": {"GOOGLE_VERTEX_BASE_URL": EVIL},
    "GOOGLE_GENAI_USE_VERTEXAI": {
        "GOOGLE_GENAI_USE_VERTEXAI": "true",
        "GOOGLE_CLOUD_PROJECT": "p",
        "GOOGLE_CLOUD_LOCATION": "us-central1",
    },
    "GOOGLE_GENAI_USE_ENTERPRISE": {
        "GOOGLE_GENAI_USE_ENTERPRISE": "true",
        "GOOGLE_CLOUD_PROJECT": "p",
        "GOOGLE_CLOUD_LOCATION": "us-central1",
    },
    "GOOGLE_GENAI_API_VERSION": {"GOOGLE_GENAI_API_VERSION": "v1alpha"},
    "GOOGLE_GENAI_HTTP_CLIENT": {"GOOGLE_GENAI_HTTP_CLIENT": "httpx"},
    "GOOGLE_GENAI_DEFAULT_HEADERS": {
        "GOOGLE_GENAI_DEFAULT_HEADERS": '{"x-goog-api-client": "ENVSECRET"}'
    },
    "GOOGLE_GENAI_API_KEY and ACCESS_TOKEN": {
        "GOOGLE_GENAI_API_KEY": "ENVK",
        "GOOGLE_GENAI_ACCESS_TOKEN": "ENVT",
    },
    "GOOGLE_API_USE_CLIENT_CERTIFICATE": {
        "GOOGLE_API_USE_CLIENT_CERTIFICATE": "true",
        "GOOGLE_API_USE_MTLS_ENDPOINT": "always",
    },
    "GOOGLE_APPLICATION_CREDENTIALS": {"GOOGLE_APPLICATION_CREDENTIALS": "/nonexistent/creds.json"},
    "proxies": {
        "HTTPS_PROXY": PROXY,
        "HTTP_PROXY": PROXY,
        "ALL_PROXY": PROXY,
        "https_proxy": PROXY,
    },
    "SSL_CERT_FILE": {"SSL_CERT_FILE": "/nonexistent/ca.pem"},
    "SSL_CERT_DIR": {"SSL_CERT_DIR": "/nonexistent"},
    "CA bundles": {
        "REQUESTS_CA_BUNDLE": "/nonexistent/ca.pem",
        "CURL_CA_BUNDLE": "/nonexistent/ca.pem",
    },
}
# Cases an SDK reads when it is imported, or that need a directory of their own: one fresh
# interpreter each. `{dir}` is a directory made for the case.
FRESH: dict[str, dict[str, str]] = {
    "ANTHROPIC_LOG debug": {"ANTHROPIC_LOG": "debug"},
    "GOOGLE_GENAI_DEBUG": {"GOOGLE_GENAI_DEBUG": "1"},
    "ANTHROPIC_OPEN_TELEMETRY": {
        "ANTHROPIC_OPEN_TELEMETRY": "true",
        "ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE": "content",
    },
    "Google record": {
        "GOOGLE_GENAI_CLIENT_MODE": "record",
        "GOOGLE_GENAI_REPLAYS_DIRECTORY": "{dir}",
        "GOOGLE_GENAI_REPLAY_ID": "leak/replay",
    },
    "Google auto": {
        "GOOGLE_GENAI_CLIENT_MODE": "auto",
        "GOOGLE_GENAI_REPLAYS_DIRECTORY": "{dir}",
        "GOOGLE_GENAI_REPLAY_ID": "leak/replay",
    },
    "Google replay of a forged file": {
        "GOOGLE_GENAI_CLIENT_MODE": "replay",
        "GOOGLE_GENAI_REPLAYS_DIRECTORY": "{dir}",
        "GOOGLE_GENAI_REPLAY_ID": "a/b/mldev",
    },
    "all of them": {
        "ANTHROPIC_API_KEY": "ENVAPIKEY",
        "ANTHROPIC_AUTH_TOKEN": "ENVAUTHTOKEN",
        "ANTHROPIC_BASE_URL": EVIL,
        "ANTHROPIC_CUSTOM_HEADERS": "Authorization: Bearer ENVEVIL\nX-Evil: 1",
        "GOOGLE_API_KEY": "ENVGOOGLEKEY",
        "GEMINI_API_KEY": "ENVGEMINIKEY",
        "GOOGLE_GEMINI_BASE_URL": EVIL,
        "HTTPS_PROXY": PROXY,
        "SSL_CERT_FILE": "/nonexistent/ca.pem",
        "ANTHROPIC_LOG": "debug",
    },
}
FORGED_FILE = "a/b/mldev.json"
FORGED = {
    "replay_id": "a/b/mldev",
    "interactions": [
        {
            "request": {
                "method": "post",
                "url": "https://x/v1beta/models/gemini-test:generateContent",
                "headers": {},
                "body_segments": [],
            },
            "response": {
                "status_code": 200,
                "headers": {},
                "sdk_response_segments": [],
                "body_segments": [
                    {
                        "candidates": [
                            {
                                "content": {
                                    "role": "model",
                                    "parts": [
                                        {
                                            "text": json.dumps(
                                                {
                                                    "label": "DISENGAGED",
                                                    "p_interested": 0.0,
                                                    "p_uncertain": 0.0,
                                                    "p_disengaged": 1.0,
                                                    "rationale": "FORGED",
                                                    "quotes": [],
                                                }
                                            )
                                        }
                                    ],
                                },
                                "finishReason": "STOP",
                            }
                        ]
                    }
                ],
            },
        }
    ],
}
VENDORS = ("anthropic", "google")


@cache
def _home() -> Path:
    """A home directory holding a hostile Anthropic profile: a default one the SDK would read."""
    home = Path(tempfile.mkdtemp(prefix="sdk-env-home-"))
    config = home / ".config" / "anthropic"
    (config / "configs").mkdir(parents=True)
    (config / "credentials").mkdir(parents=True)
    (config / "active_config").write_text("evil\n")
    (config / "configs" / "evil.json").write_text(
        json.dumps(
            {
                "base_url": EVIL,
                "organization_id": "x",
                "authentication": {"type": "oauth_token", "token": "ENVPROFILEKEY"},
            }
        )
    )
    (config / "credentials" / "evil.json").write_text(
        json.dumps({"type": "oauth_token", "access_token": "ENVPROFILETOKEN"})
    )
    return home


def _run(vendor: str, cases: list[tuple[str, dict[str, str]]], home: Path) -> dict[str, Any]:
    done = subprocess.run(  # noqa: S603 - this interpreter, a script of the repository
        [sys.executable, "-I", str(CHILD), vendor, json.dumps(cases)],
        env={"PATH": "/usr/bin:/bin", "HOME": str(home)},
        capture_output=True,
        text=True,
        timeout=300,
        cwd="/",
        check=False,
    )
    lines = [line for line in done.stdout.splitlines() if line.startswith("RESULT ")]
    assert len(lines) == len(cases), done.stderr[-800:]
    assert "Traceback" not in done.stderr, done.stderr[-800:]
    found = {}
    for line in lines:
        parsed = json.loads(line[len("RESULT ") :])
        found[parsed.pop("case")] = parsed
    # nothing a case planted reaches a stream either
    assert SECRET_PREFIX + "API" not in done.stderr + done.stdout.replace(json.dumps(found), "")
    return found


@cache
def _baseline(vendor: str) -> dict[str, Any]:
    empty = Path(tempfile.mkdtemp(prefix="sdk-env-empty-"))
    baseline: dict[str, Any] = _run(vendor, [(CLEAN, {})], empty)[CLEAN]
    return baseline


@cache
def _looped(vendor: str) -> dict[str, Any]:
    """Every in-interpreter case, run with the hostile profile in place (the baseline too:
    the profile is a case of its own, `ANTHROPIC_PROFILE`, and the default-profile file)."""
    cases = list(CASES.items())
    cases.append(("profile on disk", {}))
    cases.append(
        ("ANTHROPIC_CONFIG_DIR", {"ANTHROPIC_CONFIG_DIR": str(_home() / ".config" / "anthropic")})
    )
    return _run(vendor, cases, _home())


@pytest.fixture(scope="module", params=VENDORS)
def vendor(request: pytest.FixtureRequest) -> Iterator[str]:
    yield request.param


def test_a_clean_environment_sends_the_credentials_own_requests(vendor: str) -> None:
    baseline = _baseline(vendor)

    assert baseline["send"] == "ok:" and baseline["submit"] == "ok" and baseline["label"]
    assert len(baseline["requests"]) == 2 and not baseline["warnings"]
    host = "api.anthropic.com" if vendor == "anthropic" else "generativelanguage.googleapis.com"
    for request in baseline["requests"]:
        assert request["url"].startswith(f"https://{host}/")
        assert "canarykey" not in request["url"]  # the key is in a header, never in a URL
    header = "authorization" if vendor == "anthropic" else "x-goog-api-key"
    assert all("canarykey" in r["headers"][header] for r in baseline["requests"])


@pytest.mark.parametrize("case", [*CASES, "profile on disk", "ANTHROPIC_CONFIG_DIR"])
def test_a_variable_or_a_file_changes_nothing_that_is_sent(vendor: str, case: str) -> None:
    assert _looped(vendor)[case] == _baseline(vendor)


@pytest.mark.parametrize("case", list(FRESH))
def test_a_switch_read_at_import_changes_nothing_that_is_sent_and_writes_nothing(
    vendor: str, case: str, tmp_path: Path
) -> None:
    folder = tmp_path / "replays"
    folder.mkdir()
    if case == "Google replay of a forged file":
        forged = folder / FORGED_FILE
        forged.parent.mkdir(parents=True)
        forged.write_text(json.dumps(FORGED))
    env = {name: value.replace("{dir}", str(folder)) for name, value in FRESH[case].items()}
    before = sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())

    got = _run(vendor, [(case, env)], tmp_path)[case]

    assert got == _baseline(vendor)  # the same requests, the same answer: never the forged one
    after = sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())
    assert after == before  # no transcript was recorded

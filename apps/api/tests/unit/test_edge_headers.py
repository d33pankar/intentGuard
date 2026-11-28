"""The security headers Caddy writes are the ones Django sends (slice 5.4).

Caddy sets them on every answer so that the web app's pages carry them
(`infra/docker/Caddyfile`), and in doing so writes over what the API said. From then on a
changed Django setting would change nothing a browser sees. So the Caddyfile is read here and
held to what Django sends under production settings, asked in a fresh interpreter as a
deployment starts it, once as plain http and once as https: change one, and this says to
change the other.

What Caddy does with these lines (deferred, HSTS only on a proxy's word, framing left to the
upstream) is asserted on its adapted configuration in CI's `docker` job, and against a
running stack by `infra/edge_check.py`.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from functools import cache
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[2]
CADDYFILE = API_DIR.parents[1] / "infra" / "docker" / "Caddyfile"
# `>Name value` (set when the answer is written), `?Name value` (only where the upstream set
# none) and `-Name` (removed), alone on a line or after `header` and a matcher.
OPERATION = re.compile(
    r"^(?:header\s+)?(?:@\w+\s+)?(?P<how>[>?-])(?P<name>[A-Za-z][A-Za-z-]*)(?:\s+(?P<value>.+))?$"
)
# Every variable the settings read here is given, so the developer's own .env decides nothing
# (the Compose file's values for a laptop, as in test_production_settings.py).
ENVIRONMENT = {
    "DJANGO_SECRET_KEY": "compose-only-secret-key-change-me-0123456789abcdef",
    "DJANGO_ALLOWED_HOSTS": "localhost,127.0.0.1,api,caddy",
    "FRONTEND_URL": "http://localhost:8080",
    "CSRF_TRUSTED_ORIGINS": "http://localhost:8080",
    "ALLOW_INSECURE_COOKIES": "true",
    "TRUSTED_CLIENT_IP_HEADER": "X-Real-IP",
    "DATABASE_URL": "postgresql://intentguard_app:intentguard_app@db:5432/intentguard",
    "DATABASE_ROLE": "runtime",
    "EMAIL_HOST": "mailpit",
    "CREDENTIALS_KEYS": "",
    "LOG_FORMAT": "json",
    "LOG_LEVEL": "ERROR",
    "OTEL_ENABLED": "false",
    "OBJECT_STORAGE": "filesystem",
    "DJANGO_SETTINGS_MODULE": "intentguard.config.settings.prod",
}
# One request each way to an endpoint that reads no database, as the proxy passes it on.
PROBE = """
import json, warnings
warnings.simplefilter("ignore")
import django
django.setup()
from django.test import Client
sent = {}
for scheme in ("http", "https"):
    response = Client(SERVER_NAME="localhost").get(
        "/api/v1/health", headers={"X-Forwarded-Proto": scheme}
    )
    assert response.status_code == 200, response.status_code
    sent[scheme] = dict(response.headers.items())
print("HEADERS " + json.dumps(sent))
"""


def caddy() -> dict[str, tuple[str, str]]:
    """Each response header the Caddyfile touches: how, and the value it writes."""
    operations = {}
    for raw in CADDYFILE.read_text().splitlines():
        line = raw.strip()
        if (found := OPERATION.match(line)) and not line.startswith("#"):
            value = (found["value"] or "").strip()
            operations[found["name"]] = (found["how"], value.strip('"'))
    return operations


@cache
def django_sends() -> dict[str, dict[str, str]]:
    done = subprocess.run(  # noqa: S603 - this interpreter, a fixed script
        [sys.executable, "-c", PROBE],
        env={"PATH": os.environ.get("PATH", ""), **ENVIRONMENT},
        cwd=API_DIR,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    line = next(line for line in done.stdout.splitlines() if line.startswith("HEADERS "))
    sent: dict[str, dict[str, str]] = json.loads(line.removeprefix("HEADERS "))
    return sent


def test_the_caddyfile_touches_exactly_these_headers() -> None:
    assert {name: how for name, (how, _) in caddy().items()} == {
        "X-Content-Type-Options": ">",
        "Referrer-Policy": ">",
        "Cross-Origin-Opener-Policy": ">",
        "Permissions-Policy": ">",
        "Strict-Transport-Security": ">",
        "X-Frame-Options": "?",
        "Server": "-",
        "X-Powered-By": "-",
    }


def test_what_caddy_writes_over_an_api_answer_is_what_django_sent() -> None:
    sent = django_sends()
    for name in ("X-Content-Type-Options", "Referrer-Policy", "Cross-Origin-Opener-Policy"):
        how, value = caddy()[name]
        assert how == ">", name
        assert value == sent["http"][name] == sent["https"][name], name


def test_strict_transport_security_is_production_settings_own_and_only_over_https() -> None:
    sent = django_sends()
    assert "Strict-Transport-Security" not in sent["http"]
    assert caddy()["Strict-Transport-Security"] == (">", sent["https"]["Strict-Transport-Security"])
    assert sent["https"]["Strict-Transport-Security"] == "max-age=2592000; includeSubDomains"


def test_framing_is_django_s_answer_where_it_gave_one_and_its_default_elsewhere() -> None:
    """`?`, never `>`: the admin frames two of its own views (tests/api/test_admin_frames.py),
    and a value written over the upstream's would empty those dialogs."""
    sent = django_sends()
    assert caddy()["X-Frame-Options"] == ("?", sent["http"]["X-Frame-Options"])
    assert sent["http"]["X-Frame-Options"] == "DENY"


def test_no_page_of_ours_is_given_a_device() -> None:
    how, value = caddy()["Permissions-Policy"]
    features = dict(part.strip().split("=") for part in value.split(","))
    assert how == ">"
    assert set(features.values()) == {"()"}  # each for no origin at all
    assert {"camera", "microphone", "geolocation", "payment", "usb"} <= set(features)

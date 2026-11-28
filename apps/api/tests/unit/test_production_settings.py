"""`config/settings/prod.py`, imported as a deployment imports it: in a fresh interpreter with
nothing but its environment (ADR-0040).

The Compose file falls back to dev-only values for everything, so that a laptop runs it with
no configuration. On a server that is the danger: Coolify fills each variable in with that
default, and a deployment whose owner set only its address would run with a secret key and
database passwords that are in the repository. The rules are `Env.public_deployment_problems`
(tests/unit/test_env.py); here, that production settings apply them and stop the process.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[2]
OWN_KEY = "k" * 25 + "0123456789abcdefghijklmnopqrstuvwxyz"
# Every variable the settings read here is given, so the developer's own .env decides nothing.
LAPTOP = {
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
    "OTEL_ENABLED": "false",
}
SERVER = {
    **LAPTOP,
    "DJANGO_SECRET_KEY": OWN_KEY,
    "FRONTEND_URL": "https://intentguard.example.org",
    "CSRF_TRUSTED_ORIGINS": "https://intentguard.example.org",
    "ALLOW_INSECURE_COOKIES": "false",
    "DATABASE_URL": "postgresql://intentguard_app:4f9a1c7e2b@db:5432/intentguard",
}
PROBE = (
    "import intentguard.config.settings.prod as s;"
    "print(s.SESSION_COOKIE_NAME, s.SESSION_COOKIE_SECURE, sorted(s.ALLOWED_HOSTS),"
    " s.ALLAUTH_TRUSTED_CLIENT_IP_HEADER)"
)


def production_settings(environment: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - this interpreter, a fixed script
        [sys.executable, "-c", PROBE],
        env={"PATH": os.environ.get("PATH", ""), **environment},
        cwd=API_DIR,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_a_laptop_runs_production_settings_with_the_compose_defaults() -> None:
    done = production_settings(LAPTOP)
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.split() == [
        "ig_session",
        "False",
        "['127.0.0.1',",
        "'api',",
        "'caddy',",
        "'localhost']",
        "X-Real-IP",
    ]


def test_a_public_address_with_the_compose_defaults_does_not_start() -> None:
    """Only the address was set, as Coolify leaves it when nobody touches the other fields."""
    done = production_settings({**LAPTOP, "FRONTEND_URL": "https://intentguard.example.org"})
    assert done.returncode != 0
    last = done.stderr.strip().splitlines()[-1]
    assert last.startswith("RuntimeError: intentguard.example.org is not this machine")
    for variable in (
        "ALLOW_INSECURE_COOKIES",
        "COMPOSE_DJANGO_SECRET_KEY",
        "INTENTGUARD_APP_PASSWORD",
    ):
        assert variable in last
    assert "PUBLIC_URL" not in last  # the address is https: that much was done
    # No value is repeated: neither the key nor the password.
    assert "compose-only" not in done.stderr
    assert "intentguard_app:" not in done.stderr


def test_a_public_address_with_its_own_settings_starts_with_secure_cookies() -> None:
    done = production_settings(SERVER)
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.split()[:2] == ["__Host-ig_session", "True"]
    assert "'intentguard.example.org'" in done.stdout

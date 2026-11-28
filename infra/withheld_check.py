#!/usr/bin/env python3
"""Checks that no service of the Compose stack holds a secret it does not use (ADR-0040).

    python3 infra/withheld_check.py                               # infra/compose.yaml
    python3 infra/withheld_check.py -f infra/compose.e2e.yaml      # with an overlay on top

Coolify, which deploys infra/compose.yaml to the test server, writes every variable of the
application into one `.env` and adds that file to every service as an `env_file`. Left at
that, each container holds each secret. The Compose file therefore names the secrets the
server sets in every service's `environment`, which Compose ranks above an `env_file`, with
the placeholder `withheld`; a service that needs a secret gets it under the name its process
reads, built for it alone. This script holds the file to that, with made-up values for the
five secrets, by rendering the stack with `docker compose config` twice:

- as a laptop and CI run it: no variable set, no `env_file`;
- as Coolify runs it: a `.env` with all five, which Compose reads its variables from and
  which is every service's `env_file`.

In both, every service of infra/compose.yaml must name each of the five as `withheld`, but
for `db`, whose role script reads the two role passwords under the very names the server sets
them by. As Coolify runs it, each made-up value may then be found only in the services that
use that secret, whatever name it has there.

Standard library and the Docker CLI only. It never reads the repository's `.env`: Compose is
handed the script's own file and an environment without the variables. It prints names, and
`withheld`, `its own` or what is wrong: never a value. Exit status 0 when every check passed.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

COMPOSE = Path(__file__).resolve().parent / "compose.yaml"
WITHHELD = "withheld"

# The secrets the server sets (docs/runbooks/test-server.md), each with a made-up value that
# is found again wherever it ends up.
SECRETS = {
    "COMPOSE_DJANGO_SECRET_KEY": "made-up-secret-key-0123456789-0123456789-0123456789",
    "COMPOSE_CREDENTIALS_KEYS": "made-up-credentials-key",
    "INTENTGUARD_OWNER_PASSWORD": "made-up-owner-password",
    "INTENTGUARD_APP_PASSWORD": "made-up-app-password",
    "MAILPIT_UI_AUTH": "made-up-user:made-up-mail-password",
}
# The one service that reads a secret under the name the server sets it by.
OWN = {"db": {"INTENTGUARD_OWNER_PASSWORD", "INTENTGUARD_APP_PASSWORD"}}
# Who uses each secret, under whatever name (DJANGO_SECRET_KEY, CREDENTIALS_KEYS,
# OWNER_DATABASE_URL, DATABASE_URL, MP_UI_AUTH).
API_IMAGE = {"migrate", "api", "worker", "shadow-worker", "llm-worker"}
HOLDERS = {
    "COMPOSE_DJANGO_SECRET_KEY": API_IMAGE,
    "COMPOSE_CREDENTIALS_KEYS": {"api", "llm-worker"},
    "INTENTGUARD_OWNER_PASSWORD": {"db", "migrate"},
    "INTENTGUARD_APP_PASSWORD": {"db", *(API_IMAGE - {"migrate"})},
    "MAILPIT_UI_AUTH": {"mailpit"},
}
# What else the server sets, so the second rendering is the server's.
SERVER = {"PUBLIC_URL": "https://intentguard.example.org", "ALLOW_INSECURE_COOKIES": "false"}


@dataclass
class Report:
    failures: list[str] = field(default_factory=list)
    checks: int = 0

    def expect(self, what: str, passed: bool, found: str = "") -> None:
        self.checks += 1
        if passed:
            print(f"  ok    {what}")
        else:
            print(f"  FAIL  {what}" + (f": {found}" if found else ""))
            self.failures.append(what)


def render(files: list[Path], variables: Path) -> dict[str, dict[str, Any]]:
    """The stack's services as Compose resolves them, an `env_file` included. Compose reads
    its variables from `variables` alone: not from a `.env` it would find by itself, and not
    from this process's environment, which is cut down to what the Docker CLI needs."""
    kept = ("PATH", "HOME", "DOCKER_CONFIG", "DOCKER_HOST", "DOCKER_CONTEXT", "XDG_CONFIG_HOME")
    command = ["docker", "compose", "--env-file", str(variables)]
    for file in files:
        command += ["-f", str(file)]
    result = subprocess.run(
        [*command, "config", "--format", "json"],
        capture_output=True,
        text=True,
        check=False,
        env={name: os.environ[name] for name in kept if name in os.environ},
    )
    if result.returncode != 0:
        sys.exit(f"docker compose config failed:\n{result.stderr}")
    services: dict[str, dict[str, Any]] = json.loads(result.stdout)["services"]
    return services


def cell(service: str, name: str, environment: dict[str, str | None], real: str | None) -> str:
    """What `service` holds under the secret's own name: `withheld`, `its own` where it is
    the listed exception, or what is wrong. `real` is the made-up value, when one was set."""
    if name not in environment:
        return "MISSING"  # Compose would take it from the env_file
    value = environment[name]
    if not value:
        return "EMPTY"  # Coolify would fill it in with the variable it stores
    if name in OWN.get(service, set()):
        return "its own" if value != WITHHELD and real in (None, value) else "NOT ITS OWN"
    if value == WITHHELD:
        return WITHHELD
    return "THE SECRET" if value == real else "ANOTHER VALUE"


def check(
    report: Report,
    services: dict[str, dict[str, Any]],
    deployed: list[str],
    values: dict[str, str],
    *,
    exact: bool,
) -> None:
    """One rendering against the rule. `values` holds the made-up secrets that were set
    (none for a laptop); `exact` asks that each reached every service that uses it."""
    width = max(len(name) for name in deployed) + 2
    print("  " + " " * width + "  ".join(SECRETS))
    wrong = []
    for service in deployed:
        environment: dict[str, str | None] = services[service].get("environment") or {}
        cells = {name: cell(service, name, environment, values.get(name)) for name in SECRETS}
        print("  " + service.ljust(width) + "  ".join(c.ljust(len(n)) for n, c in cells.items()))
        for name, found in cells.items():
            if found != ("its own" if name in OWN.get(service, set()) else WITHHELD):
                wrong.append(f"{service}.{name}")
    report.expect(
        "every service names the five secrets as withheld, but for db's two role passwords",
        not wrong,
        ", ".join(wrong),
    )
    keys = sorted(
        name for name in deployed if "CREDENTIALS_KEYS" in (services[name].get("environment") or {})
    )
    report.expect(
        "CREDENTIALS_KEYS, the name Django reads, is the api's and the llm-worker's alone",
        keys == ["api", "llm-worker"],
        ", ".join(keys) or "nobody's",
    )
    for name, value in values.items():
        holders = {name_ for name_, service in services.items() if value in json.dumps(service)}
        allowed = HOLDERS[name]
        report.expect(
            f"the value of {name} is held only by: {', '.join(sorted(holders)) or 'nobody'}",
            holders == allowed if exact else holders <= allowed,
            "wanted " + ("exactly " if exact else "at most ") + ", ".join(sorted(allowed)),
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument(
        "-f",
        "--file",
        action="append",
        default=[],
        type=Path,
        help="an overlay on top of infra/compose.yaml (repeatable)",
    )
    overlays: list[Path] = parser.parse_args().file
    files = [COMPOSE, *overlays]
    stack = " + ".join(str(file.name) for file in files)
    report = Report()
    with tempfile.TemporaryDirectory() as directory:
        nothing = Path(directory, "laptop.env")
        nothing.write_text("")
        deployed = list(render([COMPOSE], nothing))  # what Coolify deploys: this file's services
        print(f"{stack}, as a laptop and CI run it (no variable set, no env_file)")
        laptop = render(files, nothing)
        check(report, laptop, deployed, {}, exact=False)
        others = sorted(set(laptop) - set(deployed))
        if others:
            print(f"  (an overlay's own, which Coolify never deploys: {', '.join(others)})")

        # Coolify's `.env`: every variable of the application, the five secrets among them,
        # read by Compose for the file's `${...}` and added to every service as an env_file.
        coolify = Path(directory, ".env")
        coolify.write_text("".join(f"{k}={v}\n" for k, v in {**SERVER, **SECRETS}.items()))
        env_file = Path(directory, "env_file.json")  # JSON is YAML
        env_file.write_text(
            json.dumps({"services": {name: {"env_file": [str(coolify)]} for name in deployed}})
        )
        print(f"\n{stack}, as Coolify runs it (its .env holds all five, as every env_file)")
        server = render([*files, env_file], coolify)
        reached = [
            name
            for name in deployed
            if server[name]["environment"].get("PUBLIC_URL") == SERVER["PUBLIC_URL"]
        ]
        report.expect(
            "the env_file reached every service (each holds the server's PUBLIC_URL)",
            reached == deployed,
            "not " + ", ".join(sorted(set(deployed) - set(reached))),
        )
        check(report, server, deployed, SECRETS, exact=not overlays)
    print()
    if report.failures:
        print(f"{len(report.failures)} of {report.checks} checks FAILED")
        return 1
    print(f"all {report.checks} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())

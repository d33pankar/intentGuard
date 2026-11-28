"""Write the OpenAPI documents consumed by the TypeScript client generator:
the /api/v1 schema from Django Ninja and the allauth headless schema."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import CommandError, CommandParser
from django.test import Client

from intentguard.api.v1 import api
from intentguard.core.command_scope import ScopedCommand

AUTH_SPEC_PATH = "/api/auth/openapi.json"


def _strip_examples(node: Any) -> Any:
    """allauth renders fresh random example ids on every request; drop them so the
    exported document (and the generated client) is deterministic."""
    if isinstance(node, dict):
        return {k: _strip_examples(v) for k, v in node.items() if k not in {"example", "examples"}}
    if isinstance(node, list):
        return [_strip_examples(v) for v in node]
    return node


class Command(ScopedCommand):
    help = "Export the OpenAPI schemas for /api/v1 and /api/auth as JSON"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--out", type=Path, default=None, help="/api/v1 schema file (default: stdout)"
        )
        parser.add_argument(
            "--auth-out", type=Path, default=None, help="allauth headless schema file"
        )

    def handle(self, *args: Any, **options: Any) -> None:
        schema = api.get_openapi_schema(path_prefix="/api/v1")
        self._write(options["out"], schema)
        auth_out: Path | None = options["auth_out"]
        if auth_out is not None:
            host = settings.ALLOWED_HOSTS[0] if settings.ALLOWED_HOSTS else "localhost"
            response = Client().get(AUTH_SPEC_PATH, headers={"host": host})
            if response.status_code != 200:
                raise CommandError(f"{AUTH_SPEC_PATH} returned {response.status_code}")
            self._write(auth_out, _strip_examples(response.json()))

    def _write(self, out: Path | None, schema: dict[str, Any]) -> None:
        text = json.dumps(schema, indent=2, sort_keys=True) + "\n"
        if out is None:
            self.stdout.write(text)
            return
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        self.stdout.write(self.style.SUCCESS(f"wrote {out}"))

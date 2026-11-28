"""Serve canned OpenAI-compatible answers for e2e journeys (ADR-0036).

    manage.py llm_stub --port 8090 [--host 0.0.0.0]

Plain HTTP, `POST /v1/chat/completions` and `GET /health`; see `intentguard.cli.llm_stub`.
Only the e2e Compose override starts it. It answers until stopped.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import CommandParser

from intentguard.cli.llm_stub import server
from intentguard.core.command_scope import ScopedCommand


class Command(ScopedCommand):
    help = "Serve canned answers as an OpenAI-compatible endpoint, for e2e journeys only"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--port", type=int, default=8090)
        parser.add_argument("--host", default="127.0.0.1")

    def handle(self, *args: Any, **options: Any) -> None:
        stub = server(options["host"], options["port"])
        self.stdout.write(f"LLM stub listening on {options['host']}:{options['port']}")
        try:
            stub.serve_forever()
        except KeyboardInterrupt:  # pragma: no cover - an operator's Ctrl-C
            pass
        finally:
            stub.server_close()

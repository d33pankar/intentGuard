"""Register the scorers this build ships in the model registry table (idempotent)."""

from __future__ import annotations

from typing import Any

from intentguard.core.command_scope import ScopedCommand
from intentguard.modelregistry.services import sync_registry


class Command(ScopedCommand):
    help = "Upsert the model registry rows for every scorer in intentguard.scoring.registry"
    tenancy_scope = "system"

    def handle(self, *args: Any, **options: Any) -> None:
        rows = sync_registry()
        for row in rows:
            flag = " (default)" if row.is_default else ""
            self.stdout.write(f"{row.name} {row.version} {row.status}{flag}")

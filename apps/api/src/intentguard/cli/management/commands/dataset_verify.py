"""Hash every registered dataset folder again and fail on a difference (ADR-0028).

    manage.py dataset_verify

A folder registered as a version must keep its bytes: a changed dataset is a new
version, in a new folder.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import CommandError

from intentguard.cli.paths import repo_root
from intentguard.core.command_scope import ScopedCommand
from intentguard.datasets.services import verify_files


class Command(ScopedCommand):
    help = "Check every dataset folder registered as a version against its checksums"
    tenancy_scope = "system"

    def handle(self, *args: Any, **options: Any) -> None:
        results = verify_files(repo_root())
        for result in results:
            state = result.problem or "unchanged"
            self.stdout.write(f"{result.version} ({result.version.source_path}): {state}")
        failed = [result for result in results if result.problem]
        if failed:
            raise CommandError(f"{len(failed)} registered folder(s) differ from their checksums")
        if not results:
            self.stdout.write("No dataset version is registered from a folder")

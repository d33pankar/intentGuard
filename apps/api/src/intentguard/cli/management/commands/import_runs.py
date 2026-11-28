"""Read run exports back into the database, ids kept (ADR-0028).

    manage.py import_runs experiments

Each path is an export or a folder searched for `*.json`; JSON files that are not
run exports (a harness's results) are left alone. Exports are read as the repository
holds them: each must be tracked and equal to HEAD, so a run gets into a database
from a reviewed commit, never from a file someone left in the tree. Runs are imported
oldest first, so a final run finds the val run it follows, each with its dataset
version restored from the registry record the export carries. Importing twice
changes nothing.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from django.core.management.base import CommandError, CommandParser

from intentguard.cli.paths import repo_path, repo_root
from intentguard.core.command_scope import ScopedCommand
from intentguard.core.errors import DomainError
from intentguard.experiments.export_format import ExportError, RunExport, load
from intentguard.experiments.provenance import NotACheckoutError, uncommitted
from intentguard.experiments.services import import_run


class Command(ScopedCommand):
    help = "Import experiment run exports, ids kept"
    tenancy_scope = "system"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("paths", nargs="+", help="export files or folders holding them")

    def handle(self, *args: Any, **options: Any) -> None:
        found, ignored = self._read(self._files(options["paths"]))
        self._require_committed([path for path, _ in found])
        exports = sorted(
            (export for _, export in found),
            key=lambda export: (export.run.created_at, str(export.run.id)),
        )
        created = 0
        for export in exports:
            try:
                imported = import_run(export)
            except DomainError as exc:
                raise CommandError(f"Run {export.run.id}: {exc}") from None
            created += imported.created
            named = export.run.registered_model
            if imported.created and named is not None and imported.run.registered_model is None:
                # A trained model's bundle is not committed (ADR-0031): the run imports
                # unlinked, and stays so; restore the model first to link the runs.
                self.stderr.write(
                    f"Run {export.run.id} names {named.name} {named.version}, which is not "
                    "registered here: it is imported without a link to its model, and a run "
                    "stays as imported. Runs imported after `manage.py model_import "
                    f"var/artifacts/<sha256>.zip --project --name {named.name} --version "
                    f"{named.version} --run <a val run that measured it>` link to it."
                )
        self.stdout.write(
            f"{created} run(s) imported, {len(exports) - created} already here; "
            f"{ignored} other JSON file(s) left alone"
        )

    def _files(self, values: list[str]) -> list[Path]:
        files: list[Path] = []
        for value in values:
            path = repo_path(value)
            if path.is_dir():
                files.extend(sorted(path.rglob("*.json")))
            elif path.is_file():
                files.append(path)
            else:
                raise CommandError(f"{value}: no such file or folder")
        return files

    def _read(self, files: list[Path]) -> tuple[list[tuple[Path, RunExport]], int]:
        found: list[tuple[Path, RunExport]] = []
        ignored = 0
        for file in files:
            try:
                export = load(file.read_bytes(), source=str(file))
            except (ExportError, OSError) as exc:
                raise CommandError(str(exc)) from None
            if export is None:
                ignored += 1
            else:
                found.append((file, export))
        return found, ignored

    def _require_committed(self, files: list[Path]) -> None:
        root = repo_root().resolve()
        relative: list[str] = []
        for file in files:
            try:
                relative.append(file.resolve().relative_to(root).as_posix())
            except ValueError:
                msg = f"{file}: runs are imported from exports inside the repository"
                raise CommandError(msg) from None
        try:
            changed = uncommitted(root, relative)
        except NotACheckoutError as exc:
            raise CommandError(str(exc)) from None
        if changed:
            msg = f"Commit these exports as they are first: {', '.join(changed)}"
            raise CommandError(msg)

"""Register a dataset folder of the repository as a project dataset version (ADR-0028).

    manage.py dataset_register datasets/synthetic --name wts-synthetic

Reads the frozen layout (`wts_benchmark.jsonl` with `manifest.json`) or the export
layout of slice 4.1 (`items.jsonl` with `manifest.json`), hashes every file, and
writes the dataset, the version and each item's text hash, never the text.
Idempotent: the same bytes again change nothing, and a folder whose bytes differ
from the version already registered is refused. So is a folder whose files are not
tracked and equal to HEAD: a registered version is evidence, and its bytes must be
in the history another checkout reads.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import CommandError, CommandParser

from intentguard.cli.paths import repo_path, repo_root
from intentguard.core.command_scope import ScopedCommand
from intentguard.core.errors import DomainError
from intentguard.datasets.services import register_files, source_path_of
from intentguard.experiments.provenance import NotACheckoutError, uncommitted
from intentguard.scoring.dataset_files import DatasetFileError, read_folder


class Command(ScopedCommand):
    help = "Register a dataset folder of the repository as a project dataset version"
    tenancy_scope = "system"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("folder", help="the dataset's folder, inside the repository")
        parser.add_argument("--name", required=True, help="the dataset's name: wts-synthetic")
        parser.add_argument("--description", default="", help="what the dataset is")

    def handle(self, *args: Any, **options: Any) -> None:
        folder = repo_path(options["folder"])
        try:
            source_path = source_path_of(folder, repo_root())
            files = read_folder(folder)
            changed = uncommitted(repo_root(), [f"{source_path}/{name}" for name in files.files])
            if changed:
                msg = f"Commit the dataset's files as they are first: {', '.join(changed)}"
                raise CommandError(msg)
            registration = register_files(
                files=files,
                name=options["name"],
                source_path=source_path,
                description=options["description"],
            )
        except (DatasetFileError, OSError, DomainError, NotACheckoutError) as exc:
            raise CommandError(str(exc)) from None
        version = registration.version
        verb = "registered" if registration.created else "already registered, unchanged:"
        self.stdout.write(
            f"{verb} {version} from {version.source_path}: {version.item_count} items, "
            f"content sha256 {version.content_sha256}"
        )

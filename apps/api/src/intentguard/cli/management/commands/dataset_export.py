"""Write a dataset version cut from annotations as files of the repository (ADR-0029).

    manage.py dataset_export <dataset> <version> --org <slug> \\
        --out experiments/datasets/<name>/v<N>/

`<dataset>` is the dataset's name (or its id) in the organization `--org`. The command
writes `items.jsonl` (key, split, label, scenario, style, channel, text) and
`manifest.json`, byte-stable, and refuses unless every item's example is synthetic: a
real customer's text never reaches the repository. The folder lies under
`experiments/datasets/` (question 3: the repository's frozen `datasets/` is never
written) and outside any `results/` folder. A folder that already holds the two files
is left alone when they hold the same bytes, and refused otherwise: a changed dataset
is a new version, in a new folder.

Commit the folder; then `manage.py dataset_register <folder> --name <name>` registers
it as a project dataset with the version's own `content_sha256`.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path, PurePosixPath
from typing import Any

from django.core.management.base import CommandError, CommandParser

from intentguard.cli.paths import repo_path, repo_root
from intentguard.core.command_scope import ScopedCommand
from intentguard.core.errors import DomainError
from intentguard.datasets import selectors
from intentguard.datasets.models import Dataset
from intentguard.datasets.services import export_files, source_path_of
from intentguard.orgs.selectors import organization_by_slug
from intentguard.scoring.dataset_files import EXPORT_ITEMS, MANIFEST

# Where new dataset files live (question 3); the repository's `datasets/` is never written.
DATASET_FOLDER = ("experiments", "datasets")


class Command(ScopedCommand):
    help = "Write a synthetic dataset version cut from annotations into the repository"
    tenancy_scope = "system"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("dataset", help="the dataset's name (or id) in the organization")
        parser.add_argument("version", type=int, help="the version's number")
        parser.add_argument("--org", required=True, help="the organization's slug")
        parser.add_argument(
            "--out", required=True, help="the folder: experiments/datasets/<name>/v<N>/"
        )

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            dataset = self._dataset(options["org"], options["dataset"])
            version = selectors.version_numbered(dataset, options["version"])
            if version is None:
                msg = f"{dataset.name} has no version {options['version']}"
                raise CommandError(msg)
            folder = repo_path(options["out"])
            source_path = _writable(folder)
            files = export_files(version)
        except (DomainError, OSError) as exc:
            raise CommandError(str(exc)) from None
        contents = {EXPORT_ITEMS: files.items, MANIFEST: files.manifest}
        written = _write(folder, contents)
        verb = "exported" if written else "already exported, unchanged:"
        self.stdout.write(
            f"{verb} {version} to {source_path}: {files.item_count} items, "
            f"content sha256 {version.content_sha256}"
        )

    @staticmethod
    def _dataset(slug: str, name_or_id: str) -> Dataset:
        org = organization_by_slug(slug)
        if org is None:
            msg = f"No organization has the slug {slug}"
            raise CommandError(msg)
        try:
            return selectors.owned_dataset_or_404(org, uuid.UUID(name_or_id))
        except ValueError:
            dataset = selectors.owned_dataset_by_name(org, name_or_id)
        if dataset is None:
            msg = f"{slug} has no dataset called {name_or_id}"
            raise CommandError(msg)
        return dataset


def _writable(folder: Path) -> str:
    """The folder relative to the repository, refused outside `experiments/datasets/`
    (the frozen `datasets/` included) and, by `source_path_of`, outside the repository
    and under a `results/` folder."""
    source_path = source_path_of(folder, repo_root())
    parts = PurePosixPath(source_path).parts
    if parts[: len(DATASET_FOLDER)] != DATASET_FOLDER or len(parts) <= len(DATASET_FOLDER):
        msg = (
            f"{source_path} is not a folder of experiments/datasets/: new dataset files live "
            "in experiments/datasets/<name>/v<N>/, and datasets/ is never written"
        )
        raise CommandError(msg)
    return source_path


def _write(folder: Path, contents: dict[str, bytes]) -> bool:
    """Write the files, or leave them when they already hold the same bytes; False then.
    Anything else at those paths (other bytes, a symlink, a directory, a file where the
    folder should be) is refused. Each file is created exclusively (`xb`): never
    written through a link, nor over a file that appeared meanwhile."""
    paths = {name: folder / name for name in contents}
    present = {name: path for name, path in paths.items() if os.path.lexists(path)}
    if present:
        same = len(present) == len(paths) and all(
            path.is_file() and not path.is_symlink() and path.read_bytes() == contents[name]
            for name, path in present.items()
        )
        if same:
            return False
        msg = f"{folder} already holds other files: a changed dataset is a new version"
        raise CommandError(msg)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for name, data in contents.items():
            with paths[name].open("xb") as handle:
                handle.write(data)
    except (FileExistsError, NotADirectoryError) as exc:
        msg = f"{folder} cannot hold the export: {type(exc).__name__}"
        raise CommandError(msg) from None
    return True

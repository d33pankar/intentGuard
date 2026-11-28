"""The dataset registry's writes (ADR-0028): a folder of the repository registered as a
project dataset version, and every registered folder checked against its checksums.

Registering is idempotent: the same bytes again change nothing, other bytes under a
registered version are refused (a changed dataset is a new version, in a new folder).
Rows hold each item's text hash, never its text. Project rows have no organization,
so no audit event names them; only the command line writes them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from django.db import IntegrityError, transaction

from intentguard.core.db import violated_constraint
from intentguard.core.errors import ConflictError, InvalidInputError
from intentguard.datasets import selectors
from intentguard.datasets.models import Dataset, DatasetItem, DatasetVersion, VersionSource
from intentguard.datasets.records import DatasetRecord, VersionRecord
from intentguard.orgs.models import Organization
from intentguard.scoring.dataset_files import (
    DatasetFileError,
    FileDataset,
    canonical_manifest,
    content_sha256_of,
    manifest_sha256,
    read_folder,
)

DATASET_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
RESULTS_FOLDER = "results"
NAME_MAX_LENGTH = 64


class DatasetChangedError(ConflictError):
    code = "dataset_changed"
    title = "The folder's bytes differ from the registered version"


class DatasetMismatchError(ConflictError):
    code = "dataset_mismatch"
    title = "The folder does not fit the registered dataset"


@dataclass(frozen=True, slots=True)
class Registration:
    version: DatasetVersion
    created: bool


@dataclass(frozen=True, slots=True)
class Verification:
    version: DatasetVersion
    problem: str  # empty while the folder holds the registered bytes


def source_path_of(folder: Path, repo_root: Path) -> str:
    """The folder relative to the repository, as a POSIX path. A folder outside the
    repository cannot be registered: another checkout could not find it. Nor can one
    under a `results/` folder, where runs write their exports (ADR-0028)."""
    try:
        relative = folder.resolve().relative_to(repo_root.resolve())
    except ValueError:
        msg = f"{folder} is not inside the repository"
        raise InvalidInputError(msg) from None
    if not relative.parts:
        msg = "The repository root is not a dataset folder"
        raise InvalidInputError(msg)
    if RESULTS_FOLDER in relative.parts:
        msg = f"{relative.as_posix()} is under a results/ folder, where runs write"
        raise InvalidInputError(msg)
    return relative.as_posix()


def check_name(name: str) -> str:
    if len(name) > NAME_MAX_LENGTH or not DATASET_NAME.match(name):
        msg = "A dataset name is lowercase letters and digits joined by hyphens, at most 64"
        raise InvalidInputError(msg)
    return name


def register_files(
    *, files: FileDataset, name: str, source_path: str, description: str = ""
) -> Registration:
    """The project's version `files.version` of dataset `name`, read from `source_path`.

    Created with its items the first time; returned unchanged when the folder holds the
    registered bytes. Refused when those bytes differ, when the dataset's task or label
    rule differ, when the folder is already registered as another version, or when the
    same items are: a copy under another name would give its test split a second
    first look."""
    check_name(name)
    with transaction.atomic():
        dataset = _project_dataset(name, files, description)
        existing = DatasetVersion.objects.filter(dataset=dataset, version=files.version).first()
        if existing is not None:
            _check_same(existing, files, source_path)
            return Registration(existing, created=False)
        taken = selectors.file_version_at(source_path)
        if taken is not None:
            msg = f"{source_path} is registered as {taken}; a new version needs its own folder"
            raise DatasetMismatchError(msg)
        _check_new_content(files.content_sha256)
        return Registration(_create_version(dataset, files, source_path), created=True)


def _check_new_content(content: str) -> None:
    twin = selectors.project_version_with_content(content)
    if twin is not None:
        msg = f"The same items are registered as {twin}"
        raise DatasetMismatchError(msg)


def _project_dataset(name: str, files: FileDataset, description: str) -> Dataset:
    """The project dataset called `name`, locked for the rest of the transaction so that
    two registrations of it take turns; created when it does not exist."""
    dataset = (
        Dataset.objects.owned_by(None).select_for_update(no_key=True).filter(name=name).first()
    )
    if dataset is None:
        try:
            with transaction.atomic():
                dataset = Dataset.objects.create(
                    org=None,
                    name=name,
                    task=files.task,
                    label_rule=files.label_rule,
                    case_label_rule=files.case_label_rule,
                    description=description,
                )
        except IntegrityError as exc:
            if violated_constraint(exc) != "uniq_dataset_owner_name":
                raise
            # A concurrent registration created it first.
            dataset = Dataset.objects.owned_by(None).select_for_update(no_key=True).get(name=name)
    if (dataset.task, dataset.label_rule, dataset.case_label_rule) != (
        files.task,
        files.label_rule,
        files.case_label_rule,
    ):
        msg = (
            f"Dataset {name} holds {dataset.task} items under label rule "
            f"{dataset.label_rule or '(none)'}; the folder has {files.task} items under "
            f"{files.label_rule or '(none)'}"
        )
        raise DatasetMismatchError(msg)
    return dataset


def _check_same(existing: DatasetVersion, files: FileDataset, source_path: str) -> None:
    if existing.source_path != source_path:
        msg = f"{existing} is registered from {existing.source_path or 'annotations'}"
        raise DatasetMismatchError(msg)
    if existing.file_checksums != dict(files.files) or (
        existing.content_sha256 != files.content_sha256
    ):
        msg = f"{source_path} differs from the bytes registered as {existing}"
        raise DatasetChangedError(msg)


def _create_version(dataset: Dataset, files: FileDataset, source_path: str) -> DatasetVersion:
    version = DatasetVersion.objects.create(
        dataset=dataset,
        version=files.version,
        source=VersionSource.FILES,
        source_path=source_path,
        file_checksums=dict(files.files),
        manifest=dict(files.manifest),
        manifest_sha256=files.manifest_sha256,
        content_sha256=files.content_sha256,
        item_count=len(files.items),
        provisional=files.provisional,
        provenance=dict(files.provenance),
        leakage_report=dict(files.leakage_report),
    )
    DatasetItem.objects.bulk_create(
        DatasetItem(
            version=version,
            key=item.key,
            split=item.split,
            label=item.label,
            scenario=item.scenario,
            style=item.style,
            channel=item.channel,
            case_key=item.case_key,
            case_label=item.case_label,
            order=item.order,
            group_key=item.group_key,
            text_sha256=item.text_sha256,
        )
        for item in files.items
    )
    return version


def restore_version(record: VersionRecord, *, owner: Organization | None = None) -> DatasetVersion:
    """The dataset version a run's export names, restored in this database for `owner`
    (`None`: the project, the only owner whose runs are exported).

    The record's hashes are checked first: the content hash over its items, the
    manifest's hash, and the manifest's counts against the items. A version already
    here, by id or by dataset name and number, is used when it is the owner's and holds
    the same content, and refused otherwise; so are the same items under another name.
    Otherwise the dataset, the version and its items are written with the ids (and the
    version's timestamps) the record carries."""
    if owner is not None:
        msg = "Only the project's dataset versions are restored from exports"
        raise DatasetMismatchError(msg)
    _check_record(record)
    existing = selectors.version_by_id(record.id) or selectors.project_version(
        record.dataset.name, record.version
    )
    if existing is not None and existing.dataset.org_id is not None:
        msg = f"Dataset version {record.id} belongs to an organization, not the project"
        raise DatasetMismatchError(msg)
    if existing is None:
        _check_new_content(record.content_sha256)
    if existing is not None:
        if (existing.content_sha256, existing.manifest_sha256, existing.file_checksums) != (
            record.content_sha256,
            record.manifest_sha256,
            record.file_checksums,
        ):
            msg = f"{existing} is here with other content than the export's"
            raise DatasetChangedError(msg)
        return existing
    with transaction.atomic():
        version = DatasetVersion(
            id=record.id,
            created_at=record.created_at,
            updated_at=record.created_at,
            dataset=_restored_dataset(record.dataset),
            version=record.version,
            source=record.source,
            source_path=record.source_path,
            file_checksums=dict(record.file_checksums),
            manifest=dict(record.manifest),
            manifest_sha256=record.manifest_sha256,
            content_sha256=record.content_sha256,
            item_count=record.item_count,
            provisional=record.provisional,
            provenance=dict(record.provenance),
            leakage_report=dict(record.leakage_report),
            note=record.note,
        )
        # `raw` writes the timestamps as given, as loading a fixture does.
        version.save_base(raw=True, force_insert=True)
        DatasetItem.objects.bulk_create(
            DatasetItem(version=version, **item.model_dump()) for item in record.items
        )
    return version


def _check_record(record: VersionRecord) -> None:
    check_name(record.dataset.name)
    task = record.dataset.task
    computed = content_sha256_of(record.items, task=task)
    rule, seed = record.manifest.get("rule", ""), record.manifest.get("seed")
    expected_manifest = canonical_manifest(
        rule=rule if isinstance(rule, str) else "",
        seed=seed if isinstance(seed, int) and not isinstance(seed, bool) else None,
        items=record.items,
        task=task,
    )
    if (
        computed != record.content_sha256
        or manifest_sha256(record.manifest) != record.manifest_sha256
        or expected_manifest != record.manifest
        or len(record.items) != record.item_count
    ):
        msg = f"The export's record of {record.dataset.name} v{record.version} does not add up"
        raise DatasetChangedError(msg)


def _restored_dataset(record: DatasetRecord) -> Dataset:
    dataset = Dataset.objects.filter(pk=record.id).first() or (
        Dataset.objects.owned_by(None).filter(name=record.name).first()
    )
    if dataset is None:
        dataset = Dataset(
            id=record.id,
            created_at=record.created_at,
            updated_at=record.created_at,
            org=None,
            name=record.name,
            task=record.task,
            label_rule=record.label_rule,
            case_label_rule=record.case_label_rule,
            description=record.description,
        )
        dataset.save_base(raw=True, force_insert=True)
        return dataset
    if (
        dataset.org_id,
        dataset.name,
        dataset.task,
        dataset.label_rule,
        dataset.case_label_rule,
    ) != (None, record.name, record.task, record.label_rule, record.case_label_rule):
        msg = f"Dataset {record.name} is here with another owner, name, task or label rule"
        raise DatasetMismatchError(msg)
    return dataset


def verify_files(repo_root: Path) -> list[Verification]:
    """Every version registered from a folder, read and hashed again."""
    return [
        Verification(version, _problem(version, repo_root)) for version in selectors.file_versions()
    ]


def _problem(version: DatasetVersion, repo_root: Path) -> str:
    try:
        files = read_folder(repo_root / version.source_path)
    except (OSError, DatasetFileError) as exc:
        return f"cannot be read ({exc})"
    if dict(files.files) != version.file_checksums:
        return "its files' bytes changed"
    if files.content_sha256 != version.content_sha256:
        return "its items changed"
    return ""

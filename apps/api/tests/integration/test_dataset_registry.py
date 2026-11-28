"""The dataset registry (ADR-0028): registering a folder is idempotent, one changed byte
is refused, the registered items are what the manifest says, and a project dataset
is every organization's to read."""

from __future__ import annotations

import json
import shutil
import uuid
from collections.abc import Iterator
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from intentguard.accounts.models import User
from intentguard.core.errors import InvalidInputError
from intentguard.datasets import selectors
from intentguard.datasets.models import Dataset, DatasetItem, DatasetVersion
from intentguard.datasets.records import VersionRecord
from intentguard.datasets.services import (
    DatasetChangedError,
    DatasetMismatchError,
    register_files,
    restore_version,
    source_path_of,
)
from intentguard.domain.research import text_sha256
from intentguard.orgs.models import Organization
from intentguard.orgs.services import create_organization
from intentguard.scoring.dataset_files import (
    canonical_manifest,
    content_sha256,
    manifest_sha256,
    read_folder,
)
from support.research import (
    FROZEN,
    FROZEN_SOURCE,
    REPO,
    Checkout,
    make_checkout,
    register_frozen,
)

pytestmark = pytest.mark.django_db

CONTENT_SHA256 = "21ef0959be863d37817ca202c9ca6f4fb796e1ade36e92716a23ff2f05e991be"


def _counts() -> tuple[int, int, int]:
    return Dataset.objects.count(), DatasetVersion.objects.count(), DatasetItem.objects.count()


def _command(*args: str) -> str:
    out = StringIO()
    call_command(*args, stdout=out)
    return out.getvalue()


@pytest.fixture
def checkout(tmp_path: Path) -> Iterator[Checkout]:
    """A committed git repository holding a copy of the frozen benchmark, for edits:
    the command registers only files tracked and equal to HEAD."""
    made = make_checkout(tmp_path)
    with override_settings(REPO_ROOT=made.root):
        yield made


@pytest.fixture
def copy(checkout: Checkout) -> Path:
    """The checkout's root."""
    return checkout.root


def test_registering_twice_changes_nothing() -> None:
    first = register_frozen()
    created = _counts()

    again = register_files(
        files=read_folder(FROZEN), name="wts-synthetic", source_path=FROZEN_SOURCE
    )

    assert not again.created and again.version.pk == first.version.pk
    assert _counts() == created == (1, 1, 62)
    output = _command("dataset_register", str(FROZEN), "--name", "wts-synthetic")
    assert output.startswith("already registered, unchanged: wts-synthetic v1")
    assert _counts() == created


def test_the_command_registers_a_folder_relative_to_the_repository() -> None:
    output = _command("dataset_register", FROZEN_SOURCE, "--name", "wts-synthetic")

    assert output.startswith("registered wts-synthetic v1 from datasets/synthetic: 62 items")
    assert CONTENT_SHA256 in output
    assert Dataset.objects.get().org is None


def test_one_changed_byte_is_refused(copy: Path) -> None:
    folder = copy / FROZEN_SOURCE
    register_files(
        files=read_folder(folder), name="wts-synthetic", source_path=source_path_of(folder, copy)
    )
    items = folder / "wts_benchmark.jsonl"
    data = bytearray(items.read_bytes())
    data[data.index(b"savings")] = ord("S")  # one byte of one transcript
    items.write_bytes(bytes(data))

    with pytest.raises(DatasetChangedError, match="differs from the bytes registered"):
        register_files(files=read_folder(folder), name="wts-synthetic", source_path=FROZEN_SOURCE)
    with pytest.raises(CommandError, match="1 registered folder"):
        _command("dataset_verify")
    assert _counts() == (1, 1, 62)


def test_a_manifest_with_the_same_content_but_other_bytes_is_refused(copy: Path) -> None:
    """The bytes are the record: reformatting the manifest is a change too."""
    folder = copy / FROZEN_SOURCE
    register_files(files=read_folder(folder), name="wts-synthetic", source_path=FROZEN_SOURCE)
    manifest = folder / "manifest.json"
    manifest.write_text(json.dumps(json.loads(manifest.read_text()), indent=4))

    with pytest.raises(DatasetChangedError):
        register_files(files=read_folder(folder), name="wts-synthetic", source_path=FROZEN_SOURCE)


def test_the_items_equal_the_manifest() -> None:
    version = register_frozen().version
    manifest = json.loads((FROZEN / "manifest.json").read_text())
    lines = (FROZEN / "wts_benchmark.jsonl").read_text().splitlines()
    records = {r["id"]: r for r in (json.loads(line) for line in lines if line.strip())}
    items = list(selectors.items_of(version))

    for split, keys in manifest["splits"].items():
        assert sorted(i.key for i in items if i.split == split) == sorted(keys)
    assert {i.key: i.label for i in items} == {k: r["expected"] for k, r in records.items()}
    assert {i.key: i.scenario for i in items} == {k: r["scenario"] for k, r in records.items()}
    assert {i.key: i.text_sha256 for i in items} == {
        k: text_sha256(r["text"]) for k, r in records.items()
    }
    assert version.item_count == len(items) == 62
    assert version.manifest == read_folder(FROZEN).manifest
    assert version.counts["split"] == {"test": 23, "train": 22, "val": 17}
    assert version.content_sha256 == CONTENT_SHA256
    assert version.file_checksums == read_folder(FROZEN).files
    assert (version.source, version.source_path, version.provisional) == (
        "files",
        FROZEN_SOURCE,
        False,
    )
    assert (version.dataset.task, version.dataset.label_rule) == ("intent", "wts-label-rule-1")


def test_a_project_dataset_is_visible_to_two_organizations(org: Organization) -> None:
    version = register_frozen().version
    outsider = User.objects.create_user(email="outsider@example.com", password=None)
    other = create_organization(name="Elsewhere", slug="elsewhere", owner=outsider)

    for each in (org, other):
        assert list(selectors.datasets_visible_to(each)) == [version.dataset]
        assert list(selectors.versions_of(each, version.dataset_id)) == [version]
        assert selectors.version_or_404(each, version.pk) == version
        # A project row is the project's: no organization owns it.
        assert not Dataset.objects.owned_by(each).exists()
    assert list(Dataset.objects.owned_by(None)) == [version.dataset]


def _export_folder(root: Path) -> Path:
    folder = root / "experiments" / "datasets" / "wts-calls" / "v0"
    folder.mkdir(parents=True)
    items = [
        {"key": "call-1", "split": "train", "label": "INTERESTED", "text": "Customer: Yes."},
        {"key": "call-2", "split": "test", "label": "DISENGAGED", "text": "Customer: No more."},
    ]
    (folder / "items.jsonl").write_text("".join(json.dumps(i) + "\n" for i in items))
    (folder / "manifest.json").write_text(
        json.dumps({"version": 0, "rule": "seeded", "seed": 5, "provisional": True})
    )
    return folder


def test_the_export_layout_registers_as_a_project_dataset(checkout: Checkout) -> None:
    folder = _export_folder(checkout.root)
    checkout.commit("the export")

    output = _command("dataset_register", str(folder), "--name", "wts-calls")

    version = DatasetVersion.objects.get(dataset__name="wts-calls")
    assert output.startswith("registered wts-calls v0 from experiments/datasets/wts-calls/v0")
    assert (version.version, version.item_count, version.provisional) == (0, 2, True)
    assert version.manifest["seed"] == 5 and version.counts["label"] == {
        "DISENGAGED": 1,
        "INTERESTED": 1,
    }


def test_a_folder_outside_the_repository_or_taken_is_refused(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="not inside the repository"):
        source_path_of(tmp_path, REPO)
    with pytest.raises(InvalidInputError, match="repository root"):
        source_path_of(REPO, REPO)
    register_frozen()

    with pytest.raises(DatasetMismatchError, match="registered as wts-synthetic v1"):
        register_files(files=read_folder(FROZEN), name="another-name", source_path=FROZEN_SOURCE)
    with pytest.raises(InvalidInputError, match="lowercase"):
        register_files(files=read_folder(FROZEN), name="Not A Slug", source_path=FROZEN_SOURCE)
    with pytest.raises(CommandError, match="not inside the repository"):
        _command("dataset_register", str(tmp_path), "--name", "outside")


def test_a_version_under_another_label_rule_is_another_dataset(copy: Path) -> None:
    register_frozen()
    folder = copy / "experiments" / "datasets" / "relabelled" / "v2"
    folder.mkdir(parents=True)
    item = {"key": "x-1", "split": "train", "label": "UNCERTAIN", "text": "Customer: Hmm."}
    (folder / "items.jsonl").write_text(json.dumps(item) + "\n")
    (folder / "manifest.json").write_text(json.dumps({"version": 2, "label_rule": "other-rule"}))

    with pytest.raises(DatasetMismatchError, match="under label rule wts-label-rule-1"):
        register_files(
            files=read_folder(folder),
            name="wts-synthetic",
            source_path=source_path_of(folder, copy),
        )


def _consistent(record: VersionRecord, **changes: object) -> VersionRecord:
    """`record` with its items changed and its hashes recomputed, so that it adds up."""
    items = tuple(
        item.model_copy(update=changes) if index == 0 else item
        for index, item in enumerate(record.items)
    )
    manifest = canonical_manifest(
        rule=record.manifest["rule"], seed=record.manifest["seed"], items=items
    )
    return record.model_copy(
        update={
            "items": items,
            "manifest": manifest,
            "manifest_sha256": manifest_sha256(manifest),
            "content_sha256": content_sha256(
                (i.key, i.text_sha256, i.label, i.split) for i in items
            ),
        }
    )


def test_a_restored_version_must_add_up_and_never_replaces_one_registered() -> None:
    record = selectors.version_record(register_frozen().version)

    assert restore_version(record).pk == record.id  # the same version: nothing to write
    first, *rest = record.items
    assert (first.key, first.label) == ("wts-001", "INTERESTED")
    tampered = record.model_copy(
        update={"items": (first.model_copy(update={"label": "UNCERTAIN"}), *rest)}
    )
    with pytest.raises(DatasetChangedError, match="does not add up"):
        restore_version(tampered)
    relabelled = _consistent(record, label="UNCERTAIN").model_copy(update={"id": uuid.uuid4()})
    with pytest.raises(DatasetChangedError, match="other content"):
        restore_version(relabelled)
    assert _counts() == (1, 1, 62)


def test_dataset_verify_reports_a_folder_that_is_gone(copy: Path) -> None:
    folder = copy / FROZEN_SOURCE
    register_files(files=read_folder(folder), name="wts-synthetic", source_path=FROZEN_SOURCE)
    shutil.rmtree(folder)

    out = StringIO()
    with pytest.raises(CommandError, match="1 registered folder"):
        call_command("dataset_verify", stdout=out)
    assert "cannot be read" in out.getvalue()


def test_a_copy_of_registered_items_is_refused(copy: Path) -> None:
    """The same items under another name would give their test split a second first
    look: a copy registers nowhere else."""
    folder = copy / FROZEN_SOURCE
    register_files(files=read_folder(folder), name="wts-synthetic", source_path=FROZEN_SOURCE)
    duplicate = copy / "experiments" / "datasets" / "wts-dup" / "v1"
    shutil.copytree(folder, duplicate)

    with pytest.raises(DatasetMismatchError, match="same items are registered as wts-synthetic v1"):
        register_files(
            files=read_folder(duplicate),
            name="wts-dup",
            source_path=source_path_of(duplicate, copy),
        )
    assert _counts() == (1, 1, 62)


def test_a_folder_under_a_results_folder_is_refused(copy: Path) -> None:
    with pytest.raises(InvalidInputError, match="under a results/ folder"):
        source_path_of(copy / "experiments" / "bench" / "results" / "data", copy)


def test_dataset_verify_hashes_every_registered_folder_again() -> None:
    assert "No dataset version is registered" in _command("dataset_verify")
    register_frozen()

    assert _command("dataset_verify").startswith("wts-synthetic v1 (datasets/synthetic): unchanged")


def test_the_command_refuses_files_that_are_not_committed_as_they_are(
    checkout: Checkout,
) -> None:
    """A registered version is evidence: its bytes must be in the history. An untracked
    folder is refused, and so is a tracked file changed since HEAD."""
    folder = _export_folder(checkout.root)

    with pytest.raises(CommandError, match="Commit the dataset's files as they are first"):
        _command("dataset_register", str(folder), "--name", "wts-calls")
    checkout.commit("the export")
    manifest = folder / "manifest.json"
    manifest.write_text(manifest.read_text().replace('"seed": 5', '"seed": 6'))
    with pytest.raises(CommandError, match=r"manifest\.json"):
        _command("dataset_register", str(folder), "--name", "wts-calls")
    assert not Dataset.objects.filter(name="wts-calls").exists()


def test_the_command_refuses_a_folder_outside_any_git_checkout(tmp_path: Path) -> None:
    """Nothing is tracked outside a checkout, so nothing registers there."""
    root = tmp_path / "plain"
    shutil.copytree(FROZEN, root / FROZEN_SOURCE)
    with (
        override_settings(REPO_ROOT=root),
        pytest.raises(CommandError, match="Commit the dataset's files as they are first"),
    ):
        _command("dataset_register", str(root / FROZEN_SOURCE), "--name", "wts-synthetic")
    assert not Dataset.objects.exists()

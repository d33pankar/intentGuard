"""`manage.py dataset_export` (ADR-0029): synthetic versions only, byte-stable files, and
a folder that `dataset_register` registers with the version's own checksums. The
repository's `datasets/` and any `results/` folder are never written."""

from __future__ import annotations

import json
from collections.abc import Iterator
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from intentguard.catalog.models import Product
from intentguard.communications.models import Communication
from intentguard.datasets.models import DatasetVersion
from intentguard.datasets.services import (
    ExportRefusedError,
    VersionRequest,
    close_task,
    create_dataset,
    cut_version,
    export_files,
)
from intentguard.domain.research import text_sha256
from intentguard.orgs.models import Membership, Organization
from intentguard.scoring.dataset_files import DatasetFileError, FileItem, export_bytes, read_folder
from support.annotation import CALLS, calls, label_all, reviewer, task_over
from support.research import Checkout, make_checkout, register_frozen

pytestmark = pytest.mark.django_db

OUT = "experiments/datasets/acme-calls/v1"
LABELS = ["INTERESTED", "DISENGAGED", "INTERESTED", "UNCERTAIN"]


@pytest.fixture
def checkout(tmp_path: Path) -> Iterator[Checkout]:
    made = make_checkout(tmp_path)
    with override_settings(REPO_ROOT=made.root):
        yield made


def _version(owner: Membership, texts: list[str] | None = None) -> DatasetVersion:
    calls(owner, texts or list(CALLS[:4]))
    task = task_over(owner, 4)
    second = reviewer(owner.org)
    label_all(task, owner, LABELS)
    label_all(task, second, LABELS)
    close_task(actor=owner, task_id=task.pk)
    dataset = create_dataset(actor=owner, name="acme-calls")
    return cut_version(
        actor=owner, dataset_id=dataset.pk, request=VersionRequest(task_ids=(task.pk,), seed=2)
    )


def _command(*args: str) -> str:
    out = StringIO()
    call_command(*args, stdout=out)
    return out.getvalue()


def _export(*extra: str) -> str:
    return _command("dataset_export", "acme-calls", "1", "--org", "acme", "--out", OUT, *extra)


@pytest.fixture
def synthetic(owner: Membership, product: Product) -> Membership:
    Organization.objects.filter(pk=owner.org_id).update(data_origin="synthetic")
    return owner


def test_the_export_is_byte_stable_and_registers_with_the_same_checksums(
    synthetic: Membership, checkout: Checkout
) -> None:
    version = _version(synthetic)

    output = _export()

    folder = checkout.root / OUT
    assert output.startswith(f"exported acme-calls v1 to {OUT}: 4 items")
    items = (folder / "items.jsonl").read_bytes()
    manifest = (folder / "manifest.json").read_bytes()
    lines = [json.loads(line) for line in items.decode().splitlines()]
    assert [list(line) for line in lines] == [
        ["key", "split", "label", "scenario", "style", "channel", "text"]
    ] * 4
    assert [line["key"] for line in lines] == sorted(line["key"] for line in lines)
    texts = {str(c.pk): c.text for c in Communication.objects.all()}
    assert all(line["text"] == texts[line["key"]] for line in lines)
    declared = json.loads(manifest)
    assert (declared["version"], declared["content_sha256"]) == (1, version.content_sha256)
    assert declared["counts"] == version.counts
    # Again: the same bytes, and the folder left alone.
    again = export_files(version)
    assert (again.items, again.manifest) == (items, manifest)
    assert _export().startswith("already exported, unchanged: acme-calls v1")

    checkout.commit("the acme-calls export")
    registered = _command("dataset_register", OUT, "--name", "acme-calls")

    project = DatasetVersion.objects.get(dataset__org__isnull=True, dataset__name="acme-calls")
    assert registered.startswith(f"registered acme-calls v1 from {OUT}: 4 items")
    assert (project.content_sha256, project.manifest_sha256) == (
        version.content_sha256,
        version.manifest_sha256,
    )
    assert project.dataset.label_rule == "wts-label-rule-1"


def test_a_masked_text_is_exported_as_stored_and_still_registers(
    synthetic: Membership, checkout: Checkout
) -> None:
    Organization.objects.filter(pk=synthetic.org_id).update(mask_pii=True)
    synthetic.org.refresh_from_db()
    texts = [
        *CALLS[:3],
        "Agent: Where shall we write? Customer: Mail me at ravi@example.com today.",
    ]
    version = _version(synthetic, texts)

    _export()
    checkout.commit("the masked export")
    _command("dataset_register", OUT, "--name", "acme-calls")

    exported = (checkout.root / OUT / "items.jsonl").read_text()
    assert "ravi@example.com" not in exported and "[email]" in exported
    project = DatasetVersion.objects.get(dataset__org__isnull=True)
    assert project.content_sha256 == version.content_sha256


def test_a_real_customers_text_never_reaches_the_repository(
    owner: Membership, product: Product, checkout: Checkout
) -> None:
    Organization.objects.filter(pk=owner.org_id).update(training_consent=True)
    _version(owner)  # real data with consent: a version, never a file

    with pytest.raises(CommandError, match="Only synthetic items are exported"):
        _export()
    assert not (checkout.root / OUT).exists()


def test_the_frozen_benchmark_and_results_folders_are_never_written(
    synthetic: Membership, checkout: Checkout
) -> None:
    _version(synthetic)
    frozen = list((checkout.root / "datasets").rglob("*"))

    for out in (
        "datasets/acme-calls/v1",
        "experiments/acme/v1",
        "experiments/datasets",
        "experiments/datasets/acme-calls/results/v1",
    ):
        with pytest.raises(CommandError, match=r"experiments/datasets/|results/"):
            _command("dataset_export", "acme-calls", "1", "--org", "acme", "--out", out)
    assert list((checkout.root / "datasets").rglob("*")) == frozen


def test_a_folder_with_other_bytes_is_refused(synthetic: Membership, checkout: Checkout) -> None:
    _version(synthetic)
    folder = checkout.root / OUT
    folder.mkdir(parents=True)
    (folder / "items.jsonl").write_text("{}\n")

    with pytest.raises(CommandError, match="already holds other files"):
        _export()
    assert (folder / "items.jsonl").read_text() == "{}\n"
    assert not (folder / "manifest.json").exists()


def test_a_purged_text_or_an_unknown_version_is_refused(
    synthetic: Membership, checkout: Checkout
) -> None:
    version = _version(synthetic)

    with pytest.raises(CommandError, match="has no version 2"):
        _command("dataset_export", "acme-calls", "2", "--org", "acme", "--out", OUT)
    with pytest.raises(CommandError, match="no dataset called"):
        _command("dataset_export", "nothing", "1", "--org", "acme", "--out", OUT)
    with pytest.raises(CommandError, match="No organization"):
        _command("dataset_export", "acme-calls", "1", "--org", "nobody", "--out", OUT)
    by_id = _command("dataset_export", str(version.dataset_id), "1", "--org", "acme", "--out", OUT)
    assert by_id.startswith("exported acme-calls v1")
    first = version.items.order_by("key").first()
    assert first is not None and first.communication_id is not None
    Communication.objects.filter(pk=first.communication_id).update(text=None)
    with pytest.raises(CommandError, match="purged or changed"):
        _command(
            "dataset_export",
            "acme-calls",
            "1",
            "--org",
            "acme",
            "--out",
            "experiments/datasets/x/v1",
        )


def test_only_a_version_cut_from_annotations_is_exported() -> None:
    frozen = register_frozen().version

    with pytest.raises(ExportRefusedError, match="its folder is its files"):
        export_files(frozen)


def test_the_writer_refuses_a_text_that_is_not_its_items() -> None:
    item = FileItem(key="a-1", split="train", label="UNCERTAIN", text_sha256="0" * 64)

    with pytest.raises(DatasetFileError, match="item a-1"):
        export_bytes(
            [(item, "Customer: hmm.")],
            version=1,
            rule="",
            seed=None,
            label_rule="",
            provisional=False,
            provenance={},
            leakage_report={},
        )


def test_line_separators_inside_a_text_stay_on_their_line(tmp_path: Path) -> None:
    """`str.splitlines` breaks at U+2028, U+2029 and U+0085, which JSON leaves raw: the
    writer escapes them, so the reader reads the item back whole."""
    text = "Customer: one\u2028two\u2029three\x85four"
    item = FileItem(key="a-1", split="train", label="UNCERTAIN", text_sha256=text_sha256(text))
    items, manifest = export_bytes(
        [(item, text)],
        version=3,
        rule="r",
        seed=1,
        label_rule="x",
        provisional=True,
        provenance={},
        leakage_report={},
    )
    (tmp_path / "items.jsonl").write_bytes(items)
    (tmp_path / "manifest.json").write_bytes(manifest)

    read = read_folder(tmp_path)

    assert len(items.splitlines()) == 1
    assert read.items == (item,) and read.version == 3 and read.provisional is True


def test_a_link_or_a_file_in_the_way_is_refused(
    synthetic: Membership, checkout: Checkout, tmp_path: Path
) -> None:
    """The files are created exclusively: never written through a link (here, one that
    points outside the repository), and a file where the folder should be is refused."""
    _version(synthetic)
    folder = checkout.root / OUT
    folder.mkdir(parents=True)
    outside = tmp_path / "outside.jsonl"
    (folder / "items.jsonl").symlink_to(outside)

    with pytest.raises(CommandError, match="already holds other files"):
        _export()
    assert not outside.exists()

    (folder / "items.jsonl").unlink()
    folder.rmdir()
    folder.write_text("not a folder")
    with pytest.raises(CommandError, match="cannot hold the export"):
        _export()
    assert folder.read_text() == "not a folder"


def test_a_real_call_stays_real_after_the_flag_flips(
    owner: Membership, product: Product, checkout: Checkout
) -> None:
    """Consent lets real calls into a version; flipping the organization to synthetic
    afterwards changes nothing: their stamp is real, and they never reach the repository."""
    Organization.objects.filter(pk=owner.org_id).update(training_consent=True)
    _version(owner)
    Organization.objects.filter(pk=owner.org_id).update(data_origin="synthetic")

    with pytest.raises(CommandError, match="Only synthetic items are exported"):
        _export()
    assert not (checkout.root / OUT).exists()

"""Training never reads a test item (ADR-0028, ADR-0031): a spy on the only reader of
texts (`FileDataset.records`) sees train and val asked for, as a selection run, and
the trainer sees train items only; the val run scores val items only."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from django.test import override_settings

from intentguard.domain.research import SplitRefusedError
from intentguard.experiments.services.training import train_config
from intentguard.experiments.train_config import load_train_config
from intentguard.orgs.models import Organization
from intentguard.scoring import artifacts, registry
from intentguard.scoring.benchmark import Record
from intentguard.scoring.dataset_files import FileDataset, read_folder
from intentguard.scoring.training import TrainingData
from intentguard.scoring.training.tfidf import TfidfTrainer
from support.research import FROZEN, Checkout
from support.training import roomy_disk, training_checkout, write_config  # noqa: F401 - roomy_disk is a fixture

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("roomy_disk")]

SPLITS = {
    split: {item.key for item in read_folder(FROZEN).items if item.split == split}
    for split in ("train", "val", "test")
}


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Checkout]:
    repo = training_checkout(tmp_path)
    monkeypatch.setattr(artifacts, "_cache_dir", tmp_path / "models")
    registry.forget_bundle_scorers()
    with override_settings(REPO_ROOT=repo.root):
        yield repo
    registry.forget_bundle_scorers()


@pytest.mark.parametrize("register", [False, True])
def test_a_spy_reader_sees_no_test_item(
    checkout: Checkout, org: Organization, monkeypatch: pytest.MonkeyPatch, register: bool
) -> None:
    asked: list[tuple[str, str]] = []
    handed: list[str] = []
    seen: list[TrainingData] = []
    original_records = FileDataset.records
    original_train = TfidfTrainer.train

    def records(self: FileDataset, split: str, *, purpose: str) -> list[Record]:
        asked.append((split, purpose))
        found = original_records(self, split, purpose=purpose)
        handed.extend(record.id for record in found)
        return found

    def train(self: TfidfTrainer, data: TrainingData) -> object:
        seen.append(data)
        return original_train(self, data)

    monkeypatch.setattr(FileDataset, "records", records)
    monkeypatch.setattr(TfidfTrainer, "train", train)
    config = write_config(checkout)
    loaded = load_train_config(config, repo_root=checkout.root)
    outcome = train_config(
        loaded, repo_root=checkout.root, register=register, org=org if register else None
    )

    test_keys = SPLITS["test"]
    assert len(test_keys) == 23
    assert sorted(asked) == [("train", "selection"), ("val", "selection")]
    assert handed and not test_keys & set(handed)
    (data,) = seen
    assert {example.key for example in data.train} <= SPLITS["train"]
    assert {example.key for example in data.val} == SPLITS["val"]
    assert {row["id"] for row in outcome.run.rows} == SPLITS["val"]


def test_the_reader_refuses_the_test_split_to_a_selection_run() -> None:
    with pytest.raises(SplitRefusedError):
        read_folder(FROZEN).records("test", purpose="selection")

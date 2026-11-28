"""What a trainer reads (ADR-0031): the train and val items of one dataset version, each
text prepared as the worker prepares it (`pipeline.prepare`: normalized, the header
stripped, the customer's turns), so a model trains on what it will score.

Items a guard decides (an opt-out, a bare reply) never reach a model in the worker, so
they are left out of training, by key. The val items are all kept: the run scores the
whole val split through the pipeline, guards first. The test split is not a parameter
here: the caller reads train and val through `FileDataset.records`, which refuses the
test split to a selection run.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from intentguard.domain.guards import V1, GuardSet
from intentguard.domain.labels import Label
from intentguard.scoring import pipeline
from intentguard.scoring.benchmark import Record

TRAIN = "train"
VAL = "val"
LABELS = frozenset(label.value for label in Label)


class TrainingError(ValueError):
    """Training cannot go on: the data, a setting or a runtime refuses it. The message
    names a rule or a count, never a text."""


@dataclass(frozen=True, slots=True)
class Example:
    key: str
    label: str
    text: str = field(repr=False)  # what the scorer reads: the pipeline's scoped text


@dataclass(frozen=True, slots=True)
class TrainingData:
    train: tuple[Example, ...]  # the train items no guard decides
    val: tuple[Example, ...]  # every val item
    left_out: tuple[str, ...]  # the keys of the train items a guard decides

    @property
    def labels(self) -> tuple[str, ...]:
        return tuple(sorted({example.label for example in self.train}))

    def counts(self) -> dict[str, int]:
        return dict(sorted(Counter(example.label for example in self.train).items()))

    def texts(self) -> Mapping[str, Sequence[str]]:
        """Each split's texts, for the export's parity checks."""
        return {
            TRAIN: [example.text for example in self.train],
            VAL: [example.text for example in self.val],
        }


def guard_of(prepared: pipeline.Prepared, guards: GuardSet = V1) -> str | None:
    """The guard of `guards` that decides a prepared text without its model, in the
    pipeline's order: the opt-out rule, then the bare-reply rule (`pipeline.assess`)."""
    return pipeline.decided_by_guard(prepared, guards)


def _example(record: Record, guards: GuardSet) -> tuple[Example, str | None]:
    prepared = pipeline.prepare(record.text)
    return Example(record.id, record.expected, prepared.scoped), guard_of(prepared, guards)


def training_data(
    train: Sequence[Record], val: Sequence[Record], guards: GuardSet = V1
) -> TrainingData:
    """The examples of the train and val records; train items a guard of `guards` decides
    are left out. A training set without each of the three labels is refused: every head
    scores all three."""
    kept: list[Example] = []
    left_out: list[str] = []
    for record in train:
        example, guard = _example(record, guards)
        if guard is None:
            kept.append(example)
        else:
            left_out.append(example.key)
    data = TrainingData(
        train=tuple(kept),
        val=tuple(_example(record, guards)[0] for record in val),
        left_out=tuple(left_out),
    )
    if set(data.labels) != LABELS:
        msg = (
            f"the train split holds {len(data.labels)} of the three labels once guard "
            "items are left out"
        )
        raise TrainingError(msg)
    if not data.val:
        msg = "the val split holds no item"
        raise TrainingError(msg)
    return data

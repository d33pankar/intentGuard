"""What both kinds of cut share (ADR-0029): the refusals, the examples chosen and left
out, the plan a cut writes, and the baseline's lines the pins read.

An `intent` version is planned in `services.versions` (one item per communication); a
`multichannel` one in `services.case_versions` (one item per text of each case, split by
case). Both hand `versions` a `Planned`, which it checks, previews and writes the same
way."""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field

from intentguard.core.errors import InvalidInputError
from intentguard.datasets.models import Consent, Dataset, LabeledExample
from intentguard.domain.leakage import KEYS_SHOWN, LeakageReport
from intentguard.domain.near_duplicates import tokens
from intentguard.orgs.models import DataOrigin
from intentguard.scoring.baseline import CLEAR_CORPUS, PROBE_CORPUS
from intentguard.scoring.dataset_files import FileItem

MAX_VERSION_ITEMS = 20_000
STRANDED_SHOWN = 20
# The baseline's lines, as token sets. It trained on `CLEAR_CORPUS`, so an item that
# copies one of them may sit in train alone; `PROBE_CORPUS` is held out, so an item that
# copies a probe sits in test alone, where no model trained or selected on it looks.
CLEAR_LINES: tuple[frozenset[str], ...] = tuple(tokens(text) for text, _ in CLEAR_CORPUS)
PROBE_LINES: tuple[frozenset[str], ...] = tuple(tokens(line) for line in PROBE_CORPUS)


class DatasetEmptyError(InvalidInputError):
    code = "dataset_empty"
    title = "No labelled example can enter the version"


class DatasetTooLargeError(InvalidInputError):
    code = "dataset_too_large"
    title = f"A version holds at most {MAX_VERSION_ITEMS:,} items"


@dataclass(slots=True)
class Chosen:
    examples: list[LabeledExample] = field(default_factory=list)
    excluded: dict[str, list[str]] = field(default_factory=dict)  # reason -> keys

    def leave_out(self, reason: str, key: str) -> None:
        self.excluded.setdefault(reason, []).append(key)

    @property
    def counts(self) -> Counter[str]:
        return Counter({reason: len(keys) for reason, keys in self.excluded.items()})


@dataclass(frozen=True, slots=True)
class Entry:
    """One item a cut writes: what the registry stores of it, its communication and
    the example it stands on (a case's texts all stand on the case's)."""

    item: FileItem
    communication_id: uuid.UUID
    example: LabeledExample


@dataclass(frozen=True, slots=True)
class Planned:
    """Steps 1 to 3 of a cut, before anything is written. `units` are what is split:
    the items of an intent version, the cases of a multichannel one, each with its
    split; `considered` counts the units that reached the split step and `stranded`
    names those left out by a registered test split."""

    dataset: Dataset
    chosen: Chosen
    entries: list[Entry]  # in key order
    units: Mapping[str, str]
    examples: list[LabeledExample]  # one per unit
    report: LeakageReport
    stranded: list[str]  # unit keys, sorted
    considered: int
    rule: str  # the split rule the manifest names
    extra: Mapping[str, object] = field(default_factory=dict)  # provenance of its own

    def items(self) -> list[FileItem]:
        return [entry.item for entry in self.entries]

    @property
    def stranded_record(self) -> dict[str, object]:
        share = len(self.stranded) / self.considered if self.considered else 0.0
        return {
            "count": len(self.stranded),
            "share": round(share, 3),
            "keys": self.stranded[:STRANDED_SHOWN],
        }


def consent_exclusion(example: LabeledExample, *, synthetic: bool) -> str:
    """`no_consent` unless the example's consent was granted or its texts are stamped
    synthetic (their origin at ingest, never the organization's flag), else ""."""
    if example.consent != Consent.GRANTED and not synthetic:
        return "no_consent"
    return ""


def is_synthetic(origin: str) -> bool:
    return origin == DataOrigin.SYNTHETIC


def empty_detail(excluded: Counter[str]) -> str:
    if not excluded:
        return "The chosen tasks and period hold no labelled example"
    reasons = ", ".join(f"{reason} {count}" for reason, count in sorted(excluded.items()))
    return f"Every labelled example was left out ({reasons})"


def excluded_record(chosen: Chosen) -> dict[str, object]:
    """What was left out, per reason: the count and the first keys."""
    return {
        reason: {"count": len(keys), "keys": sorted(keys)[:KEYS_SHOWN]}
        for reason, keys in sorted(chosen.excluded.items())
    }

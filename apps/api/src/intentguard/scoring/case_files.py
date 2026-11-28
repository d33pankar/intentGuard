"""The multichannel layout of the file datasets (slice 4.9): what holds a version's cases
together, the line a case's text is written as, and what its content hash and its
manifest's counts add. `scoring.dataset_files` reads and writes the layout with these and
re-exports every public name, so callers import them from there.

A case is one customer and campaign in one window. Its texts share its split (a case
never straddles two splits) and its label, and their `order` (1 and up, each once) is
their time order. The content hash of a multichannel version covers each text's case,
case label, channel and order, so two versions that differ only there hash apart; the
counts add the cases, once each, by label and split. An item is a file item or a
registered item: its case label and order are read as either carries them."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Protocol

from intentguard.domain.research import canonical_json, sha256_hex
from intentguard.scoring.dataset_errors import DatasetFileError

# A multichannel manifest may name its split rule `split_rule` (a description, as `rule`
# is), which is read as its `rule`; an intent manifest never takes it.
SPLIT_RULE = "split_rule"
# A multichannel line's fields, in the order the writer writes them.
CASE_FIELDS = (
    "key",
    "case",
    "split",
    "label",
    "case_label",
    "channel",
    "order",
    "scenario",
    "text",
)
CASE_REQUIRED = frozenset(CASE_FIELDS) - {"scenario"}
ORDER_MAX = 1000  # a case's texts in time order, 1 and up


class HashedText(Protocol):
    """What the content hash reads of a text: a file item, or a registered item."""

    @property
    def key(self) -> str: ...
    @property
    def text_sha256(self) -> str: ...
    @property
    def label(self) -> str: ...
    @property
    def split(self) -> str: ...
    @property
    def channel(self) -> str: ...
    @property
    def case_key(self) -> str: ...


class CaseItem(HashedText, Protocol):
    """What the checks and the writer read of a text, its scenario too."""

    @property
    def scenario(self) -> str: ...


def case_label_of(item: object) -> str:
    """A multichannel item's case label: a file item's, or a registered item's."""
    value = getattr(item, "case_label", "")
    return value if isinstance(value, str) else ""


def order_of(item: object) -> int:
    """A multichannel item's order: a file item's, or a registered item's."""
    value = getattr(item, "order", 0)
    return value if type(value) is int else 0


def case_content_sha256(items: Iterable[HashedText]) -> str:
    """The hash over each text's `(key, text_sha256, label, split, case, case_label,
    channel, order)`, sorted."""
    return sha256_hex(
        canonical_json(
            sorted(
                [
                    i.key,
                    i.text_sha256,
                    i.label,
                    i.split,
                    i.case_key,
                    case_label_of(i),
                    i.channel,
                    order_of(i),
                ]
                for i in items
            )
        )
    )


def _count(values: Iterable[str]) -> dict[str, int]:
    return dict(sorted(Counter(value for value in values if value).items()))


def case_counts(items: Sequence[object]) -> dict[str, object]:
    """A multichannel version's cases, each counted once by its split and label."""
    cases: dict[str, tuple[str, str]] = {}
    for item in items:
        cases.setdefault(
            getattr(item, "case_key", ""), (getattr(item, "split", ""), case_label_of(item))
        )
    split_case_label: dict[str, Counter[str]] = {}
    for split, label in cases.values():
        split_case_label.setdefault(split, Counter())[label] += 1
    return {
        "cases": len(cases),
        "case_label": _count(label for _, label in cases.values()),
        "split_cases": _count(split for split, _ in cases.values()),
        "split_case_label": {
            split: dict(sorted(labels.items()))
            for split, labels in sorted(split_case_label.items())
        },
    }


def check_cases(items: Sequence[CaseItem]) -> None:
    """A multichannel version's cases hold together: each case's texts share its split
    (a case never straddles two splits) and its label, and their orders are distinct.
    Refused otherwise, naming the case."""
    seen: dict[str, tuple[str, str]] = {}
    orders: set[tuple[str, int]] = set()
    for item in items:
        case_label, order = case_label_of(item), order_of(item)
        if not item.case_key or not case_label:
            msg = f"item {item.key}: a multichannel text names its case and the case's label"
            raise DatasetFileError(msg)
        first = seen.setdefault(item.case_key, (item.split, case_label))
        if first[0] != item.split:
            msg = f"case {item.case_key} straddles the {first[0]} and {item.split} splits"
            raise DatasetFileError(msg)
        if first[1] != case_label:
            msg = f"case {item.case_key}: its texts name two case labels"
            raise DatasetFileError(msg)
        if (item.case_key, order) in orders:
            msg = f"case {item.case_key}: two texts have order {order}"
            raise DatasetFileError(msg)
        orders.add((item.case_key, order))


def case_line(item: CaseItem, text: str) -> dict[str, object]:
    """A multichannel text's line, its fields in `CASE_FIELDS`' order."""
    return {
        "key": item.key,
        "case": item.case_key,
        "split": item.split,
        "label": item.label,
        "case_label": case_label_of(item),
        "channel": item.channel,
        "order": order_of(item),
        "scenario": item.scenario,
        "text": text,
    }

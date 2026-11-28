"""The leakage checks a dataset version must pass before it is cut (ADR-0029), as pure
rules. Each check names the keys of the items that fail it, never a text:

- `same_text_in_two_splits`: one text (by hash) in two splits;
- `near_duplicates_across_splits`: two near-duplicates (texts that cover each other,
  `domain.near_duplicates`, the relation the splitter joins items by) in two splits,
  reported pair by pair;
- `group_in_two_splits`: one group (an effective customer) in two splits;
- `train_or_val_in_a_registered_test_split`: a train or val item whose text is in the
  test split of a registered version, the frozen benchmark's included;
- `test_in_another_datasets_train_or_val`: a test item whose text another dataset of the
  organization trains or validates on: that dataset's next version could not keep it;
- `clear_corpus_in_val_or_test`: a val or test item whose text copies a line of the
  baseline's training corpus (`CLEAR_CORPUS`): the baseline has seen it, so it may sit
  in train alone;
- `probe_corpus_in_train_or_val`: a train or val item whose text copies a line of the
  baseline's held-out probes (`PROBE_CORPUS`): no model trained or selected on the
  dataset may see one, so it sits in test alone.

A text copies a line (`domain.near_duplicates.copies_a_line`) when it covers the line
and has at least five tokens. Covering is what `tests/unit/test_benchmark.py` forbids
between the frozen test split and the training texts, with no minimum; here a shorter
reply would sit inside lines of both corpora, so it copies nothing. A version is cut
only when every check passes; the report is stored with it.

One more finding is reported and refuses nothing: `contained_texts_across_splits`, each
pair of a text of three tokens or more covered by another that does not cover it, in
two splits (`domain.near_duplicates.contained`). Containment joins no component, since
a templated phrase inside many calls would chain them into one split, so the report
lists it for a researcher to weigh. The splitter keeps groups, copies and
near-duplicates together, pins texts of registered test splits and probe copies to
test and training-line copies to train, and keeps out of test the texts other datasets
of the organization train or validate on, so a cut it made passes every check.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass

from intentguard.domain.near_duplicates import copies_a_line

SAME_TEXT = "same_text_in_two_splits"
NEAR_DUPLICATES = "near_duplicates_across_splits"
GROUP = "group_in_two_splits"
REGISTERED_TEST = "train_or_val_in_a_registered_test_split"
TRAINED_ELSEWHERE = "test_in_another_datasets_train_or_val"
CLEAR_OUTSIDE_TRAIN = "clear_corpus_in_val_or_test"
PROBE_OUTSIDE_TEST = "probe_corpus_in_train_or_val"
CONTAINED = "contained_texts_across_splits"  # reported; refuses nothing
CHECKS: tuple[str, ...] = (
    SAME_TEXT,
    NEAR_DUPLICATES,
    GROUP,
    REGISTERED_TEST,
    TRAINED_ELSEWHERE,
    CLEAR_OUTSIDE_TRAIN,
    PROBE_OUTSIDE_TEST,
)
KEYS_SHOWN = 50  # a report lists this many keys per check, and counts them all
TEST_SPLIT = "test"
TRAIN_SPLIT = "train"


@dataclass(frozen=True, slots=True)
class LeakageItem:
    key: str
    split: str
    group: str = ""
    hashes: frozenset[str] = frozenset()  # the text's hashes
    tokens: frozenset[str] = frozenset()  # the scoped text's tokens


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    keys: tuple[str, ...]  # the failing items' keys, sorted
    pairs: tuple[tuple[str, str], ...] = ()  # for a check of pairs: each failing pair

    @property
    def passed(self) -> bool:
        return not self.keys


@dataclass(frozen=True, slots=True)
class LeakageReport:
    checks: tuple[CheckResult, ...]
    reported: tuple[CheckResult, ...]  # findings that refuse nothing
    registered_test_texts: int  # the registered test items' hashes compared against
    trained_elsewhere_texts: int  # the hashes other datasets train or validate on
    clear_lines: int  # the baseline's training lines compared against
    probe_lines: int  # the baseline's probe lines compared against

    @property
    def passed(self) -> bool:
        return all(check.passed for check in self.checks)

    @property
    def failed(self) -> tuple[CheckResult, ...]:
        return tuple(check for check in self.checks if not check.passed)

    def as_json(self) -> dict[str, object]:
        return {
            "passed": self.passed,
            "checks": {
                check.name: {
                    "passed": check.passed,
                    "count": len(check.keys),
                    "keys": list(check.keys[:KEYS_SHOWN]),
                    **(
                        {"pairs": [list(pair) for pair in check.pairs[:KEYS_SHOWN]]}
                        if check.name == NEAR_DUPLICATES
                        else {}
                    ),
                }
                for check in self.checks
            },
            "reported": {
                finding.name: {
                    "count": len(finding.keys),
                    "keys": list(finding.keys[:KEYS_SHOWN]),
                    "pairs": [list(pair) for pair in finding.pairs[:KEYS_SHOWN]],
                }
                for finding in self.reported
            },
            "compared": {
                "registered_test_texts": self.registered_test_texts,
                "trained_elsewhere_texts": self.trained_elsewhere_texts,
                "clear_lines": self.clear_lines,
                "probe_lines": self.probe_lines,
            },
        }


def _straddling(items: Iterable[LeakageItem], links: dict[str, set[str]]) -> tuple[str, ...]:
    """The keys of the items whose link (a hash, a group) is held in two splits."""
    splits: dict[str, set[str]] = defaultdict(set)
    holders: dict[str, set[str]] = defaultdict(set)
    for item in items:
        for link in links.get(item.key, ()):
            splits[link].add(item.split)
            holders[link].add(item.key)
    return tuple(
        sorted({key for link, held in splits.items() if len(held) > 1 for key in holders[link]})
    )


def _across(pairs: Iterable[tuple[str, str]], split_of: dict[str, str]) -> list[tuple[str, str]]:
    """The pairs of items of the version that sit in two splits, sorted."""
    return sorted(
        {(a, b) for a, b in pairs if a in split_of and b in split_of and split_of[a] != split_of[b]}
    )


def check_leakage(
    items: Sequence[LeakageItem],
    *,
    near_pairs: Iterable[tuple[str, str]],
    contained_pairs: Iterable[tuple[str, str]] = (),
    registered_test_hashes: Collection[str],
    trained_elsewhere_hashes: Collection[str],
    clear_lines: Sequence[frozenset[str]],
    probe_lines: Sequence[frozenset[str]],
) -> LeakageReport:
    """Every check over `items` (each with its split). `near_pairs` are the item pairs
    that are near-duplicates, `contained_pairs` each (part, whole) containment;
    `registered_test_hashes` the text hashes of every
    registered test split the organization may read; `trained_elsewhere_hashes` those
    of the train and val splits of its other datasets; `clear_lines` and `probe_lines`
    the baseline's training and probe lines as token sets."""
    split_of = {item.key: item.split for item in items}
    hashes = {item.key: set(item.hashes) for item in items}
    groups = {item.key: {item.group} for item in items if item.group}
    straddling = _across(near_pairs, split_of)
    contained = _across(contained_pairs, split_of)
    registered = sorted(
        item.key
        for item in items
        if item.split != TEST_SPLIT and not item.hashes.isdisjoint(registered_test_hashes)
    )
    elsewhere = sorted(
        item.key
        for item in items
        if item.split == TEST_SPLIT and not item.hashes.isdisjoint(trained_elsewhere_hashes)
    )
    trained_on = sorted(
        item.key
        for item in items
        if item.split != TRAIN_SPLIT and copies_a_line(item.tokens, clear_lines)
    )
    probed = sorted(
        item.key
        for item in items
        if item.split != TEST_SPLIT and copies_a_line(item.tokens, probe_lines)
    )
    return LeakageReport(
        checks=(
            CheckResult(SAME_TEXT, _straddling(items, hashes)),
            CheckResult(
                NEAR_DUPLICATES,
                tuple(sorted({key for pair in straddling for key in pair})),
                pairs=tuple(straddling),
            ),
            CheckResult(GROUP, _straddling(items, groups)),
            CheckResult(REGISTERED_TEST, tuple(registered)),
            CheckResult(TRAINED_ELSEWHERE, tuple(elsewhere)),
            CheckResult(CLEAR_OUTSIDE_TRAIN, tuple(trained_on)),
            CheckResult(PROBE_OUTSIDE_TEST, tuple(probed)),
        ),
        reported=(
            CheckResult(
                CONTAINED,
                tuple(sorted({key for pair in contained for key in pair})),
                pairs=tuple(contained),
            ),
        ),
        registered_test_texts=len(registered_test_hashes),
        trained_elsewhere_texts=len(trained_elsewhere_hashes),
        clear_lines=len(clear_lines),
        probe_lines=len(probe_lines),
    )

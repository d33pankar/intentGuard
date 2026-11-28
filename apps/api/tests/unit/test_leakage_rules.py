"""The leakage checks of a dataset version (ADR-0029), each on built items: what fails
it, what passes, and a report that names keys, never texts."""

from __future__ import annotations

import json

import pytest

from intentguard.domain.leakage import (
    CHECKS,
    CLEAR_OUTSIDE_TRAIN,
    CONTAINED,
    GROUP,
    KEYS_SHOWN,
    NEAR_DUPLICATES,
    PROBE_OUTSIDE_TEST,
    REGISTERED_TEST,
    SAME_TEXT,
    TRAINED_ELSEWHERE,
    LeakageItem,
    LeakageReport,
    check_leakage,
)
from intentguard.domain.near_duplicates import tokens
from intentguard.scoring.baseline import CLEAR_CORPUS, PROBE_CORPUS

CLEAR_LINES = tuple(tokens(text) for text, _ in CLEAR_CORPUS)
PROBE_LINES = tuple(tokens(line) for line in PROBE_CORPUS)
CLEAN = [
    LeakageItem(
        "a", "train", "customer:1", frozenset({"h-a"}), tokens("Customer: maybe in spring")
    ),
    LeakageItem(
        "b", "val", "customer:2", frozenset({"h-b"}), tokens("Customer: the price is high")
    ),
    LeakageItem("c", "test", "customer:3", frozenset({"h-c"}), tokens("Customer: we moved banks")),
]


def _check(
    items: list[LeakageItem],
    *,
    near: list[tuple[str, str]] | None = None,
    contained: list[tuple[str, str]] | None = None,
    registered: set[str] | None = None,
    elsewhere: set[str] | None = None,
) -> LeakageReport:
    return check_leakage(
        items,
        near_pairs=near or [],
        contained_pairs=contained or [],
        registered_test_hashes=registered or set(),
        trained_elsewhere_hashes=elsewhere or set(),
        clear_lines=CLEAR_LINES,
        probe_lines=PROBE_LINES,
    )


def _failed(report: LeakageReport) -> dict[str, tuple[str, ...]]:
    return {check.name: check.keys for check in report.failed}


def test_clean_items_pass_every_check() -> None:
    report = _check(CLEAN)

    assert report.passed
    assert [check.name for check in report.checks] == list(CHECKS)
    assert (report.clear_lines, report.probe_lines) == (len(CLEAR_CORPUS), len(PROBE_CORPUS))


def test_the_same_text_in_two_splits() -> None:
    copy = LeakageItem("d", "train", "customer:4", frozenset({"h-c", "h-original"}))

    assert _failed(_check([*CLEAN, copy])) == {SAME_TEXT: ("c", "d")}
    # In the same split it is no leak.
    same_split = LeakageItem("d", "test", "customer:4", frozenset({"h-c"}))
    assert _check([*CLEAN, same_split]).passed


def test_near_duplicates_across_splits_are_reported_pair_by_pair() -> None:
    """Pairs, not chained components: a and c straddle, a and b too; b and c never met."""
    report = _check(CLEAN, near=[("a", "c"), ("a", "b"), ("b", "zz")])

    assert _failed(report) == {NEAR_DUPLICATES: ("a", "b", "c")}
    [check] = report.failed
    assert check.pairs == (("a", "b"), ("a", "c"))
    stored = report.as_json()["checks"][NEAR_DUPLICATES]  # type: ignore[index]
    assert stored["pairs"] == [["a", "b"], ["a", "c"]] and stored["count"] == 3
    assert _check(CLEAN, near=[("a", "zz")]).passed  # a pair with an item not in the version


def test_contained_texts_across_splits_are_reported_and_refuse_nothing() -> None:
    """Each (part, whole) pair in two splits is listed under `reported`, and the version
    passes all the same; a pair inside one split, or with an item not in the version,
    is not listed."""
    other_test = LeakageItem("d", "test", "customer:4", frozenset({"h-d"}))

    report = _check(
        [*CLEAN, other_test], contained=[("b", "c"), ("a", "c"), ("d", "c"), ("a", "zz")]
    )

    assert report.passed
    [finding] = report.reported
    assert (finding.name, finding.pairs) == (CONTAINED, (("a", "c"), ("b", "c")))
    stored = report.as_json()
    assert stored["reported"] == {
        CONTAINED: {"count": 3, "keys": ["a", "b", "c"], "pairs": [["a", "c"], ["b", "c"]]}
    }
    assert CONTAINED not in stored["checks"]  # type: ignore[operator]
    assert _check(CLEAN).as_json()["reported"] == {CONTAINED: {"count": 0, "keys": [], "pairs": []}}


def test_a_group_in_two_splits() -> None:
    other_call = LeakageItem("d", "val", "customer:3", frozenset({"h-d"}))

    assert _failed(_check([*CLEAN, other_call])) == {GROUP: ("c", "d")}


def test_train_or_val_in_a_registered_test_split() -> None:
    report = _check(CLEAN, registered={"h-a", "h-c"})

    # The test item may be in another version's test split; train and val may not.
    assert _failed(report) == {REGISTERED_TEST: ("a",)}
    assert report.registered_test_texts == 2


def test_a_test_text_another_dataset_trains_on() -> None:
    report = _check(CLEAN, elsewhere={"h-a", "h-b", "h-c"})

    # Training or validating on a text another dataset trains on leaks nothing; testing does.
    assert _failed(report) == {TRAINED_ELSEWHERE: ("c",)}
    assert report.as_json()["compared"]["trained_elsewhere_texts"] == 3  # type: ignore[index]


@pytest.mark.parametrize(("split", "fails"), [("train", False), ("val", True), ("test", True)])
def test_a_copy_of_a_training_line_belongs_in_train(split: str, fails: bool) -> None:
    """The baseline trained on `CLEAR_CORPUS`: a copy of a line may sit in train alone."""
    line, _ = CLEAR_CORPUS[0]
    copied = LeakageItem("d", split, "customer:4", frozenset({"h-d"}), tokens(f"Customer: {line}"))

    expected = {CLEAR_OUTSIDE_TRAIN: ("d",)} if fails else {}
    assert _failed(_check([*CLEAN, copied])) == expected


@pytest.mark.parametrize(("split", "fails"), [("train", True), ("val", True), ("test", False)])
def test_a_copy_of_a_probe_line_belongs_in_test(split: str, fails: bool) -> None:
    """The probes are held out: no model trained or selected on the dataset may see one."""
    probed = LeakageItem("e", split, "customer:5", frozenset({"h-e"}), tokens(PROBE_CORPUS[0]))

    expected = {PROBE_OUTSIDE_TEST: ("e",)} if fails else {}
    assert _failed(_check([*CLEAN, probed])) == expected


def test_the_report_names_keys_counts_them_and_holds_no_text() -> None:
    many = [
        LeakageItem(f"k{n:03d}", "train" if n % 2 else "test", "customer:9", frozenset({f"h{n}"}))
        for n in range(KEYS_SHOWN + 10)
    ]

    stored = _check(many).as_json()

    group = stored["checks"][GROUP]  # type: ignore[index]
    assert stored["passed"] is False
    assert group["count"] == KEYS_SHOWN + 10 and len(group["keys"]) == KEYS_SHOWN
    assert stored["checks"][SAME_TEXT] == {"passed": True, "count": 0, "keys": []}  # type: ignore[index]
    rendered = json.dumps(_check(CLEAN).as_json())
    assert "spring" not in rendered and "price" not in rendered

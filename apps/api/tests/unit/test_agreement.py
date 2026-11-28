"""Agreement between annotators (ADR-0029): worked examples, the undefined cases, and
Cohen's kappa against scikit-learn's on random labelings. The module computes in pure
Python; only this test imports scikit-learn."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st
from sklearn.metrics import cohen_kappa_score

from intentguard.domain.agreement import (
    LABELS,
    Rating,
    agreement,
    cohen_kappa,
    confusion,
    kappa_by_pair,
    krippendorff_alpha,
    raw_agreement,
    units_of,
)

INT, U, D = "INTERESTED", "UNCERTAIN", "DISENGAGED"
# Four items, two annotators: they agree on three.
FIRST = [INT, INT, D, D]
SECOND = [INT, U, D, D]


def test_raw_agreement_counts_items_whose_readings_agree() -> None:
    units = {"a": [INT, INT], "b": [INT, U], "c": [D, D], "d": [D, D], "e": [INT]}

    figure = raw_agreement(units)

    assert (figure.value, figure.n) == (0.75, 4)  # "e" has one reading: not pairable
    assert raw_agreement({"e": [INT]}).value is None


def test_kappa_worked_example() -> None:
    """p_o = 3/4; the first gives INT, INT, D, D and the second INT, U, D, D, so
    p_e = (2/4)(1/4) + (2/4)(2/4) = 3/8 and kappa = (3/4 - 3/8) / (5/8) = 0.6."""
    pair = cohen_kappa(FIRST, SECOND)

    assert (pair.n, pair.observed, pair.expected) == (4, 0.75, 0.375)
    assert pair.value == pytest.approx(0.6)
    assert pair.value == pytest.approx(cohen_kappa_score(FIRST, SECOND))


def test_kappa_is_undefined_without_items_or_without_chance_to_beat() -> None:
    assert cohen_kappa([], []).value is None and cohen_kappa([], []).n == 0
    # Both gave one and the same label to every item: p_e is 1.
    same = cohen_kappa([INT, INT, INT], [INT, INT, INT])
    assert (same.value, same.observed, same.expected, same.n) == (None, 1.0, 1.0, 3)
    with pytest.raises(ValueError, match="same items"):
        cohen_kappa([INT], [INT, U])


def test_kappa_of_opposed_raters_is_negative() -> None:
    assert cohen_kappa([INT, D], [D, INT]).value == pytest.approx(-1.0)


def test_alpha_worked_example() -> None:
    """Units (INT, INT), (INT, D), (D, D), (D, D): n = 8 values, n_I = 3, n_D = 5, two
    off-diagonal coincidences: alpha = 1 - 7 * 2 / (2 * 3 * 5) = 16/30."""
    figure = krippendorff_alpha({"a": [INT, INT], "b": [INT, D], "c": [D, D], "d": [D, D]})

    assert figure.n == 4
    assert figure.value == pytest.approx(16 / 30)


def test_alpha_is_one_for_identical_raters() -> None:
    units = {"a": [INT, INT], "b": [U, U], "c": [D, D], "d": [INT, INT]}

    assert krippendorff_alpha(units).value == pytest.approx(1.0)


def test_alpha_is_undefined_without_variation_or_pairable_items() -> None:
    assert krippendorff_alpha({"a": [INT, INT], "b": [INT, INT]}).value is None
    assert krippendorff_alpha({"a": [INT]}).value is None
    assert krippendorff_alpha({}).n == 0


def test_alpha_takes_items_with_three_readings() -> None:
    """Each pair within an item weighs 1/(m - 1): three equal readings agree fully."""
    units = {"a": [INT, INT, INT], "b": [D, D, D], "c": [INT, INT, D]}

    figure = krippendorff_alpha(units)

    assert figure.n == 3
    assert figure.value is not None and 0 < figure.value < 1


def test_the_confusion_is_first_reading_against_second() -> None:
    table = confusion({"a": [INT, U], "b": [D, D], "c": [INT, INT], "d": [U]})

    assert table.labels == LABELS
    assert table.n == 3
    index = {label: position for position, label in enumerate(LABELS)}
    assert table.matrix[index[INT]][index[U]] == 1
    assert table.matrix[index[U]][index[INT]] == 0
    assert table.matrix[index[D]][index[D]] == 1
    assert sum(map(sum, table.matrix)) == 3


def test_kappa_by_pair_reads_the_items_each_pair_shares() -> None:
    """Three annotators, two per item: each pair is measured on its own items, in the
    order of the annotators' ids."""
    ratings = [
        Rating("1", "ann", INT),
        Rating("1", "bob", INT),
        Rating("2", "ann", D),
        Rating("2", "bob", U),
        Rating("3", "cat", INT),
        Rating("3", "ann", INT),
        Rating("4", "bob", D),  # alone: no pair
    ]

    pairs = kappa_by_pair(units_of(ratings))

    assert [(p.annotators, p.n) for p in pairs] == [(("ann", "bob"), 2), (("ann", "cat"), 1)]
    result = agreement(ratings)
    assert (result.items, result.annotators) == (3, 3)
    assert result.raw.value == pytest.approx(2 / 3) and result.raw.n == 3
    assert result.confusion.n == 3


def test_an_item_annotated_twice_by_one_person_makes_no_pair() -> None:
    assert kappa_by_pair(units_of([Rating("1", "ann", INT), Rating("1", "ann", D)])) == ()


@given(
    st.lists(st.tuples(st.sampled_from(LABELS), st.sampled_from(LABELS)), min_size=1, max_size=60)
)
def test_kappa_equals_scikit_learns(labelled: list[tuple[str, str]]) -> None:
    first = [a for a, _ in labelled]
    second = [b for _, b in labelled]

    ours = cohen_kappa(first, second)

    if ours.value is None:  # undefined: both gave one same label throughout
        assert ours.expected == 1.0 and len(set(first) | set(second)) == 1
        return
    assert ours.value == pytest.approx(
        cohen_kappa_score(first, second, labels=list(LABELS)), abs=1e-12
    )
    assert -1.0 <= ours.value <= 1.0


@given(st.lists(st.sampled_from(LABELS), min_size=2, max_size=40))
def test_identical_raters_agree_fully(labels: list[str]) -> None:
    units = {str(index): [label, label] for index, label in enumerate(labels)}

    assert raw_agreement(units).value == 1.0
    alpha = krippendorff_alpha(units).value
    if len(set(labels)) > 1:
        assert alpha == pytest.approx(1.0)
    else:
        assert alpha is None

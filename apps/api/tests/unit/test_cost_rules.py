"""The cost rules (`domain/costs.py`, ADR-0033): what a policy's decisions cost, and the
threshold or band a set of scored items chooses.

Worked examples first, then properties over random items (hypothesis): the chosen
threshold has the least loss among the candidates (and no threshold in [0, 1] does
better), scaling both costs leaves the choice alone, and at equal costs the loss
choice is the accuracy choice on the stop-or-continue items.
"""

from __future__ import annotations

from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from intentguard.domain.costs import (
    Costs,
    Guarded,
    Item,
    Objective,
    Outcome,
    PolicyChoice,
    analytic_threshold,
    candidates,
    decide,
    exact,
    holds,
    item_costs,
    outcome_of,
    select_band,
    select_threshold,
    tally,
    three_way,
    two_way,
)
from intentguard.domain.decisions import PolicyParams, engine_decision, label_for_score
from intentguard.domain.labels import Label

INT, UNC, DIS = Label.INTERESTED, Label.UNCERTAIN, Label.DISENGAGED
LOSS, ACCURACY = Objective.EXPECTED_LOSS, Objective.ACCURACY


def _opt_out(gold: Label, score: float = 0.15) -> Item:
    return Item(gold, score, guard_label=DIS, opt_out=True)


def _bare(gold: Label) -> Item:
    return Item(gold, 0.5, guard_label=UNC)


# Two interested, two disengaged, judged by the model; one opt-out of an interested
# customer and one bare reply, which no threshold moves.
ITEMS = [
    Item(INT, 0.8),
    Item(INT, 0.3),
    Item(DIS, 0.2),
    Item(DIS, 0.6),
    _opt_out(INT),
    _bare(DIS),
]


def test_a_false_stop_and_a_false_continue_are_the_published_metrics_errors() -> None:
    result = tally(ITEMS, two_way(0.5))

    # 0.3 (interested) stops and the opt-out stops an interested item: two false stops;
    # 0.6 (disengaged) continues: one false continue; the bare reply is a review.
    assert (result.false_stop, result.false_continue, result.review) == (2, 1, 1)
    assert result.correct == 2  # 0.8 continued, 0.2 stopped
    assert result.guarded == Guarded(n=2, false_stop=1, false_continue=0, review=1)


def test_the_loss_is_the_costs_of_the_errors_and_reviews_over_the_items() -> None:
    result = tally(ITEMS, two_way(0.5))
    costs = Costs(false_stop=5, false_continue=1, review=0.1)

    assert result.loss(costs) == (5 * 2 + 1 * 1 + Fraction(1, 10) * 1) / 6
    assert sum(item_costs(ITEMS, two_way(0.5), costs)) / len(ITEMS) == result.loss(costs)


def test_candidates_are_0_1_and_the_midpoints_of_the_model_judged_scores() -> None:
    # The opt-out's 0.15 and the bare reply's 0.5 move nothing: they are no candidates.
    assert candidates(ITEMS) == (
        Fraction(0),
        Fraction(1, 4),
        Fraction(9, 20),
        Fraction(7, 10),
        Fraction(1),
    )
    assert candidates([Item(INT, 0.4), Item(DIS, 0.4)]) == (Fraction(0), Fraction(1))


@pytest.mark.parametrize("threshold", [0.0, 0.25, 0.45, 0.7, 1.0])
def test_a_guard_keeps_its_decision_under_every_threshold(threshold: float) -> None:
    for params in (two_way(threshold), three_way(0.0, threshold)):
        assert outcome_of(decide(_opt_out(INT, 0.01), params)) == Outcome.STOP
        assert outcome_of(decide(_bare(INT), params)) == Outcome.REVIEW


def test_the_threshold_follows_the_costs() -> None:
    """1:1 ties 0.25 (one false continue) with 0.7 (one false stop): the tie goes to the
    one nearest 0.5. From 2:1 on, a false stop costs more, and 0.25 is chosen."""
    chosen = {ratio: select_threshold(ITEMS, Costs(ratio, 1), LOSS) for ratio in (1, 2, 5, 10)}

    assert {ratio: choice.params.threshold for ratio, choice in chosen.items()} == {
        1: 0.7,
        2: 0.25,
        5: 0.25,
        10: 0.25,
    }
    assert chosen[1].tied == 2 and chosen[2].tied == 1
    assert chosen[1].params == PolicyParams(0.7, 0.7, 0.7)  # two-way: no band
    # The accuracy choice ignores the costs: 0.25 and 0.7 make as many errors.
    assert select_threshold(ITEMS, Costs(10, 1), ACCURACY).params.threshold == 0.7


def test_a_tie_goes_to_the_candidate_nearest_one_half_then_the_lower() -> None:
    # 0.4 and 0.6 are equally near 0.5 and every candidate costs the same: 0.4.
    items = [Item(UNC, 0.3), Item(UNC, 0.5), Item(UNC, 0.7)]
    assert candidates(items) == (Fraction(0), Fraction(2, 5), Fraction(3, 5), Fraction(1))
    assert select_threshold(items, Costs(1, 1), LOSS).params.threshold == 0.4
    assert select_threshold(items, Costs(1, 1), LOSS).tied == 4


def test_losses_are_compared_exactly() -> None:
    """Three reviews at 0.1 cost what one false continue at 0.3 costs: a tie on paper,
    which floats (0.30000000000000004 against 0.3) would break."""
    items = [Item(DIS, 0.5), Item(DIS, 0.5), Item(DIS, 0.5)]
    reviewed = tally(items, three_way(0.0, 1.0))
    continued = tally([Item(DIS, 0.9), Item(DIS, 0.1), Item(DIS, 0.1)], two_way(0.5))

    costs = Costs(false_stop=1, false_continue=0.3, review=0.1)
    assert 0.1 * 3 != 0.3
    assert (reviewed.review, continued.false_continue) == (3, 1)
    assert reviewed.loss_total(costs) == continued.loss_total(costs) == Fraction(3, 10)


def test_a_band_sends_the_unsure_middle_to_review_when_a_review_is_cheap() -> None:
    choice = select_band(ITEMS, Costs(5, 1, 0.1), LOSS)

    # 0.3 and 0.6 go to review at 0.1 each, instead of a false stop at 5 or a false
    # continue at 1; the threshold sits at review_high.
    assert choice.params == PolicyParams(threshold=0.7, review_low=0.25, review_high=0.7)
    assert (choice.tally.false_stop, choice.tally.false_continue, choice.tally.review) == (1, 0, 3)
    # With reviews dear the band closes into a two-way policy.
    closed = select_band(ITEMS, Costs(5, 1, 10), LOSS)
    assert closed.params.review_low == closed.params.review_high == 0.25


@pytest.mark.parametrize(
    ("ratio", "threshold"),
    [(1, 1 / 2), (2, 1 / 3), (5, 1 / 6), (10, 1 / 11)],
)
def test_the_analytic_threshold(ratio: int, threshold: float) -> None:
    assert analytic_threshold(Costs(ratio, 1)) == threshold


def test_costs_are_finite_and_never_negative() -> None:
    for bad in ((-1, 1, 0), (1, float("inf"), 0), (1, 1, float("nan"))):
        with pytest.raises(ValueError, match="finite number of 0 or more"):
            Costs(*bad)
    with pytest.raises(ValueError, match="needs a false stop or a false continue"):
        analytic_threshold(Costs(0, 0))
    with pytest.raises(ValueError, match="at least one item"):
        tally([], two_way(0.5)).loss(Costs(1, 1))


def test_a_choice_holds_only_its_own_numbers() -> None:
    chosen = [PolicyChoice(two_way(0.25), Costs(5, 1), "calibrated")]

    assert holds(chosen, two_way(0.25), Costs(5, 1), "calibrated")
    assert not holds(chosen, two_way(0.25), Costs(5, 1), "raw")
    assert not holds(chosen, two_way(0.25), Costs(10, 2), "calibrated")  # same ratio, not costs
    assert not holds(chosen, PolicyParams(0.25, 0.2, 0.3), Costs(5, 1), "calibrated")
    assert not holds(chosen, two_way(0.25), Costs(5, 1, 0.1), "calibrated")


# ---- properties ------------------------------------------------------------------------

GOLDS = st.sampled_from([INT, UNC, DIS])
SCORES = st.integers(0, 1000).map(lambda k: k / 1000)  # three digits, as a run stores them


@st.composite
def _items(draw: st.DrawFn, golds: st.SearchStrategy[Label] = GOLDS) -> Item:
    gold = draw(golds)
    guard = draw(st.sampled_from([None, None, None, "opt_out", "bare_reply"]))
    if guard == "opt_out":
        return _opt_out(gold, draw(st.integers(0, 150).map(lambda k: k / 1000)))
    if guard == "bare_reply":
        return _bare(gold)
    return Item(gold, draw(SCORES))


ITEM_LISTS = st.lists(_items(), min_size=1, max_size=12)
STOP_OR_CONTINUE = st.lists(_items(st.sampled_from([INT, DIS])), min_size=1, max_size=12)
COSTS = st.builds(Costs, st.integers(0, 20), st.integers(0, 20), st.integers(0, 5))
OBJECTIVES = st.sampled_from(list(Objective))


def _value(items: list[Item], params: PolicyParams, costs: Costs, objective: Objective) -> Fraction:
    result = tally(items, params)
    return result.loss(costs) if objective == LOSS else Fraction(-result.correct)


@settings(max_examples=150, deadline=None)
@given(items=ITEM_LISTS, costs=COSTS, objective=OBJECTIVES)
def test_the_chosen_threshold_is_the_best_candidate_by_the_tie_rule(
    items: list[Item], costs: Costs, objective: Objective
) -> None:
    choice = select_threshold(items, costs, objective)
    values = {t: _value(items, two_way(float(t)), costs, objective) for t in candidates(items)}
    best = min(values.values())

    assert Fraction(repr(choice.params.threshold)) in values
    assert _value(items, choice.params, costs, objective) == best
    tied = [t for t, value in values.items() if value == best]
    assert choice.tied == len(tied)
    assert Fraction(repr(choice.params.threshold)) == min(
        tied, key=lambda t: (abs(t - Fraction(1, 2)), t)
    )
    assert choice.params.review_low == choice.params.threshold == choice.params.review_high


@settings(max_examples=40, deadline=None)
@given(items=ITEM_LISTS, costs=COSTS)
def test_no_threshold_in_0_to_1_has_less_loss_than_the_chosen_one(
    items: list[Item], costs: Costs
) -> None:
    """Scores have three digits, so a threshold every 0.0005 meets every way of
    splitting them: the candidates miss none."""
    chosen = select_threshold(items, costs, LOSS).tally.loss(costs)

    assert all(tally(items, two_way(k / 2000)).loss(costs) >= chosen for k in range(0, 2001, 1))


@settings(max_examples=60, deadline=None)
@given(items=st.lists(_items(), min_size=1, max_size=8), costs=COSTS, objective=OBJECTIVES)
def test_the_chosen_band_is_the_best_pair_by_the_tie_rule(
    items: list[Item], costs: Costs, objective: Objective
) -> None:
    choice = select_band(items, costs, objective)
    points = candidates(items)
    values = {
        (low, high): _value(items, three_way(float(low), float(high)), costs, objective)
        for i, low in enumerate(points)
        for high in points[i:]
    }
    best = min(values.values())
    half = Fraction(1, 2)
    expected = min(
        (pair for pair, value in values.items() if value == best),
        key=lambda pair: (abs(pair[0] - half) + abs(pair[1] - half), pair[0], pair[1]),
    )

    assert _value(items, choice.params, costs, objective) == best
    assert (
        Fraction(repr(choice.params.review_low)),
        Fraction(repr(choice.params.review_high)),
    ) == expected
    assert choice.params.threshold == choice.params.review_high
    # The two-way policies are bands too: a band never does worse on its objective.
    two = select_threshold(items, costs, objective)
    assert best <= _value(items, two.params, costs, objective)


@settings(max_examples=150, deadline=None)
@given(items=ITEM_LISTS, costs=COSTS, factor=st.integers(1, 1000))
def test_scaling_both_costs_leaves_the_choice_alone(
    items: list[Item], costs: Costs, factor: int
) -> None:
    scaled = Costs(costs.false_stop * factor, costs.false_continue * factor, costs.review * factor)

    assert (
        select_threshold(items, scaled, LOSS).params == select_threshold(items, costs, LOSS).params
    )
    if len(items) <= 8:
        assert select_band(items, scaled, LOSS).params == select_band(items, costs, LOSS).params


@settings(max_examples=200, deadline=None)
@given(items=STOP_OR_CONTINUE, cost=st.integers(1, 50))
def test_at_equal_costs_the_loss_choice_is_the_accuracy_choice(
    items: list[Item], cost: int
) -> None:
    """On the stop-or-continue items, a two-way policy's loss at `C_FS = C_FC` is its
    errors times that cost; only a bare reply reviews, under every threshold alike."""
    by_loss = select_threshold(items, Costs(cost, cost), LOSS)
    by_accuracy = select_threshold(items, Costs(cost, cost), ACCURACY)

    assert by_loss.params == by_accuracy.params
    assert by_loss.tied == by_accuracy.tied


@settings(max_examples=200, deadline=None)
@given(item=_items(), low=SCORES, high=SCORES)
def test_an_item_is_decided_as_the_engine_decides_it(item: Item, low: float, high: float) -> None:
    low, high = min(low, high), max(low, high)
    params = three_way(low, high)
    label = (
        item.guard_label if item.guard_label is not None else label_for_score(item.score, params)
    )

    assert decide(item, params) == engine_decision(label, item.score, params, opt_out=item.opt_out)


def test_an_item_is_a_finite_score_in_0_to_1_and_an_opt_out_is_a_guards() -> None:
    for score in (1.5, -0.1, float("nan")):
        with pytest.raises(ValueError, match="finite number in"):
            Item(INT, score)
    with pytest.raises(ValueError, match="an opt-out is a guard's decision"):
        Item(INT, 0.1, opt_out=True)
    for value in (float("inf"), True):
        with pytest.raises(ValueError, match="expected a finite number"):
            exact(value)
    assert exact(0.1) == Fraction(1, 10)

"""Splitting a dataset version's items (ADR-0029): seeded and stratified, balanced for
the whole version, groups and copies and near-duplicates whole, pins never broken, the
rounding mended when it strays, and the near-duplicate and containment relations found
without comparing every pair."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import replace
from fractions import Fraction
from itertools import combinations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from intentguard.domain.near_duplicates import (
    MIN_CONTAINED_TOKENS,
    MIN_CORPUS_TOKENS,
    Overlaps,
    contained,
    copies_a_line,
    covers,
    near_duplicates,
    overlaps,
    tokens,
)
from intentguard.domain.splits import (
    BRIDGE,
    PIN_CONFLICT,
    SHARES,
    SplitCandidate,
    _augment,
    _rebalance,
    _Rounding,
    components,
    plan_splits,
)

SPLITS = ("train", "val", "test")


def _singletons(count: int, stratum: str = "clear_interest") -> list[SplitCandidate]:
    return [SplitCandidate(f"{stratum}-{n:03d}", stratum) for n in range(count)]


def _splits(items: list[SplitCandidate], seed: int, **kw: object) -> dict[str, str]:
    plan = plan_splits(items, seed=seed, **kw)  # type: ignore[arg-type]
    assert plan.excluded == {}
    return dict(plan.splits)


def test_the_same_items_and_seed_give_the_same_splits_in_any_order() -> None:
    items = _singletons(40) + _singletons(25, "not_now")
    shuffled = items[1::2] + items[::2]

    first = _splits(items, 11)

    assert _splits(shuffled, 11) == first
    assert _splits(items, 12) != first  # another seed, another draw


def test_each_stratum_is_split_40_30_30_as_rounding_allows() -> None:
    items = _singletons(50) + _singletons(20, "opt_out") + _singletons(7, "thin_reply")

    splits = _splits(items, 3)

    for stratum, size in (("clear_interest", 50), ("opt_out", 20), ("thin_reply", 7)):
        counts = Counter(splits[c.key] for c in items if c.stratum == stratum)
        for split, share in SHARES:
            assert math.floor(share * size) <= counts[split] <= math.ceil(share * size)
    total = Counter(splits.values())
    assert all(abs(total[split] - share * len(items)) < 1 for split, share in SHARES)


@pytest.mark.parametrize("size", [1, 2, 3, 4, 5])
def test_many_tiny_strata_favour_no_split(size: int) -> None:
    """Ten strata of one used to go all to test, ten of two left train empty."""
    items = [SplitCandidate(f"s{s:02d}-{n}", f"s{s:02d}") for s in range(10) for n in range(size)]

    total = Counter(_splits(items, 1).values())

    assert total == {"test": 4 * size, "val": 3 * size, "train": 3 * size}


@settings(max_examples=300)
@given(
    st.lists(st.integers(min_value=1, max_value=9), min_size=1, max_size=40),
    st.integers(min_value=0, max_value=2**31 - 1),
)
def test_the_version_stays_within_one_item_and_each_stratum_rounds(
    sizes: list[int], seed: int
) -> None:
    items = [
        SplitCandidate(f"s{k:02d}-{n}", f"s{k:02d}")
        for k, size in enumerate(sizes)
        for n in range(size)
    ]

    splits = _splits(items, seed)

    total = Counter(splits.values())
    for split, share in SHARES:
        assert abs(total[split] - share * len(items)) < 1, (split, total)
    for k, size in enumerate(sizes):
        counts = Counter(splits[f"s{k:02d}-{n}"] for n in range(size))
        for split, share in SHARES:
            assert math.floor(share * size) <= counts[split] <= math.ceil(share * size)


def test_items_joined_by_group_text_or_near_duplicate_share_a_split() -> None:
    items = [
        SplitCandidate("a", "s", group="customer:1"),
        SplitCandidate("b", "s", group="customer:1"),
        SplitCandidate("c", "s", hashes=frozenset({"h1"})),
        SplitCandidate("d", "s", hashes=frozenset({"h1", "h2"})),
        SplitCandidate("e", "s", hashes=frozenset({"h2"})),
        SplitCandidate("f", "s"),
        SplitCandidate("g", "s"),
    ]

    joined = components(items, near_pairs=[("f", "g"), ("x", "f")])  # "x" is unknown

    assert [[c.key for c in component] for component in joined] == [
        ["a", "b"],
        ["c", "d", "e"],
        ["f", "g"],
    ]


def test_a_new_item_joined_to_a_pinned_item_follows_it() -> None:
    items = [
        SplitCandidate("old", "s", group="customer:1", earlier="val"),
        SplitCandidate("new", "s", group="customer:1"),
    ]

    assert _splits(items, 5) == {"old": "val", "new": "val"}


def test_an_item_with_two_pins_is_left_out() -> None:
    """An earlier version put it in train, and its text is now in a registered test
    split: it can keep neither, so it is left out, and nothing moves."""
    plan = plan_splits(
        [SplitCandidate("x", "s", pins=frozenset({"test"}), earlier="train"), *_singletons(3)],
        seed=1,
    )

    assert plan.excluded == {"x": PIN_CONFLICT}
    assert "x" not in plan.splits and len(plan.splits) == 3


def test_a_customer_keeps_its_earlier_split_and_only_a_new_probe_copy_is_left_out() -> None:
    """Six calls an earlier version put in train, then a new call copying a probe line
    (pinned to test): the six keep train, the copy alone is left out, and the
    customer's other new call follows train."""
    earlier = [
        SplitCandidate(f"old-{n}", "s", group="customer:1", earlier="train") for n in range(6)
    ]
    copy = SplitCandidate("copy", "s", group="customer:1", pins=frozenset({"test"}))
    fresh = SplitCandidate("fresh", "s", group="customer:1")

    plan = plan_splits([*earlier, copy, fresh], seed=0)

    assert plan.excluded == {"copy": PIN_CONFLICT}
    assert plan.splits == {**{c.key: "train" for c in earlier}, "fresh": "train"}


def test_earlier_versions_outrank_any_number_of_text_pins() -> None:
    group = [
        SplitCandidate("old", "s", group="customer:1", earlier="val"),
        SplitCandidate("p1", "s", group="customer:1", pins=frozenset({"test"})),
        SplitCandidate("p2", "s", group="customer:1", pins=frozenset({"test"})),
    ]

    plan = plan_splits(group, seed=0)

    assert plan.splits == {"old": "val"}
    assert plan.excluded == {"p1": PIN_CONFLICT, "p2": PIN_CONFLICT}


def test_after_a_merge_the_split_most_earlier_items_hold_wins_and_ties_go_to_test() -> None:
    """Customers merged after an earlier version put them in two splits."""
    merged = [
        SplitCandidate("a", "s", group="customer:1", earlier="train"),
        SplitCandidate("b", "s", group="customer:1", earlier="train"),
        SplitCandidate("c", "s", group="customer:1", earlier="test"),
        SplitCandidate("d", "s", group="customer:1"),
    ]

    majority = plan_splits(merged, seed=0)
    tie = plan_splits([merged[0], merged[2], merged[3]], seed=0)

    assert majority.splits == {"a": "train", "b": "train", "d": "train"}
    assert majority.excluded == {"c": PIN_CONFLICT}
    assert tie.splits == {"c": "test", "d": "test"}
    assert tie.excluded == {"a": PIN_CONFLICT}


def test_without_earlier_versions_more_pinned_items_win_and_ties_go_to_test() -> None:
    """One customer's probe copy and two training-line copies, none in an earlier
    version: train holds more, so the probe copy is left out; one each, test wins."""
    group = [
        SplitCandidate("probe", "s", group="customer:1", pins=frozenset({"test"})),
        SplitCandidate("clear-1", "s", group="customer:1", pins=frozenset({"train"})),
        SplitCandidate("clear-2", "s", group="customer:1", pins=frozenset({"train"})),
    ]

    more = plan_splits(group, seed=0)
    tie = plan_splits(group[:2], seed=0)

    assert more.splits == {"clear-1": "train", "clear-2": "train"}
    assert more.excluded == {"probe": PIN_CONFLICT}
    assert tie.splits == {"probe": "test"}
    assert tie.excluded == {"clear-1": PIN_CONFLICT}


def _clusters_and_a_bridge() -> tuple[list[SplitCandidate], tuple[tuple[str, str], ...]]:
    """Six items an earlier version put in train and three it put in test, each cluster
    near-duplicates of each other but not of the other cluster, and one new item that is
    a near-duplicate of every one of them."""
    shared = [f"shared{n}" for n in range(15)]
    own_a, own_b = [f"alpha{n}" for n in range(5)], [f"beta{n}" for n in range(5)]
    words = {
        **{f"a{n}": frozenset(shared + own_a) for n in range(6)},
        **{f"b{n}": frozenset(shared + own_b) for n in range(3)},
        "new": frozenset(shared + own_a + own_b),
    }
    found = overlaps(words)
    assert ("a0", "new") in found.near and ("b0", "new") in found.near
    assert ("a0", "b0") not in found.near
    items = [
        *(SplitCandidate(f"a{n}", "s", earlier="train") for n in range(6)),
        *(SplitCandidate(f"b{n}", "s", earlier="test") for n in range(3)),
        SplitCandidate("new", "s"),
    ]
    return items, found.near


def test_a_new_item_joining_two_settled_clusters_is_left_out_as_a_bridge() -> None:
    """It would merge six train items and three test items into one component, which
    would cost the three; an item that carries no pin goes first."""
    items, near = _clusters_and_a_bridge()

    plan = plan_splits(items, seed=1, near_pairs=near)

    assert plan.excluded == {"new": BRIDGE}
    assert plan.splits == {
        **{f"a{n}": "train" for n in range(6)},
        "b0": "test",
        "b1": "test",
        "b2": "test",
    }


def test_a_chain_between_two_splits_loses_one_end_only() -> None:
    """A chain of three new items from a train item to a test item: each end is joined
    to one split, so only one end must go (ties to test: the train end), and the rest
    of the chain follows the test item."""
    items = [
        SplitCandidate("p", "s", earlier="train"),
        SplitCandidate("u1", "s"),
        SplitCandidate("u2", "s"),
        SplitCandidate("u3", "s"),
        SplitCandidate("q", "s", earlier="test"),
    ]
    near = [("p", "u1"), ("u1", "u2"), ("u2", "u3"), ("q", "u3")]

    plan = plan_splits(items, seed=2, near_pairs=near)

    assert plan.excluded == {"u1": BRIDGE}
    assert plan.splits == {"p": "train", "q": "test", "u2": "test", "u3": "test"}


def test_new_items_joining_clusters_settled_alike_or_one_merged_cluster_stay() -> None:
    """Joined to two train clusters, a new item follows train. A merged customer's new
    call is joined to its train and test calls, which are one cluster settled in test
    (a tie): the call follows test, and only the train call is left out."""
    alike = plan_splits(
        [
            SplitCandidate("p1", "s", earlier="train"),
            SplitCandidate("p2", "s", pins=frozenset({"train"})),
            SplitCandidate("u", "s"),
        ],
        seed=0,
        near_pairs=[("p1", "u"), ("p2", "u")],
    )
    merged = plan_splits(
        [
            SplitCandidate("old-train", "s", group="customer:1", earlier="train"),
            SplitCandidate("old-test", "s", group="customer:1", earlier="test"),
            SplitCandidate("new", "s", group="customer:1"),
        ],
        seed=0,
    )

    assert (alike.excluded, alike.splits) == ({}, {"p1": "train", "p2": "train", "u": "train"})
    assert merged.excluded == {"old-train": PIN_CONFLICT}
    assert merged.splits == {"old-test": "test", "new": "test"}


def test_an_item_barred_from_test_is_never_dealt_there() -> None:
    """Another dataset of the organization trains on these texts."""
    items = [SplitCandidate(f"x{n}", "s", barred_from_test=True) for n in range(12)]

    splits = _splits([*items, *_singletons(8)], 3)

    assert {splits[c.key] for c in items} <= {"train", "val"}


def test_a_barred_item_that_cannot_keep_out_of_test_is_left_out() -> None:
    """Pinned to test and barred from it, or joined to a test item: it is left out, and
    the test item stays."""
    plan = plan_splits(
        [
            SplitCandidate("both", "s", pins=frozenset({"test"}), barred_from_test=True),
            SplitCandidate("tested", "s", group="customer:1", earlier="test"),
            SplitCandidate("trained-elsewhere", "s", group="customer:1", barred_from_test=True),
        ],
        seed=0,
    )

    assert plan.excluded == {"both": PIN_CONFLICT, "trained-elsewhere": PIN_CONFLICT}
    assert plan.splits == {"tested": "test"}


def test_each_item_needs_its_own_key() -> None:
    with pytest.raises(ValueError, match="its own key"):
        plan_splits([SplitCandidate("a", "s"), SplitCandidate("a", "t")], seed=0)


candidates = st.lists(
    st.builds(
        SplitCandidate,
        key=st.text(alphabet="abcdefgh", min_size=1, max_size=4),
        stratum=st.sampled_from(["clear_interest", "not_now", "INTERESTED", "DISENGAGED"]),
        group=st.sampled_from(["", "", "customer:1", "customer:2", "customer:3"]),
        hashes=st.frozensets(st.sampled_from(["h1", "h2", "h3", "h4"]), max_size=2),
        pins=st.sampled_from(
            [
                frozenset(),
                frozenset(),
                frozenset(),
                frozenset({"train"}),
                frozenset({"test"}),
                frozenset({"train", "test"}),
            ]
        ),
        earlier=st.sampled_from(["", "", "", "train", "val", "test"]),
        barred_from_test=st.sampled_from([False, False, False, True]),
    ),
    max_size=30,
    unique_by=lambda c: c.key,
)
pairs_of_keys = st.lists(
    st.tuples(
        st.text(alphabet="abcdefgh", min_size=1, max_size=4),
        st.text(alphabet="abcdefgh", min_size=1, max_size=4),
    ),
    max_size=10,
)


@settings(max_examples=300)
@given(candidates, pairs_of_keys, st.integers(min_value=0, max_value=2**31 - 1))
def test_pins_are_kept_or_left_out_and_components_stay_whole(
    items: list[SplitCandidate], near: list[tuple[str, str]], seed: int
) -> None:
    plan = plan_splits(items, seed=seed, near_pairs=near)

    assert set(plan.splits) | set(plan.excluded) == {c.key for c in items}
    assert not set(plan.splits) & set(plan.excluded)
    assert set(plan.splits.values()) <= set(SPLITS)
    for candidate in items:  # nothing pinned moves, nothing barred is tested
        if candidate.key in plan.splits:
            assert candidate.takes(plan.splits[candidate.key])
    kept = [c for c in items if c.key in plan.splits]
    for component in components(kept, near):
        assert len({plan.splits[c.key] for c in component}) == 1
    bridges = {key for key, reason in plan.excluded.items() if reason == BRIDGE}
    assert not any(c.held for c in items if c.key in bridges)  # bridges are unpinned
    left = [c for c in items if not c.conflicted and c.key not in bridges]
    for component in components(left, near):
        pinned = [c for c in component if c.held]
        if not pinned:
            assert all(c.key in plan.splits for c in component)
            continue
        (split,) = {plan.splits[c.key] for c in component if c.key in plan.splits}
        earlier = Counter(c.earlier for c in component if c.earlier)
        held = earlier or Counter(next(iter(c.held)) for c in pinned)
        assert held[split] == max(held.values())  # earlier versions first, then most
        for candidate in component:  # only what cannot take that split is left out
            assert (candidate.key in plan.excluded) == (not candidate.takes(split))
            if candidate.held and candidate.key in plan.excluded:
                assert any(other.held != candidate.held for other in pinned)


@settings(max_examples=100)
@given(candidates, st.integers(min_value=0, max_value=1000))
def test_the_draw_ignores_the_order_items_come_in(items: list[SplitCandidate], seed: int) -> None:
    assert plan_splits(list(reversed(items)), seed=seed) == plan_splits(items, seed=seed)


# ---- near-duplicates ------------------------------------------------------------------------

PUNCTUATED = [
    ("Customer: No thanks, not interested.", "no thanks not interested"),
    ("Customer: Please stop calling me!", "please stop calling me"),
    (
        "Customer: Send the forms tonight, I will sign tomorrow.",
        "send the forms tonight i will sign tomorrow",
    ),
    ("Customer: Maybe next month, call me then.", "Maybe next month call me then"),
    (
        "Customer: The rate looks fine, but the paperwork scares me.",
        "the rate looks fine but the paperwork scares me",
    ),
    ("Customer: Thursday at four works for me.", "Thursday at four works for me"),
]
CONTAINED = [
    ("Not interested thanks", "Not interested thanks please do not call me again about this offer"),
    ("Call me tomorrow", "Call me tomorrow after lunch when the kids are at school and I can talk"),
    ("Send the details", "Send the details by email tonight and post a printed copy to my office"),
    ("Sounds good to me", "Sounds good to me but I need to check the numbers with my accountant"),
]


@pytest.mark.parametrize(("a", "b"), PUNCTUATED)
def test_punctuation_case_and_speaker_labels_do_not_hide_a_copy(a: str, b: str) -> None:
    assert tokens(a) == tokens(b)
    assert near_duplicates(tokens(a), tokens(b))


@pytest.mark.parametrize(("short", "long"), CONTAINED)
def test_a_text_inside_another_is_contained_not_a_near_duplicate(short: str, long: str) -> None:
    assert len(tokens(short)) >= MIN_CONTAINED_TOKENS
    assert contained(tokens(short), tokens(long))
    assert not near_duplicates(tokens(short), tokens(long))
    assert overlaps({"long": tokens(long), "short": tokens(short)}) == Overlaps(
        near=(), contained=(("short", "long"),)
    )


def test_one_word_more_is_still_a_near_duplicate() -> None:
    a = tokens("Please send the forms tonight")
    b = tokens("Customer: Please send the forms tonight, thanks.")

    assert near_duplicates(a, b) and not contained(a, b)
    assert overlaps({"a": a, "b": b}) == Overlaps(near=(("a", "b"),), contained=())


def test_below_the_minimum_a_covered_text_is_neither() -> None:
    """A bare reply sits inside half the calls: it is a near-duplicate only of itself,
    and too short for its containment to be reported."""
    long = tokens("Customer: Yes. Customer: Sure, send me everything you have today.")

    assert covers(tokens("Customer: Yes."), long)
    assert not near_duplicates(tokens("Customer: Yes."), long)
    assert not contained(tokens("Customer: Yes."), long)
    assert near_duplicates(tokens("Customer: Yes."), tokens("customer: yes!"))
    assert not covers(frozenset(), long)


def test_a_text_that_copies_a_corpus_line_is_caught() -> None:
    line = tokens("Not now please, call me back sometime next quarter.")

    assert copies_a_line(
        tokens("Customer: Not now please - call me back sometime next quarter!"), [line]
    )
    assert not copies_a_line(tokens("Customer: Not now."), [tokens("Sounds good, sign me up")])


@pytest.mark.parametrize("reply", ["Not right now", "Maybe call me again", "Call me next quarter"])
def test_a_short_reply_never_copies_a_corpus_line(reply: str) -> None:
    """Below five tokens a reply is too common to be a copy: the line covers it, and
    so would lines of both corpora."""
    line = tokens("Not right now, maybe call me again next quarter.")

    assert len(tokens(reply)) < MIN_CORPUS_TOKENS and covers(tokens(reply), line)
    assert not copies_a_line(tokens(reply), [line])


words = st.sampled_from(["yes", "no", "send", "call", "me", "later", "price", "plan", "busy"])


@settings(max_examples=150)
@given(
    st.dictionaries(
        st.text(alphabet="pqrst", min_size=1, max_size=3),
        st.frozensets(words, max_size=6),
        max_size=14,
    )
)
def test_the_prefix_filter_finds_every_pair_a_full_comparison_finds(
    token_sets: dict[str, frozenset[str]],
) -> None:
    keys = sorted(token_sets)
    near = [
        (a, b) for a, b in combinations(keys, 2) if near_duplicates(token_sets[a], token_sets[b])
    ]
    inside = [
        (a, b) for a in keys for b in keys if a != b and contained(token_sets[a], token_sets[b])
    ]

    assert overlaps(token_sets) == Overlaps(near=tuple(near), contained=tuple(inside))


# ---- mending the rounding -------------------------------------------------------------------


def _rounding(sizes: dict[str, int], remainders: dict[str, tuple[str, ...]]) -> _Rounding:
    """A rounding each stratum of which is valid: at its floors, plus its remainders."""
    rounding = _Rounding.at_floors(sizes)
    for stratum, splits in remainders.items():
        for split in splits:
            assert rounding.takes(stratum, split)
            rounding.give(stratum, split)
    assert all(sum(rounding.room[s].values()) == size for s, size in sizes.items())
    return rounding


def _within_one(rounding: _Rounding) -> bool:
    return all(
        math.floor(goal) <= rounding.given[split] <= math.ceil(goal)
        for split, goal in rounding.goal.items()
    )


def test_a_split_over_its_ceiling_gives_a_remainder_to_one_below() -> None:
    rounding = _rounding({"a": 1, "b": 1}, {"a": ("test",), "b": ("test",)})
    assert not _within_one(rounding)  # test holds 2 of 2, its share 0.8

    _rebalance(rounding, ["a", "b"])

    assert rounding.room == {
        "a": {"test": 0, "val": 1, "train": 0},
        "b": {"test": 1, "val": 0, "train": 0},
    }
    assert _within_one(rounding)


def test_a_split_under_its_floor_takes_a_remainder() -> None:
    sizes = dict.fromkeys("abcde", 1)
    rounding = _rounding(
        sizes, {"a": ("test",), "b": ("val",), "c": ("val",), "d": ("train",), "e": ("train",)}
    )
    assert rounding.given == {"test": 1, "val": 2, "train": 2}  # test's share is 2

    _rebalance(rounding, list(sizes))

    assert rounding.room["b"] == {"test": 1, "val": 0, "train": 0}
    assert rounding.given == {"test": 2, "val": 1, "train": 2}


def test_a_move_no_stratum_can_make_alone_goes_through_a_third_split() -> None:
    """Val is over its share and test under. The strata with a remainder in val
    cannot take one in test (b holds one there, and a stratum of five has no test
    remainder), so b gives its val remainder to train and a its train remainder to
    test."""
    sizes = {"a": 1, "b": 2, "c": 5, "d": 5, "e": 7}
    rounding = _rounding(
        sizes,
        {"a": ("train",), "b": ("test", "val"), "c": ("val",), "d": ("val",), "e": ("train",)},
    )
    assert rounding.given == {"test": 7, "val": 7, "train": 6}  # shares 8, 6, 6

    _rebalance(rounding, list(sizes))

    assert rounding.room["a"] == {"test": 1, "val": 0, "train": 0}
    assert rounding.room["b"] == {"test": 1, "val": 0, "train": 1}
    assert rounding.given == {"test": 8, "val": 6, "train": 6}


def test_nothing_moves_when_no_stratum_can() -> None:
    """A stratum of ten has no remainder to move, so a goal no move can reach leaves the
    rounding as it is, searched once."""
    rounding = _rounding({"a": 10}, {})

    assert not _augment(rounding, ["a"], ["test"], ["val"])
    _rebalance(
        replace(rounding, goal={"test": Fraction(3), "val": Fraction(4), "train": Fraction(3)}),
        ["a"],
    )

    assert rounding.room == {"a": {"test": 4, "val": 3, "train": 3}}


@settings(max_examples=300)
@given(st.lists(st.integers(min_value=1, max_value=12), min_size=1, max_size=6), st.data())
def test_any_valid_rounding_is_mended_to_within_one_item(
    sizes_listed: list[int], data: st.DataObject
) -> None:
    sizes = {f"s{n}": size for n, size in enumerate(sizes_listed)}
    rounding = _Rounding.at_floors(sizes)
    for stratum, size in sizes.items():
        left = size - sum(rounding.floors[stratum].values())
        for split in data.draw(st.permutations(sorted(rounding.open_to[stratum])))[:left]:
            rounding.give(stratum, split)

    _rebalance(rounding, list(sizes))

    assert _within_one(rounding)
    for stratum, size in sizes.items():
        room, floors = rounding.room[stratum], rounding.floors[stratum]
        assert sum(room.values()) == size
        assert all(
            room[split] - floors[split] in ((0, 1) if split in rounding.open_to[stratum] else (0,))
            for split in room
        )


def test_two_bridges_and_thirty_variants_lose_the_two_bridges_only() -> None:
    """The 4.1 review's case: six items an earlier version put in train, three it put
    in test, two new items near both clusters, and thirty new variants near the train
    cluster and the two. Only the two must go: the thirty join no test item once they
    are out, so they follow train."""
    shared = [f"c{i}" for i in range(15)]
    own_a, own_b = [f"a{i}" for i in range(5)], [f"b{i}" for i in range(5)]
    words = {
        **{f"A{i}": frozenset(shared + own_a) for i in range(6)},
        **{f"B{i}": frozenset(shared + own_b) for i in range(3)},
        **{f"N{i}": frozenset(shared + own_a + own_b) for i in range(2)},
        **{f"F{i:02}": frozenset(shared + own_a) for i in range(30)},
    }
    near = overlaps(words).near
    assert ("F00", "N0") in near and ("B0", "N0") in near and ("B0", "F00") not in near
    items = [
        *(SplitCandidate(f"A{i}", "s", earlier="train") for i in range(6)),
        *(SplitCandidate(f"B{i}", "s", earlier="test") for i in range(3)),
        *(SplitCandidate(key, "s") for key in words if key[0] in "NF"),
    ]

    plan = plan_splits(items, seed=1, near_pairs=near)

    assert plan.excluded == {"N0": BRIDGE, "N1": BRIDGE}
    assert {plan.splits[f"F{i:02}"] for i in range(30)} == {"train"}
    assert {plan.splits[f"B{i}"] for i in range(3)} == {"test"}


def test_a_region_joined_to_two_splits_keeps_the_side_more_of_it_reaches() -> None:
    """Three new items joined to a train item and one joined to a test item, all near
    each other: none is joined to two splits, so the one joined to test goes and the
    three follow train."""
    items = [
        SplitCandidate("p", "s", earlier="train"),
        SplitCandidate("q", "s", earlier="test"),
        *(SplitCandidate(f"u{i}", "s") for i in range(4)),
    ]
    near = [("p", "u0"), ("p", "u1"), ("p", "u2"), ("q", "u3")]
    near += [(f"u{i}", f"u{j}") for i in range(4) for j in range(i + 1, 4)]

    plan = plan_splits(items, seed=3, near_pairs=near)

    assert plan.excluded == {"u3": BRIDGE}
    assert plan.splits == {"p": "train", "q": "test", "u0": "train", "u1": "train", "u2": "train"}


def test_a_hub_between_two_families_costs_the_losing_side_whole() -> None:
    """The review's case, kept as the rule's documented cost: thirty variants near a
    train item, thirty near a test item, and one hub near a variant of each. No item is
    joined to two splits, so the part keeps the split more of its joined items reach
    (a tie: test) and every item joined to train goes, thirty of them, where leaving out
    the hub alone would have done. The rule leaves out the unpinned side of a bridge,
    not always the fewest items; nothing straddles either way."""
    items = [
        SplitCandidate("p", "s", earlier="train"),
        SplitCandidate("q", "s", earlier="test"),
        *(SplitCandidate(f"F{i:02}", "s") for i in range(30)),
        *(SplitCandidate(f"G{i:02}", "s") for i in range(30)),
        SplitCandidate("M", "s"),
    ]
    near = [("p", f"F{i:02}") for i in range(30)] + [("q", f"G{i:02}") for i in range(30)]
    near += [(f"F{i:02}", f"F{j:02}") for i, j in combinations(range(30), 2)]
    near += [(f"G{i:02}", f"G{j:02}") for i, j in combinations(range(30), 2)]
    near += [("M", "F00"), ("M", "G00")]

    plan = plan_splits(items, seed=1, near_pairs=near)

    assert plan.excluded == {f"F{i:02}": BRIDGE for i in range(30)}
    assert {plan.splits[key] for key in plan.splits if key != "p"} == {"test"}
    assert plan.splits["p"] == "train"

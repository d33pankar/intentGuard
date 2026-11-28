"""Assigning a dataset version's items to splits (ADR-0029), as a pure rule.

The frozen benchmark's rule, carried to annotated data: a seeded shuffle stratified by
scenario (by label where an item has no scenario), about 40% test, 30% val and the rest
train. Items that must not straddle two splits move together, as one component: the
items of one group (one effective customer), every copy of one text, and texts that
cover each other (`domain.near_duplicates`), joined transitively. Containment joins
nothing: the leakage report lists it.

Pins. An item may be pinned to the split it must keep: `earlier`, the split an earlier
version of the dataset gave it; and `test` when its text is in the test split of any
registered version or copies one of the baseline's probe lines, `train` when it copies
one of the baseline's training lines. An item may also be barred from test
(`barred_from_test`): another of the organization's datasets trains or validates on its
text, and that dataset's next version could not keep it if this one tested on it.
Nothing pinned ever changes split, and an item without a pin is left out before any
pinned item:
- an item whose pins disagree, or that is pinned to test and barred from it, is left
  out (`pin_conflict`);
- pinned items joined to each other form clusters, each settled by the rule below.
  Unpinned items joined to each other form regions. A region joined to clusters settled
  in two different splits would merge them, so some of it is left out (`bridge`):
  every item joined directly to clusters in two splits, since it alone would merge
  them; then, in what is left of a region still joined to two splits, the items joined
  to a split other than the one most of its joined items reach (ties to test, then
  val). The rest of the region follows the split it is still joined to, or is dealt
  like any unpinned item. Nothing straddles, but the cut is not always the smallest:
  it leaves out the unpinned side of a bridge, and a hub between two families of
  variants costs the losing family whole (a smallest cut is a multiway vertex cut);
- what conflict is left is among pinned items themselves (customers merged after an
  earlier version, or near-duplicates an older rule split): earlier-version pins decide
  first, the split most of them hold; without any, the split most of the pinned items
  hold. Ties go to test, then val. Only the items pinned elsewhere, or barred from that
  split, are left out (`pin_conflict`), and the component's other items follow.

Dealing. The components with no pin are dealt stratum by stratum. Each stratum's target
counts are first decided as close to its shares as rounding allows (the floor or the
ceiling of each share), with the remainders of all strata given out so that the targets
of the whole version are within one item of 40/30/30: each remainder goes to the
eligible split furthest below its share of the version, in an order and with ties
broken by SHA-256 over the seed, so no split is favoured. Then the stratum's components,
in the seed's order, each go to the split with the most room left, test excepted for a
component holding an item barred from it. The counts meet the targets when every
component is one unpinned item; a component of several items, pinned items and bars
move a split off its target (a customer of 15 calls in a stratum of 30 goes whole into
one split: 18/6/6 rather than 12/9/9). The same items and seed give the same splits in
any input order.
"""

from __future__ import annotations

import hashlib
import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from functools import partial

TEST = "test"
TRAIN = "train"
# The shares, in the order that breaks ties between disagreeing pins.
SHARES: tuple[tuple[str, Fraction], ...] = (
    (TEST, Fraction(2, 5)),
    ("val", Fraction(3, 10)),
    ("train", Fraction(3, 10)),
)
PIN_CONFLICT = "pin_conflict"
BRIDGE = "bridge"
SPLIT_RULE = (
    "seeded shuffle stratified by scenario (by label where none): ~40% test, ~30% val, "
    "rest train, each stratum as close as rounding allows and the version within one "
    "item; one effective customer, one text and the texts covering it both ways per "
    "split; an item keeps the split an earlier version gave it, a text in a registered "
    "test split stays in test, and a text of five tokens or more copying a baseline "
    "probe line stays in test, one copying a baseline training line in train; where "
    "pins disagree, earlier versions decide, then the most pinned items, ties to test, "
    "and only the items pinned elsewhere are left out; of unpinned items that would join "
    "items settled in two splits, only those joined to two splits, then those joined to "
    "the split fewer of them reach, are left out; a text another dataset of the "
    "organization trains or validates on never goes to test"
)
_PREFERENCE = {split: rank for rank, (split, _) in enumerate(SHARES)}


@dataclass(frozen=True, slots=True)
class SplitCandidate:
    key: str
    stratum: str  # the scenario, or the label where no scenario is set
    group: str = ""  # what must not straddle two splits; "" stands alone
    hashes: frozenset[str] = frozenset()  # the text's hashes: copies share one
    pins: frozenset[str] = frozenset()  # what its text requires: a registered test, a corpus
    earlier: str = ""  # the split an earlier version of the dataset gave it
    barred_from_test: bool = False  # another dataset of the organization trains on its text

    @property
    def held(self) -> frozenset[str]:
        """Every split the item is pinned to."""
        return (self.pins | {self.earlier}) if self.earlier else self.pins

    @property
    def conflicted(self) -> bool:
        """Whether the item cannot keep what it holds: two pins, or test while barred."""
        return len(self.held) > 1 or (self.barred_from_test and TEST in self.held)

    def takes(self, split: str) -> bool:
        """Whether the item may be in `split`: one it is pinned to, if any, and not test
        while barred from it."""
        return (not self.held or split in self.held) and not (
            self.barred_from_test and split == TEST
        )


@dataclass(frozen=True, slots=True)
class SplitPlan:
    splits: Mapping[str, str]  # each included item's split, by key
    excluded: Mapping[str, str]  # each left-out item's reason, by key


class _Joined:
    """Union-find over item keys."""

    def __init__(self, keys: Iterable[str]) -> None:
        self._parent = {key: key for key in keys}

    def root(self, key: str) -> str:
        while self._parent[key] != key:
            self._parent[key] = self._parent[self._parent[key]]
            key = self._parent[key]
        return key

    def join(self, a: str, b: str) -> None:
        low, high = sorted((self.root(a), self.root(b)))
        self._parent[high] = low


def components(
    candidates: Sequence[SplitCandidate], near_pairs: Iterable[tuple[str, str]] = ()
) -> list[list[SplitCandidate]]:
    """The items that must share a split, each component sorted by key, the components
    in the order of their smallest key."""
    joined = _Joined(c.key for c in candidates)
    first_with: dict[tuple[str, str], str] = {}
    for candidate in candidates:
        for link in _links(candidate):
            if link in first_with:
                joined.join(first_with[link], candidate.key)
            else:
                first_with[link] = candidate.key
    known = {c.key for c in candidates}
    for a, b in near_pairs:
        if a in known and b in known:
            joined.join(a, b)
    grouped: dict[str, list[SplitCandidate]] = defaultdict(list)
    for candidate in sorted(candidates, key=lambda c: c.key):
        grouped[joined.root(candidate.key)].append(candidate)
    return [grouped[root] for root in sorted(grouped)]


def _links(candidate: SplitCandidate) -> list[tuple[str, str]]:
    """What joins an item to others besides near-duplicates: its group and its hashes."""
    links = [("group", candidate.group)] if candidate.group else []
    return links + [("text", digest) for digest in sorted(candidate.hashes)]


def _bridges(
    candidates: Sequence[SplitCandidate], near_pairs: Sequence[tuple[str, str]]
) -> list[str]:
    """The keys of the unpinned items left out so that no region of unpinned items joins
    clusters of pinned items settled in two different splits, sorted (see the module
    docstring)."""
    pinned = [c for c in candidates if c.held]
    free = [c for c in candidates if not c.held]
    settled: dict[str, str] = {}
    for cluster in components(pinned, near_pairs):
        settled.update(dict.fromkeys((c.key for c in cluster), _kept_split(cluster)))
    by_link: dict[tuple[str, str], set[str]] = defaultdict(set)
    for candidate in pinned:
        for link in _links(candidate):
            by_link[link].add(settled[candidate.key])
    touched: dict[str, set[str]] = {c.key: set() for c in free}
    for candidate in free:
        for link in _links(candidate):
            touched[candidate.key] |= by_link.get(link, set())
    for a, b in near_pairs:
        for one, other in ((a, b), (b, a)):
            if one in touched and other in settled:
                touched[one].add(settled[other])
    bridges: list[str] = []
    for region in components(free, near_pairs):
        if len({split for c in region for split in touched[c.key]}) > 1:
            bridges += _must_go(region, touched, near_pairs)
    return sorted(bridges)


def _must_go(
    region: Sequence[SplitCandidate],
    touched: Mapping[str, set[str]],
    near_pairs: Sequence[tuple[str, str]],
) -> list[str]:
    """The items of a region joined to two settled splits that are left out: those
    joined to two splits themselves, then, in each part of the rest still joined to two,
    those joined to a split other than the one most of the part's joined items reach."""
    out = [c.key for c in region if len(touched[c.key]) > 1]
    rest = [c for c in region if c.key not in out]
    for part in components(rest, near_pairs):
        reached = Counter(split for c in part for split in touched[c.key])
        if len(reached) < 2:  # one split or none: nothing to merge
            continue
        keep = min(reached, key=lambda split: (-reached[split], _PREFERENCE[split]))
        out += [c.key for c in part if touched[c.key] - {keep}]
    return out


def _digest(seed: int, *parts: str) -> str:
    return hashlib.sha256(":".join((str(seed), *parts)).encode()).hexdigest()


def _stratum(component: Sequence[SplitCandidate]) -> str:
    counts = Counter(c.stratum for c in component)
    return min(counts, key=lambda stratum: (-counts[stratum], stratum))


def _most(pins: Sequence[str]) -> str:
    """The split most of `pins` hold; ties go to test, then val."""
    held = Counter(pins)
    return min(held, key=lambda split: (-held[split], _PREFERENCE.get(split, len(SHARES))))


def _kept_split(component: Sequence[SplitCandidate]) -> str:
    """The split a component with pinned items keeps: the earlier versions' when any of
    its items has one, else its pinned items'."""
    earlier = [c.earlier for c in component if c.earlier]
    if earlier:
        return _most(earlier)
    return _most([next(iter(c.held)) for c in component if c.held])


@dataclass(slots=True)
class _Rounding:
    """Each stratum's count per split, kept at the floor or the ceiling of its share."""

    floors: dict[str, dict[str, int]]
    room: dict[str, dict[str, int]]
    open_to: dict[str, set[str]]  # the splits a stratum's remainders may go to
    given: Counter[str]  # the version's count per split
    goal: dict[str, Fraction]  # the version's share per split

    @classmethod
    def at_floors(cls, sizes: Mapping[str, int]) -> _Rounding:
        """Every stratum at the floor of each share, no remainder given yet. A split
        whose share is a whole number in a stratum takes no remainder there."""
        total = sum(sizes.values())
        floors = {
            stratum: {split: math.floor(share * size) for split, share in SHARES}
            for stratum, size in sizes.items()
        }
        return cls(
            floors=floors,
            room={stratum: dict(counts) for stratum, counts in floors.items()},
            open_to={
                stratum: {
                    split for split, share in SHARES if share * size != floors[stratum][split]
                }
                for stratum, size in sizes.items()
            },
            given=Counter({split: sum(floors[s][split] for s in floors) for split, _ in SHARES}),
            goal={split: share * total for split, share in SHARES},
        )

    def give(self, stratum: str, split: str) -> None:
        """One of the stratum's remainders to `split`."""
        self.room[stratum][split] += 1
        self.given[split] += 1

    def has_remainder(self, stratum: str, split: str) -> bool:
        return self.room[stratum][split] > self.floors[stratum][split]

    def takes(self, stratum: str, split: str) -> bool:
        return split in self.open_to[stratum] and not self.has_remainder(stratum, split)

    def move(self, stratum: str, source: str, sink: str) -> None:
        self.room[stratum][source] -= 1
        self.room[stratum][sink] += 1
        self.given[source] -= 1
        self.given[sink] += 1


def _room(sizes: Mapping[str, int], seed: int) -> dict[str, dict[str, int]]:
    """Each stratum's count per split: the floor of each share, then one remainder each
    to as many splits as the stratum has left over, given out so that the version's
    counts stay within one item of its shares. A split whose share is a whole number in
    a stratum takes no remainder there. Strata with the fewest choices go first, the
    rest in the seed's order. A last pass (`_rebalance`) moves remainders within strata
    until every split of the version is within one item: no mix tried has needed it,
    but nothing proves the first pass never will, so it stays, tested on its own."""
    rounding = _Rounding.at_floors(sizes)
    order = sorted(sizes, key=lambda s: (len(rounding.open_to[s]), _digest(seed, "stratum", s)))
    for stratum in order:
        for _ in range(sizes[stratum] - sum(rounding.floors[stratum].values())):
            open_now = [
                split for split in rounding.open_to[stratum] if rounding.takes(stratum, split)
            ]
            rounding.give(
                stratum, min(open_now, key=partial(_need, rounding, stratum=stratum, seed=seed))
            )
    _rebalance(rounding, order)
    return rounding.room


def _need(rounding: _Rounding, split: str, *, stratum: str, seed: int) -> tuple[Fraction, str]:
    """How far `split` is above its share of the version; ties broken by the seed."""
    return rounding.given[split] - rounding.goal[split], _digest(seed, "rest", stratum, split)


def _rebalance(rounding: _Rounding, order: Sequence[str]) -> None:
    """Move remainders between splits, within strata, until every split of the version
    holds the floor or the ceiling of its share: a split above its ceiling gives one to
    a split below its ceiling, a split below its floor takes one from a split above its
    floor, directly in one stratum or through a third split in two."""
    low = {split: math.floor(goal) for split, goal in rounding.goal.items()}
    high = {split: math.ceil(goal) for split, goal in rounding.goal.items()}
    splits = [split for split, _ in SHARES]
    for _ in range(sum(rounding.given.values()) + 1):
        given = rounding.given
        over = [s for s in splits if given[s] > high[s]]
        under = [s for s in splits if given[s] < low[s]]
        if over:
            sources, sinks = over[:1], [s for s in splits if given[s] < high[s]]
        elif under:
            sources, sinks = [s for s in splits if given[s] > low[s]], under[:1]
        else:
            return
        if not _augment(rounding, order, sources, sinks):
            return


def _augment(
    rounding: _Rounding, order: Sequence[str], sources: Sequence[str], sinks: Sequence[str]
) -> bool:
    """One remainder moved from a source split to a sink split: in one stratum when any
    pair allows it, else from the source to a third split in one stratum and from that
    split to the sink in another. False when no such move exists."""
    pairs = [(source, sink) for source in sources for sink in sinks if source != sink]
    for source, sink in pairs:
        stratum = _giving(rounding, order, source, sink)
        if stratum is not None:
            rounding.move(stratum, source, sink)
            return True
    for source, sink in pairs:
        for middle in rounding.goal:
            if middle in (source, sink):
                continue
            first = _giving(rounding, order, source, middle)
            second = _giving(rounding, order, middle, sink, besides=first)
            if first is not None and second is not None:
                rounding.move(first, source, middle)
                rounding.move(second, middle, sink)
                return True
    return False


def _giving(
    rounding: _Rounding, order: Sequence[str], source: str, sink: str, besides: str | None = None
) -> str | None:
    """The first stratum in `order`, other than `besides`, that can move one of its
    remainders from `source` to `sink`."""
    return next(
        (
            stratum
            for stratum in order
            if stratum != besides
            and rounding.has_remainder(stratum, source)
            and rounding.takes(stratum, sink)
        ),
        None,
    )


def _settle_pins(
    component: Sequence[SplitCandidate], splits: dict[str, str], excluded: dict[str, str]
) -> str:
    """A pinned component's split; only its items pinned elsewhere, or barred from it,
    are left out."""
    kept = _kept_split(component)
    for candidate in component:
        if candidate.takes(kept):
            splits[candidate.key] = kept
        else:
            excluded[candidate.key] = PIN_CONFLICT
    return kept


def plan_splits(
    candidates: Sequence[SplitCandidate],
    *,
    seed: int,
    near_pairs: Iterable[tuple[str, str]] = (),
) -> SplitPlan:
    """Each item's split, and the items left out; see the module docstring."""
    keys = [c.key for c in candidates]
    if len(set(keys)) != len(keys):
        msg = "Each item needs its own key"
        raise ValueError(msg)
    pairs = tuple(near_pairs)
    excluded = {c.key: PIN_CONFLICT for c in candidates if c.conflicted}
    kept = [c for c in candidates if c.key not in excluded]
    excluded.update(dict.fromkeys(_bridges(kept, pairs), BRIDGE))
    kept = [c for c in kept if c.key not in excluded]
    splits: dict[str, str] = {}
    placed: dict[str, Counter[str]] = defaultdict(Counter)
    sizes: Counter[str] = Counter()
    unplaced: list[tuple[str, str, list[SplitCandidate]]] = []
    for component in components(kept, pairs):
        stratum = _stratum(component)
        if not any(c.held for c in component):
            unplaced.append((stratum, _digest(seed, "component", component[0].key), component))
            sizes[stratum] += len(component)
            continue
        split = _settle_pins(component, splits, excluded)
        staying = sum(1 for c in component if c.key in splits)
        placed[stratum][split] += staying
        sizes[stratum] += staying
    room = _room(sizes, seed)
    for stratum, draw, component in sorted(unplaced, key=lambda entry: entry[:2]):
        open_to = [split for split, _ in SHARES if all(c.takes(split) for c in component)]
        split = _roomiest(
            room[stratum], placed[stratum], len(component), _digest(seed, draw), open_to
        )
        for candidate in component:
            splits[candidate.key] = split
        placed[stratum][split] += len(component)
    return SplitPlan(splits=splits, excluded=excluded)


def _roomiest(
    room: Mapping[str, int],
    counts: Mapping[str, int],
    size: int,
    draw: str,
    open_to: Sequence[str],
) -> str:
    """Of the splits `open_to`, the one with the most room left in the stratum, one the
    component fits first; ties broken by the component's draw."""
    left = {split: room[split] - counts.get(split, 0) for split in open_to}
    return max(left, key=lambda split: (left[split] >= size, left[split], _digest(0, draw, split)))

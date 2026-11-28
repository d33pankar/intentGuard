"""SetFit's sentence pairs (ADR-0031), sampled with the config's seed.

Each iteration gives every training item one positive pair (another item of its label,
target 1.0) and one negative pair (an item of another label, target 0.0), so
`num_iterations` pairs per item each way. The pairs are then shuffled with the same
generator. The `setfit` package's own sampler ignores the seed (its issue #678); this
one is a `random.Random(seed)` and nothing else, so a seed repeats on every machine.

Pure Python: no torch, no numpy.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass

POSITIVE = 1.0
NEGATIVE = 0.0


@dataclass(frozen=True, slots=True)
class Pair:
    first: int  # an index into the training items
    second: int
    target: float  # the cosine similarity the loss pulls the pair towards


def sample_pairs(labels: Sequence[str], *, num_iterations: int, seed: int) -> list[Pair]:
    """The shuffled pairs of items with these `labels`. An item alone in its label has
    no positive pair; an item of the only label present has no negative one."""
    if num_iterations < 1:
        msg = "num_iterations is at least 1"
        raise ValueError(msg)
    rng = random.Random(seed)  # noqa: S311 - a seeded order, not a secret
    by_label: dict[str, list[int]] = {}
    for index, label in enumerate(labels):
        by_label.setdefault(label, []).append(index)
    others = {
        label: [index for index, other in enumerate(labels) if other != label] for label in by_label
    }
    pairs: list[Pair] = []
    for _ in range(num_iterations):
        for index, label in enumerate(labels):
            same = [other for other in by_label[label] if other != index]
            if same:
                pairs.append(Pair(index, rng.choice(same), POSITIVE))
            if others[label]:
                pairs.append(Pair(index, rng.choice(others[label]), NEGATIVE))
    rng.shuffle(pairs)
    return pairs


def batches[T](items: Sequence[T], size: int) -> list[Sequence[T]]:
    """`items` in consecutive batches of `size`, the last one shorter."""
    return [items[start : start + size] for start in range(0, len(items), size)]


def planned_steps(pairs: int, *, batch_size: int, epochs: int) -> int:
    """Optimizer steps for `pairs` items in batches of `batch_size` over `epochs`."""
    return -(-pairs // batch_size) * epochs

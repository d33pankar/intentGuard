"""The index's tracks, in the order the report prints them, and the rows of all of them."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from .h1 import h1_rows
from .h2 import h2_rows
from .h3 import h3_rows
from .hinglish import hinglish_rows
from .model import Export, IndexingError, Row, load_exports, load_module


@dataclass(frozen=True, slots=True)
class Track:
    id: str
    title: str
    lead: str
    rows: Callable[[Mapping[str, Export]], list[Row]]


def tracks() -> list[Track]:
    h1 = load_module("h1/compare.py", "thesis_h1_compare")
    return [
        Track(
            "h1",
            "H1: a trained model against the baseline and zero-shot",
            "Test figures per dataset and model, the comparisons, the transfer check and "
            "the calibrations.",
            lambda runs: h1_rows(runs, h1),
        ),
        Track(
            "h2",
            "H2: a threshold chosen for expected loss against one chosen for accuracy",
            "The primary analysis at each cost ratio (the costs are assumptions); the 1:1 "
            "rows check the rules and are not evidence.",
            h2_rows,
        ),
        Track(
            "h3",
            "H3: weights chosen on val and a learned fusion against the plain average",
            "Over every pattern of missing channels, on the test cases.",
            h3_rows,
        ),
        Track(
            "hinglish",
            "Hinglish track (exploratory, provisional)",
            "Test figures of the SetFit models, the zero-shot model and the baseline on "
            "`wts-hinglish`, overall and per style; a cell under 10 items is too few to "
            "compare and is not indexed. No hypothesis of the thesis rests on them. The "
            "intervals of these rows are 95% percentile bootstrap (2,000 resamples, seed 0) "
            "for accuracy and macro F1 alike, as the track's protocol chose; the runs also "
            "record a Wilson interval for accuracy, which is not the one printed here.",
            hinglish_rows,
        ),
    ]


def build_all() -> tuple[list[tuple[Track, list[Row]]], dict[str, dict[str, Any]]]:
    """Every track's rows, and the exports they were read from."""
    runs = load_exports()
    built = [(track, track.rows(runs)) for track in tracks()]
    keys = [row.key for _, rows in built for row in rows]
    if len(keys) != len(set(keys)):
        raise IndexingError("two rows share a key")
    return built, runs

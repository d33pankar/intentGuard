"""The frozen synthetic benchmark (`datasets/synthetic`) and its metrics.

Scores every item exactly the way the worker does (the same pipeline, the same
guards, the default policy band) and reports accuracy, macro F1, the confusion
matrix, false stops (interested customers stopped: the costly error), false
continues, the review rate and per-scenario accuracy, with the two error rates,
per-style accuracy and an interval for each headline figure (ADR-0028). The TEST
split is frozen: tune on val, report on test, never tune on test.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

from intentguard.domain.decisions import PolicyParams
from intentguard.domain.guards import V1, GuardSet
from intentguard.domain.labels import Label
from intentguard.scoring.pipeline import assess, prepare
from intentguard.scoring.protocol import Scorer
from intentguard.scoring.stats import Interval, bootstrap_interval, wilson_interval

LABELS: tuple[str, ...] = (Label.INTERESTED, Label.UNCERTAIN, Label.DISENGAGED)
SPLITS: tuple[str, ...] = ("train", "val", "test")
BOOTSTRAP_SEED = 0  # the default seed of the macro-F1 interval; runs record theirs
DIGITS = 3


@dataclass(frozen=True, slots=True)
class Record:
    id: str
    scenario: str
    expected: str
    text: str = field(repr=False)  # a transcript never reaches a repr, a log or a traceback
    style: str = ""
    # A multichannel text's (slice 4.9): its case, the case's label, its channel and its
    # place in the case's time order. Blank (0) for one text, one label.
    case: str = ""
    case_label: str = ""
    channel: str = ""
    order: int = 0


@dataclass(frozen=True, slots=True)
class Row:
    id: str
    scenario: str
    expected: str
    predicted: str
    score: float
    guard: str | None
    style: str = ""


def load_benchmark(root: Path) -> tuple[list[Record], dict[str, object]]:
    lines = (root / "wts_benchmark.jsonl").read_text().splitlines()
    records = [Record(**json.loads(line)) for line in lines if line.strip()]
    manifest: dict[str, object] = json.loads((root / "manifest.json").read_text())
    return records, manifest


def split_records(
    records: Iterable[Record], manifest: dict[str, object], split: str
) -> list[Record]:
    if split not in SPLITS:
        msg = f"Unknown split {split!r}; one of {', '.join(SPLITS)}"
        raise ValueError(msg)
    splits = manifest["splits"]
    assert isinstance(splits, dict)  # noqa: S101 - manifest shape is tested
    wanted = set(splits[split])
    return [r for r in records if r.id in wanted]


def evaluate(
    records: Sequence[Record],
    scorer: Scorer,
    params: PolicyParams | None = None,
    guards: GuardSet = V1,
) -> list[Row]:
    params = params or PolicyParams()
    rows: list[Row] = []
    for record in records:
        result = assess(prepare(record.text), scorer, params, guards=guards)
        rows.append(
            Row(
                id=record.id,
                scenario=record.scenario,
                expected=record.expected,
                predicted=result.label,
                score=round(result.score, 3),
                guard=result.guard,
                style=record.style,
            )
        )
    return rows


def _f1(rows: Sequence[Row], label: str) -> float:
    tp = sum(1 for r in rows if r.expected == label and r.predicted == label)
    fp = sum(1 for r in rows if r.expected != label and r.predicted == label)
    fn = sum(1 for r in rows if r.expected == label and r.predicted != label)
    if tp == 0:
        return 0.0
    precision, recall = tp / (tp + fp), tp / (tp + fn)
    return 2 * precision * recall / (precision + recall)


def macro_f1(rows: Sequence[Row]) -> float:
    """Unrounded macro F1 over the three labels."""
    return sum(_f1(rows, label) for label in LABELS) / len(LABELS)


def _accuracy_by(rows: Sequence[Row], key: str) -> dict[str, float]:
    """Accuracy per value of `key`, a scenario or a style."""
    groups: dict[str, list[Row]] = {}
    for r in rows:
        groups.setdefault(getattr(r, key), []).append(r)
    return {
        value: round(sum(1 for r in group if r.expected == r.predicted) / len(group), DIGITS)
        for value, group in sorted(groups.items())
    }


def _rate(errors: int, of: int) -> float | None:
    return round(errors / of, DIGITS) if of else None


def _wilson(successes: int, n: int) -> dict[str, object] | None:
    return wilson_interval(successes, n).as_dict(DIGITS) if n else None


def intervals(rows: Sequence[Row], *, seed: int = BOOTSTRAP_SEED) -> dict[str, object]:
    """Each headline figure with its `n` and a 95% interval: Wilson for accuracy and the
    rates (null when the rate has no item to count), a percentile bootstrap seeded with
    `seed` for macro F1."""
    interested = [r for r in rows if r.expected == Label.INTERESTED]
    disengaged = [r for r in rows if r.expected == Label.DISENGAGED]
    f1: Interval = bootstrap_interval(rows, macro_f1, seed=seed)
    return {
        "accuracy": _wilson(sum(1 for r in rows if r.expected == r.predicted), len(rows)),
        "macro_f1": f1.as_dict(DIGITS),
        "review_rate": _wilson(sum(1 for r in rows if r.predicted == Label.UNCERTAIN), len(rows)),
        "false_stop_rate": _wilson(
            sum(1 for r in interested if r.predicted == Label.DISENGAGED), len(interested)
        ),
        "false_continue_rate": _wilson(
            sum(1 for r in disengaged if r.predicted == Label.INTERESTED), len(disengaged)
        ),
    }


def metrics(rows: Sequence[Row], *, seed: int = BOOTSTRAP_SEED) -> dict[str, object]:
    """The figures of a scored split. A false stop is a gold INTERESTED item decided
    DISENGAGED, a false continue the reverse; their rates are over the items of that
    gold label (null when there are none). `seed` drives the macro-F1 bootstrap."""
    n = len(rows)
    if n == 0:
        msg = "no rows to score"
        raise ValueError(msg)
    correct = sum(1 for r in rows if r.expected == r.predicted)
    confusion = [
        [sum(1 for r in rows if r.expected == t and r.predicted == p) for p in LABELS]
        for t in LABELS
    ]
    false_stop = sum(
        1 for r in rows if r.expected == Label.INTERESTED and r.predicted == Label.DISENGAGED
    )
    false_continue = sum(
        1 for r in rows if r.expected == Label.DISENGAGED and r.predicted == Label.INTERESTED
    )
    return {
        "n": n,
        "accuracy": round(correct / n, DIGITS),
        "macro_f1": round(macro_f1(rows), DIGITS),
        "confusion_matrix": {"labels": list(LABELS), "rows_true_cols_pred": confusion},
        "false_stop": false_stop,
        "false_continue": false_continue,
        "false_stop_rate": _rate(
            false_stop, sum(1 for r in rows if r.expected == Label.INTERESTED)
        ),
        "false_continue_rate": _rate(
            false_continue, sum(1 for r in rows if r.expected == Label.DISENGAGED)
        ),
        "review_rate": round(sum(1 for r in rows if r.predicted == Label.UNCERTAIN) / n, DIGITS),
        "by_scenario": _accuracy_by(rows, "scenario"),
        # Only items whose dataset names a style: the frozen benchmark names none.
        "by_style": _accuracy_by([r for r in rows if r.style], "style"),
        "intervals": intervals(rows, seed=seed),
        "errors": [
            f"{r.id} [{r.scenario}] exp={r.expected} got={r.predicted} ({r.score})"
            for r in rows
            if r.expected != r.predicted
        ],
        "rows": [asdict(r) for r in rows],
    }

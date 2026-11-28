from pathlib import Path
from typing import cast

import pytest

from intentguard.domain.decisions import PolicyParams
from intentguard.scoring.baseline import BaselineScorer
from intentguard.scoring.benchmark import (
    Row,
    evaluate,
    load_benchmark,
    metrics,
    split_records,
)
from intentguard.scoring.protocol import ScoreResult

DATASETS = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"


def _row(expected: str, predicted: str, scenario: str = "s") -> Row:
    return Row(
        id="x", scenario=scenario, expected=expected, predicted=predicted, score=0.5, guard=None
    )


def test_metrics_on_a_tiny_set() -> None:
    rows = [
        _row("INTERESTED", "INTERESTED", "a"),
        _row("INTERESTED", "DISENGAGED", "a"),  # false stop
        _row("DISENGAGED", "INTERESTED", "b"),  # false continue
        _row("UNCERTAIN", "UNCERTAIN", "b"),
    ]
    m = metrics(rows)
    assert m["n"] == 4 and m["accuracy"] == 0.5
    assert m["false_stop"] == 1 and m["false_continue"] == 1 and m["review_rate"] == 0.25
    assert m["by_scenario"] == {"a": 0.5, "b": 0.5}
    confusion = cast(dict[str, object], m["confusion_matrix"])
    assert confusion["rows_true_cols_pred"] == [[1, 0, 1], [0, 1, 0], [1, 0, 0]]
    assert m["macro_f1"] == pytest.approx((0.5 + 1.0 + 0.0) / 3, abs=1e-3)
    assert len(cast(list[str], m["errors"])) == 2
    with pytest.raises(ValueError, match="no rows"):
        metrics([])


def test_splits_follow_the_manifest() -> None:
    records, manifest = load_benchmark(DATASETS)
    assert len(records) == 62
    assert {s: len(split_records(records, manifest, s)) for s in ("train", "val", "test")} == {
        "train": 22,
        "val": 17,
        "test": 23,
    }
    with pytest.raises(ValueError, match="Unknown split"):
        split_records(records, manifest, "all")


def test_guards_decide_four_test_items_before_any_model() -> None:
    class Never:
        name = "never"
        version = "never-1"
        kind = "test"
        prompt_style: str | None = None
        remote = False

        def load(self) -> None:
            return None

        def score(self, text: str) -> ScoreResult:
            return ScoreResult(score=0.5, verdict="model")

    records, manifest = load_benchmark(DATASETS)
    rows = evaluate(split_records(records, manifest, "test"), Never())
    guarded = {r.id: r for r in rows if r.guard}
    assert set(guarded) == {"wts-052", "wts-056", "wts-058", "wts-060"}
    assert all(r.expected == r.predicted for r in guarded.values())


def test_baseline_reproduces_the_published_test_numbers() -> None:
    """Exit criterion (05-roadmap): accuracy 0.65 on the frozen 23-item test split."""
    records, manifest = load_benchmark(DATASETS)
    scorer = BaselineScorer()
    scorer.load()
    m = metrics(evaluate(split_records(records, manifest, "test"), scorer, PolicyParams()))
    assert m["accuracy"] == pytest.approx(15 / 23, abs=1e-3)
    assert m["false_stop"] == 0 and m["false_continue"] == 0

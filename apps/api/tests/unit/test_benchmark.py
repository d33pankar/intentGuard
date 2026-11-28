"""Integrity of the frozen synthetic benchmark (`datasets/synthetic`).

Guards the two properties every later claim depends on: the manifest is a
clean partition with frozen splits, and the test split does not leak into the
baseline's training corpus (otherwise accuracy would measure memorisation).
"""

import json
from pathlib import Path

from intentguard.domain.signals import bare_response_detected, opt_out_detected
from intentguard.domain.speakers import customer_text
from intentguard.scoring.baseline import CLEAR_CORPUS

DS = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"
LABELS = {"INTERESTED", "UNCERTAIN", "DISENGAGED"}
SCENARIOS = {
    "clear_interest",
    "explicit_rejection",
    "polite_deflection",
    "not_now",
    "contradictory",
    "varied_style",
    "opt_out",
    "thin_reply",
}
MIN_PER_SCENARIO = 6


def _records() -> list[dict[str, str]]:
    lines = (DS / "wts_benchmark.jsonl").read_text().splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _manifest() -> dict[str, object]:
    return dict(json.loads((DS / "manifest.json").read_text()))


def test_schema_labels_and_coverage() -> None:
    recs = _records()
    assert len(recs) == 62
    ids = [r["id"] for r in recs]
    assert len(set(ids)) == len(ids)
    for r in recs:
        assert set(r) == {"id", "scenario", "expected", "text"}
        assert r["scenario"] in SCENARIOS and r["expected"] in LABELS
        assert len(r["text"]) > 10
    counts: dict[str, int] = {}
    for r in recs:
        counts[r["scenario"]] = counts.get(r["scenario"], 0) + 1
    assert all(n >= MIN_PER_SCENARIO for n in counts.values()), counts


def test_manifest_is_clean_partition() -> None:
    m = _manifest()
    assert m["version"] == 1 and m["seed"] == 42
    splits = m["splits"]
    assert isinstance(splits, dict) and set(splits) == {"train", "val", "test"}
    assert {k: len(v) for k, v in splits.items()} == {"train": 22, "val": 17, "test": 23}
    all_ids = [i for v in splits.values() for i in v]
    assert len(set(all_ids)) == len(all_ids)
    assert set(all_ids) == {r["id"] for r in _records()}


def test_no_leakage_into_baseline_training_corpus() -> None:
    train_texts = {" ".join(t.lower().split()) for t, _ in CLEAR_CORPUS}
    splits = _manifest()["splits"]
    assert isinstance(splits, dict)
    test_ids = set(splits["test"])
    for r in _records():
        if r["id"] not in test_ids:
            continue
        norm = " ".join(r["text"].lower().split())
        assert norm not in train_texts, f"test item {r['id']} is a train duplicate"
        words = set(norm.split())
        overlap = max(len(words & set(t.split())) / len(words) for t in train_texts)
        assert overlap < 0.8, f"test item {r['id']} near-duplicates training"


def test_opt_out_scenarios_trigger_deterministic_rule() -> None:
    recs = [r for r in _records() if r["scenario"] == "opt_out"]
    assert len(recs) >= MIN_PER_SCENARIO
    assert all(opt_out_detected(customer_text(r["text"]) or r["text"]) for r in recs)


def test_thin_replies_abstain() -> None:
    recs = [r for r in _records() if r["scenario"] == "thin_reply"]
    assert len(recs) >= MIN_PER_SCENARIO
    scoped = [customer_text(r["text"]) or r["text"] for r in recs]
    assert all(bare_response_detected(t) for t in scoped)
    assert not any(opt_out_detected(t) for t in scoped)

"""The framework-free parts of training (ADR-0031): SetFit's seeded pairs, the plan of
steps, train configs and the settings they validate, and the data a trainer reads.
None of it needs the `train` group."""

from __future__ import annotations

from collections import Counter

import pytest
from hypothesis import given
from hypothesis import strategies as st

from intentguard.domain.decisions import PolicyParams
from intentguard.experiments.configs import ConfigError, parse_config
from intentguard.experiments.train_config import parse_train_config
from intentguard.scoring import pipeline, registry
from intentguard.scoring.benchmark import Record
from intentguard.scoring.training import SetFitSettings, TrainingError, training_data
from intentguard.scoring.training.base_models import BASE_MODELS, BaseModelError, base_model
from intentguard.scoring.training.data import guard_of
from intentguard.scoring.training.finetune import MIN_ITEMS, check_size
from intentguard.scoring.training.pairs import (
    NEGATIVE,
    POSITIVE,
    batches,
    planned_steps,
    sample_pairs,
)

LABELS = ["INTERESTED", "UNCERTAIN", "DISENGAGED"]
labels = st.lists(st.sampled_from(LABELS), min_size=2, max_size=40)


@given(labels, st.integers(1, 5), st.integers(0, 2**32 - 1))
def test_pairs_are_num_iterations_per_item_each_way(
    items: list[str], iterations: int, seed: int
) -> None:
    pairs = sample_pairs(items, num_iterations=iterations, seed=seed)

    counts = Counter(items)
    positives = [p for p in pairs if p.target == POSITIVE]
    negatives = [p for p in pairs if p.target == NEGATIVE]
    assert len(positives) == iterations * sum(1 for label in items if counts[label] > 1)
    assert len(negatives) == iterations * sum(1 for label in items if counts[label] < len(items))
    assert all(items[p.first] == items[p.second] and p.first != p.second for p in positives)
    assert all(items[p.first] != items[p.second] for p in negatives)
    first_counts = Counter(p.first for p in positives)
    assert all(first_counts[i] == iterations for i, label in enumerate(items) if counts[label] > 1)


@given(labels, st.integers(0, 2**32 - 1))
def test_a_seed_repeats(items: list[str], seed: int) -> None:
    once = sample_pairs(items, num_iterations=3, seed=seed)
    assert once == sample_pairs(items, num_iterations=3, seed=seed)


def test_the_seed_matters() -> None:
    items = ["INTERESTED"] * 6 + ["UNCERTAIN"] * 6 + ["DISENGAGED"] * 6
    assert sample_pairs(items, num_iterations=4, seed=0) != sample_pairs(
        items, num_iterations=4, seed=1
    )
    with pytest.raises(ValueError, match="at least 1"):
        sample_pairs(items, num_iterations=0, seed=0)


def test_the_plan_counts_steps_and_batches_keep_their_order() -> None:
    assert planned_steps(880, batch_size=16, epochs=1) == 55
    assert planned_steps(881, batch_size=16, epochs=2) == 112
    assert [list(batch) for batch in batches(list(range(5)), 2)] == [[0, 1], [2, 3], [4]]


TRAIN = """\
name = "h1-setfit"
kind = "train"

[dataset]
name = "wts-synthetic"
version = 1
path = "datasets/synthetic"

[model]
name = "wts-setfit"
version = "s0-i20"

[train]
rung = "setfit"
base_model = "all-minilm-l6-v2"
"""


def test_a_train_config_names_a_rung_a_base_model_iterations_and_a_seed() -> None:
    config = parse_train_config(TRAIN.encode(), source="x.toml")
    assert isinstance(config.train, SetFitSettings)
    assert (config.train.num_iterations, config.train.seed, config.train.quantize) == (
        20,
        0,
        "auto",
    )
    tuned = parse_train_config((TRAIN + "num_iterations = 5\nseed = 4\n").encode(), source="x.toml")
    assert isinstance(tuned.train, SetFitSettings)
    assert (tuned.train.num_iterations, tuned.train.seed) == (5, 4)


@pytest.mark.parametrize(
    ("change", "match"),
    [
        (('rung = "setfit"', 'rung = "lora"'), "train"),
        (('base_model = "all-minilm-l6-v2"', 'base_model = "x"\nwarp = 9'), "warp"),
        (('name = "wts-setfit"', 'name = "baseline"'), "built-in"),
        (('version = "s0-i20"', 'version = "s0 i20"'), "version"),
        (('kind = "train"', 'kind = "eval"'), "kind"),
        (("[train]", "[train]\nnum_iterations = 0"), "num_iterations"),
    ],
)
def test_a_bad_train_config_is_refused(change: tuple[str, str], match: str) -> None:
    with pytest.raises(ConfigError, match=match):
        parse_train_config(TRAIN.replace(*change).encode(), source="x.toml")


def test_run_experiment_refuses_a_train_config() -> None:
    with pytest.raises(ConfigError, match="kind"):
        parse_config(TRAIN.encode(), source="x.toml")


def test_the_base_models_are_pinned_by_commit() -> None:
    for model in BASE_MODELS.values():
        assert len(model.artifact.revision) == 40 and model.licence == "Apache-2.0"
        assert "model.safetensors" in model.artifact.files
        assert model.pin == f"{model.artifact.repo_id}@{model.artifact.revision}"
    assert base_model("paraphrase-multilingual-minilm-l12-v2").int8
    assert not base_model("all-minilm-l6-v2").int8
    with pytest.raises(BaseModelError, match="No pinned base model"):
        base_model("bert-large")


def _record(key: str, label: str, text: str) -> Record:
    return Record(id=key, scenario="s", expected=label, text=text)


GUARDED = [
    _record("opt", "DISENGAGED", "Agent: Hi. Customer: please do not call me again"),
    _record("bare", "UNCERTAIN", "Agent: Shall I send it? Customer: Yes."),
]
PLAIN = [
    _record("a", "INTERESTED", "Agent: Hi. Customer: send me the brochure for the upgrade"),
    _record("b", "UNCERTAIN", "Agent: Hi. Customer: maybe, I will have to think about it later"),
    _record("c", "DISENGAGED", "Agent: Hi. Customer: we already have a card, it is fine thanks"),
]


def test_training_data_leaves_out_what_the_pipelines_guards_decide() -> None:
    data = training_data([*GUARDED, *PLAIN], PLAIN)
    assert data.left_out == ("opt", "bare")
    assert [example.key for example in data.train] == ["a", "b", "c"]
    assert data.train[0].text == pipeline.prepare(PLAIN[0].text).scoped
    baseline = registry.get_scorer("baseline")
    for record in [*GUARDED, *PLAIN]:
        prepared = pipeline.prepare(record.text)
        assert guard_of(prepared) == pipeline.assess(prepared, baseline, PolicyParams()).guard


def test_training_data_needs_the_three_labels_and_a_val_item() -> None:
    with pytest.raises(TrainingError, match="2 of the three labels"):
        training_data(PLAIN[:2], PLAIN)
    with pytest.raises(TrainingError, match="val split holds no item"):
        training_data(PLAIN, [])
    assert "brochure" not in repr(training_data(PLAIN, PLAIN))  # no text in a repr


def test_finetune_needs_200_training_items() -> None:
    small = training_data(PLAIN, PLAIN)
    with pytest.raises(TrainingError, match=f"needs {MIN_ITEMS} or more training items"):
        check_size(small)
    many = training_data(
        [_record(f"k{n}", r.expected, r.text) for n in range(70) for r in PLAIN], PLAIN
    )
    check_size(many)  # 210 items

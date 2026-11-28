"""Run configs (ADR-0028): every config committed under `experiments/` parses, and a key
the model does not know is refused, wherever it is."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from intentguard.experiments.configs import ConfigError, load_config, parse_config
from intentguard.experiments.train_config import load_train_config

REPO = Path(__file__).resolve().parents[4]
EXPERIMENTS = REPO / "experiments"
PARITY = EXPERIMENTS / "benchmark" / "phase1-parity.toml"
MINIMAL = b"""
name = "tiny"
[dataset]
name = "wts-synthetic"
version = 1
path = "datasets/synthetic"
[[runs]]
model = "baseline"
split = "val"
"""


def test_every_config_under_experiments_parses() -> None:
    configs = sorted(EXPERIMENTS.rglob("*.toml"))

    assert PARITY in configs
    for path in configs:
        # A train config (`kind = "train"`, ADR-0031) has a loader of its own.
        is_train = tomllib.loads(path.read_text(encoding="utf-8")).get("kind") == "train"
        loaded = (
            load_train_config(path, repo_root=REPO)
            if is_train
            else load_config(path, repo_root=REPO)
        )
        assert loaded.path == path.relative_to(REPO).as_posix()
        assert len(loaded.sha256) == 64


def test_the_parity_config_holds_the_eight_published_rows() -> None:
    config = load_config(PARITY, repo_root=REPO).config

    assert (config.dataset.name, config.dataset.version, config.dataset.path) == (
        "wts-synthetic",
        1,
        "datasets/synthetic",
    )
    rows = {(run.model, run.prompt_style, run.split) for run in config.runs}
    assert rows == {
        (model, style, split)
        for model, style in (
            ("baseline", None),
            ("zeroshot", "direct"),
            ("zeroshot", "literal"),
            ("zeroshot", "role"),
        )
        for split in ("val", "test")
    }
    assert all(run.expect is not None and run.expect.accuracy is not None for run in config.runs)
    assert config.policy.params().threshold == 0.5


def test_a_minimal_config_takes_the_defaults() -> None:
    config = parse_config(MINIMAL, source="tiny.toml")

    assert (config.kind, config.seed, config.description) == ("eval", 0, "")
    assert (config.policy.threshold, config.policy.review_low, config.policy.review_high) == (
        0.5,
        0.4,
        0.6,
    )


@pytest.mark.parametrize(
    "document",
    [
        b'flavour = "mint"\n' + MINIMAL,  # at the top level
        MINIMAL.replace(b"[dataset]", b"[policy]\nthreshhold = 0.5\n[dataset]"),  # policy
        MINIMAL.replace(b'path = "datasets/synthetic"', b'path = "d"\nchecksum = "x"'),  # dataset
        MINIMAL + b"seeds = 3\n",  # in a run
        MINIMAL + b"expect = { acuracy = 0.5 }\n",  # in a run's expectation
    ],
    ids=["top", "policy", "dataset", "run", "expect"],
)
def test_unknown_keys_are_refused(document: bytes) -> None:
    with pytest.raises(ConfigError, match="does not validate"):
        parse_config(document, source="tiny.toml")


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (b'name = "tiny"', b'name = "tiny"\nkind = "train"'),  # train configs arrive in 4.3
        (b'split = "val"', b'split = "all"'),
        (b'model = "baseline"', b'model = "Base Line"'),
        (b"version = 1", b"version = -1"),
        (b'name = "tiny"', b'name = "tiny"\n[policy]\nreview_low = 0.7'),  # above the threshold
    ],
)
def test_values_outside_the_vocabulary_are_refused(old: bytes, new: bytes) -> None:
    with pytest.raises(ConfigError):
        parse_config(MINIMAL.replace(old, new, 1), source="tiny.toml")


def test_two_entries_for_one_model_and_split_are_refused() -> None:
    twice = MINIMAL + b'\n[[runs]]\nmodel = "baseline"\nsplit = "val"\n'

    with pytest.raises(ConfigError, match="two runs of baseline"):
        parse_config(twice, source="tiny.toml")


def test_a_file_that_is_not_toml_is_refused() -> None:
    with pytest.raises(ConfigError, match="not a TOML file"):
        parse_config(b"name = ", source="broken.toml")


def test_a_config_lives_in_a_folder_under_experiments(tmp_path: Path) -> None:
    for relative in ("tiny.toml", "experiments/tiny.toml", "elsewhere/x/tiny.toml"):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(MINIMAL)
        with pytest.raises(ConfigError, match="folder under experiments"):
            load_config(path, repo_root=tmp_path)
    outside = tmp_path.parent / "outside.toml"
    with pytest.raises(ConfigError, match="not inside the repository"):
        load_config(outside, repo_root=tmp_path)
    inside = tmp_path / "experiments" / "bench" / "tiny.toml"
    inside.parent.mkdir(parents=True)
    inside.write_bytes(MINIMAL)
    loaded = load_config(inside, repo_root=tmp_path)
    assert (loaded.path, loaded.results_folder) == (
        "experiments/bench/tiny.toml",
        "experiments/bench/results",
    )


SOURCE = b'source_run = "01a20106-1030-772d-9431-4857578bf50d"\n'
THRESHOLD = MINIMAL.replace(b'name = "tiny"', b'name = "tiny"\nkind = "threshold"') + SOURCE


def test_a_threshold_config_takes_the_question_9_defaults() -> None:
    """Cost ratios of 1, 2, 5 and 10 to 1, review costs of 0.1, 0.2 and 0.5, both
    objectives (ADR-0033)."""
    config = parse_config(THRESHOLD, source="pick.toml")

    settings = config.threshold_settings
    assert (settings.cost_ratios, settings.review_costs) == ((1, 2, 5, 10), (0.1, 0.2, 0.5))
    assert [str(o) for o in settings.objectives] == ["expected_loss", "accuracy"]
    assert str(config.runs[0].source_run) == "01a20106-1030-772d-9431-4857578bf50d"
    stated = parse_config(
        THRESHOLD.replace(
            b"[dataset]", b"[thresholds]\ncost_ratios = [3]\nreview_costs = []\n[dataset]"
        ),
        source="pick.toml",
    )
    assert (stated.threshold_settings.cost_ratios, stated.threshold_settings.review_costs) == (
        (3,),
        (),
    )


@pytest.mark.parametrize(
    ("document", "message"),
    [
        (THRESHOLD.replace(SOURCE, b""), "names the val run it reads"),
        (THRESHOLD.replace(b'split = "val"', b'split = "train"'), "never train"),
        (THRESHOLD.replace(b'split = "val"', b'split = "test"'), "names no source run"),
        (MINIMAL + SOURCE, "only a threshold entry names a source run"),
        (
            MINIMAL.replace(b"[dataset]", b"[thresholds]\ncost_ratios = [1]\n[dataset]"),
            "only a threshold config takes",
        ),
        (
            THRESHOLD.replace(b"[dataset]", b"[thresholds]\ncost_ratios = [0]\n[dataset]"),
            "cost ratio is a finite number over 0",
        ),
        (
            THRESHOLD.replace(b"[dataset]", b"[thresholds]\nreview_costs = [-0.1]\n[dataset]"),
            "review cost is a finite number at least 0",
        ),
        (
            THRESHOLD.replace(b"[dataset]", b"[thresholds]\ncost_ratios = [2, 2]\n[dataset]"),
            "cost ratios are distinct",
        ),
        (
            THRESHOLD.replace(b"[dataset]", b'[thresholds]\nobjectives = ["f1"]\n[dataset]'),
            "does not validate",
        ),
    ],
    ids=[
        "no-source",
        "train",
        "test-source",
        "eval-source",
        "eval-settings",
        "zero",
        "negative",
        "twice",
        "objective",
    ],
)
def test_a_threshold_config_is_refused_when_it_breaks_a_rule(document: bytes, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        parse_config(document, source="pick.toml")

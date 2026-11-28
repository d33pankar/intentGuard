"""A configuration's keys follow what defines its scores (ADR-0028): the model's pinned
weights, training data and prompt, the guards' patterns and the policy. `config` adds
the dataset version; `method` leaves it out, so the same test items under another
dataset meet the same method again."""

from __future__ import annotations

import re
from dataclasses import replace

import pytest

from intentguard.datasets.models import Dataset, DatasetVersion
from intentguard.domain import signals
from intentguard.domain.decisions import PolicyParams
from intentguard.experiments.services import Keys, ScorerIdentity, run_keys
from intentguard.scoring import baseline, zeroshot

BASELINE = ScorerIdentity("baseline", baseline.VERSION)
DIRECT = ScorerIdentity("zeroshot", zeroshot.VERSION, "direct")


def _version(name: str = "wts-synthetic", content: str = "0" * 64) -> DatasetVersion:
    """An unsaved version: the keys read its dataset's name, its number and its hash."""
    return DatasetVersion(dataset=Dataset(name=name), version=1, content_sha256=content)


def _keys(scorer: ScorerIdentity = BASELINE, **policy: float) -> Keys:
    return run_keys(kind="eval", scorer=scorer, params=PolicyParams(**policy), version=_version())


def test_the_same_configuration_has_the_same_keys() -> None:
    assert _keys() == _keys()
    assert re.fullmatch(r"[0-9a-f]{64}", _keys().config)
    assert _keys().config != _keys().method


def test_the_dataset_moves_the_config_key_only() -> None:
    elsewhere = run_keys(
        kind="eval", scorer=BASELINE, params=PolicyParams(), version=_version("wts-copy", "1" * 64)
    )

    assert elsewhere.config != _keys().config
    assert elsewhere.method == _keys().method


def test_the_policy_and_the_prompt_style_move_both_keys() -> None:
    for other in (
        _keys(threshold=0.55),
        _keys(DIRECT),
        _keys(replace(DIRECT, prompt_style="role")),
    ):
        assert other.config != _keys().config and other.method != _keys().method


def test_training_data_moves_the_baselines_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    before = _keys()
    monkeypatch.setattr(baseline, "CLEAR_CORPUS", (*baseline.CLEAR_CORPUS, ("Call me.", 1)))

    assert _keys().method != before.method


def test_a_prompt_template_or_a_pinned_revision_moves_the_zero_shot_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before, baseline_before = _keys(DIRECT), _keys()
    style = zeroshot.PROMPT_STYLES["direct"]
    monkeypatch.setitem(
        zeroshot.PROMPT_STYLES, "direct", replace(style, template="The customer is {label}.")
    )
    templated = _keys(DIRECT)
    monkeypatch.setattr(zeroshot, "ARTIFACT", replace(zeroshot.ARTIFACT, revision="0" * 40))

    assert len({before.method, templated.method, _keys(DIRECT).method}) == 3
    assert _keys() == baseline_before  # the baseline's keys do not move with them


def test_the_guards_patterns_move_every_models_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    before = (_keys(), _keys(DIRECT))
    monkeypatch.setattr(
        signals, "_OPT_OUT_RES", (*signals._OPT_OUT_RES, re.compile(r"never call again"))
    )

    after = (_keys(), _keys(DIRECT))
    assert all(old.method != new.method for old, new in zip(before, after, strict=True))

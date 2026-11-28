"""Guard sets leave every recorded key where it was (ADR-0037, ADR-0028).

A run's config and method keys hash the guards through `pipeline.parameters`. Guard set `v1`
is the rules as they stood when the keys were recorded, so a config that names no set, which
means `v1`, must keep its keys: this recomputes the keys of every export committed under
`experiments/` (what each was recorded with: the model's identity and behaviour, the policy,
the dataset version's name, number and content hash, and the guards its config names, `v1` where
it names none) and compares them with the keys the export carries. Nothing is read from a
dataset's files, and nothing under `experiments/datasets/`."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from intentguard.datasets.models import Dataset, DatasetVersion
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.guards import V1, V2, GuardSet, guard_set
from intentguard.experiments import configs
from intentguard.experiments.export_format import EXPORT_FORMAT
from intentguard.experiments.services import ScorerIdentity, run_keys
from intentguard.experiments.services.entry_models import EntryModel
from intentguard.experiments.services.rules import FUSION_KEY, effective_settings, fusion_settings
from intentguard.experiments.services.thresholds import behaviour_of as threshold_behaviour
from intentguard.experiments.services.thresholds import settings_from
from intentguard.scoring import pipeline, registry
from intentguard.scoring.baseline import VERSION as BASELINE_VERSION

REPO = Path(__file__).resolve().parents[4]
EXPERIMENTS = REPO / "experiments"
# The hash every run key carried before guard sets existed (slice 4.10): `v1`'s.
V1_SHA256 = "cfde685813e932524c913fe3ca5e1aeb40e089e86e7e00f271b11f43fadcca07"


def _exports() -> list[Path]:
    """The run exports beside the configs (`<name>/results/<run id>.json`). A dataset's own
    folder holds items, never a config or a run: it is not read."""
    found: list[Path] = []
    for folder in sorted(EXPERIMENTS.iterdir()):
        if folder.is_dir() and folder.name != "datasets":
            found.extend(sorted((folder / "results").glob("*.json")))
    return found


def _runs() -> list[dict[str, Any]]:
    runs = []
    for path in _exports():
        document = json.loads(path.read_text(encoding="utf-8"))
        if document.get("format") == EXPORT_FORMAT:
            runs.append(document["run"])
    return runs


RUNS = _runs()


def _calibration_of(model: str, style: str) -> dict[str, object] | None:
    """The calibration a model has for a style: the one its `calibrate` run recorded."""
    for run in RUNS:
        if run["kind"] == "calibrate" and (run["model_name"], run["prompt_style"]) == (
            model,
            style,
        ):
            block = run["metrics"]["calibration"]
            return {"method": block["method"], "params": block["params"]}
    return None


def _behaviours(run: Mapping[str, Any]) -> list[dict[str, object]]:
    """What the run's method could have been keyed with: a built-in's behaviour by name, a
    bundle's by its family (tried in turn: an export names the bytes, not the family)."""
    name, style = run["model_name"], run["prompt_style"] or None
    bundle = run["artifacts"].get("bundle_sha256")
    if name in registry.SPECS:
        scores: list[dict[str, object]] = [registry.behaviour(name, style)]
    elif bundle:
        scores = [registry.bundle_behaviour(family, bundle) for family in registry.BUNDLE_FAMILIES]
    else:  # a train run's `not_run`: its recipe, as `training._recipe` states it
        scores = [
            {"family": family, "training": run["config"]["train"]}
            for family in registry.BUNDLE_FAMILIES
        ]
    entry_identity = ScorerIdentity(name, run["model_version"], style)
    params = PolicyParams(**run["params"])
    kind = run["kind"]
    if kind == "calibrate":
        method = run["metrics"]["calibration"]["method"]
        return [{**one, "calibration": method} for one in scores]
    if kind not in ("threshold", "fusion"):
        return scores
    calibration = _calibration_of(name, run["prompt_style"])
    out = []
    for one in scores:
        entry = EntryModel(entry_identity, None, None if name in registry.SPECS else one)
        if kind == "threshold":
            stated = configs.ThresholdSettings.model_validate(effective_settings(run["config"]))
            out.append(threshold_behaviour(entry, settings_from(stated), calibration))
        else:
            calibrated = any(spec.get("calibrated") for spec in run["config"]["runs"])
            fused = fusion_settings(run["config"], params).as_dict()
            out.append(
                {**one, FUSION_KEY: {**fused, "calibration": calibration if calibrated else None}}
            )
    return out


def _keys(
    run: Mapping[str, Any], behaviour: dict[str, object], guards: GuardSet
) -> tuple[str, str]:
    version = DatasetVersion(
        dataset=Dataset(name=run["dataset"]),
        version=int(run["dataset_version"]),
        content_sha256=run["data_sha256"],
    )
    keys = run_keys(
        kind=run["kind"],
        scorer=ScorerIdentity(run["model_name"], run["model_version"], run["prompt_style"] or None),
        params=PolicyParams(**run["params"]),
        version=version,
        behaviour=behaviour,
        guards=guards,
    )
    return keys.config, keys.method


def test_the_exports_are_there() -> None:
    kinds = {run["kind"] for run in RUNS}
    assert len(RUNS) >= 104
    assert kinds >= {"eval", "calibrate", "threshold", "fusion", "train"}


@pytest.mark.parametrize("run", RUNS, ids=lambda run: f"{run['kind']}-{run['id'][:8]}")
def test_a_committed_runs_keys_are_recomputed_unchanged(run: Mapping[str, Any]) -> None:
    recorded = (run["config_key"], run["method_key"])
    assert recorded != ("", "")
    # A config that names no guard set is v1; a run that read one (`guards = "v2"`, the
    # Hinglish track's) recorded its config with the name, and its keys hash that set.
    guards = guard_set((run["config"] or {}).get("guards", V1.name))
    assert any(_keys(run, behaviour, guards) == recorded for behaviour in _behaviours(run)), (
        f"{run['kind']} run {run['id']}: its keys cannot be recomputed from its export"
    )


def test_the_default_guard_set_is_the_one_every_recorded_key_hashed() -> None:
    assert V1.rules_sha256() == V1_SHA256
    assert pipeline.parameters() == pipeline.parameters(V1)
    assert pipeline.parameters()["guard_rules_sha256"] == V1_SHA256


def test_a_config_that_names_no_guard_set_is_v1_and_records_the_config_as_before() -> None:
    config = configs.parse_config(
        b'name = "x"\n[dataset]\nname = "d"\nversion = 1\npath = "p"\n'
        b'[[runs]]\nmodel = "baseline"\nsplit = "val"\n',
        source="x.toml",
    )

    assert config.guards == "v1" and config.guard_set is V1
    assert "guards" not in configs.parsed_config(config)
    named = configs.parse_config(
        b'name = "x"\nguards = "v2"\n[dataset]\nname = "d"\nversion = 1\npath = "p"\n'
        b'[[runs]]\nmodel = "baseline"\nsplit = "val"\n',
        source="x.toml",
    )
    assert named.guard_set is V2
    assert configs.parsed_config(named)["guards"] == "v2"


def test_naming_v2_moves_both_keys_and_naming_v1_moves_none() -> None:
    run = next(run for run in RUNS if run["kind"] == "eval" and run["model_name"] == "baseline")
    behaviour = registry.behaviour("baseline", None)

    assert run["model_version"] == BASELINE_VERSION
    assert _keys(run, behaviour, V1) == (run["config_key"], run["method_key"])
    v2 = _keys(run, behaviour, V2)
    assert v2[0] != run["config_key"] and v2[1] != run["method_key"]


def test_an_unknown_guard_set_is_refused() -> None:
    with pytest.raises(configs.ConfigError, match="guards is one of"):
        configs.parse_config(
            b'name = "x"\nguards = "v3"\n[dataset]\nname = "d"\nversion = 1\npath = "p"\n'
            b'[[runs]]\nmodel = "baseline"\nsplit = "val"\n',
            source="x.toml",
        )

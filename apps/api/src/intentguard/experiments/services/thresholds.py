"""Threshold runs (ADR-0033): a `threshold` config's entries, run by `run_config` beside
the `eval` ones.

- A val entry names the recorded val run it reads (`source_run`): an `eval` run of the
  entry's model, policy and dataset version, from a config at a clean commit, the
  project's or the run owner's own (`rules.check_source`, the rule an import meets too).
  A test run is refused by the split guard: a threshold is never chosen on test items.
  The entry scores nothing: its rows are the source's, row for row, and its block
  (`scoring.thresholds.selection_block`) holds each threshold and band chosen by cost
  ratio and objective. The scores it reads are calibrated when the model has a
  calibration for the style, and raw otherwise; the block says which, and names the
  calibration's numbers.
- A test entry scores the test split through the worker's pipeline, as an `eval` test
  entry does (a final run, then reproductions, each claiming its slot first), and
  applies the values its selection run froze (`frozen_block`), with that run's
  calibration, never the registry's of the moment.
- The configuration's keys add the settings and the calibration to the model's
  behaviour, so a val run and its test run share them, and a model calibrated after a
  selection is a new configuration. A source must have this build's `eval` key for the
  model (`rules.eval_key`): one scored before a guard, a prompt or a pinned revision
  changed is refused, and the block keeps the key it was checked against
  (`source_config_key`) for an import to check.
- The settings are the config's `[thresholds]`, or the defaults when it states none,
  always through the config model (`ThresholdSettings`), which bounds them: an export
  cannot name settings its config does not.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from typing import Any

from intentguard.core.errors import InvalidInputError
from intentguard.datasets import selectors as dataset_selectors
from intentguard.datasets.models import DatasetVersion
from intentguard.domain.costs import STOP_OR_CONTINUE
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.guards import V1, GuardSet
from intentguard.experiments import selectors
from intentguard.experiments.configs import ThresholdSettings
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.services.entry_models import EntryModel
from intentguard.experiments.services.rules import (
    THRESHOLDS_KEY,
    RunRefusedError,
    check_source,
    effective_settings,
    eval_key,
    rows_of,
)
from intentguard.modelregistry import selectors as model_selectors
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs.models import Organization
from intentguard.scoring import registry
from intentguard.scoring.benchmark import BOOTSTRAP_SEED, Row
from intentguard.scoring.thresholds import (
    Settings,
    ThresholdError,
    frozen_block,
    selection_block,
)

SOURCE_RUN_ID = "source_run_id"
SOURCE_CONFIG_KEY = "source_config_key"


def settings_from(config: ThresholdSettings) -> Settings:
    return Settings(
        cost_ratios=tuple(config.cost_ratios),
        review_costs=tuple(config.review_costs),
        objectives=tuple(str(objective) for objective in config.objectives),
    )


def check_judged(version: DatasetVersion, split: str, *, label: str) -> None:
    """Refuse, before anything is read or scored, a split with no item whose gold label is
    INTERESTED or DISENGAGED: no threshold is judged on it, and a test split read for
    nothing would still be a look. Only the registry's labels are read."""
    if not any(
        item.label in STOP_OR_CONTINUE for item in dataset_selectors.split_items(version, split)
    ):
        msg = f"{label}: {version} holds no stop-or-continue item in its {split} split"
        raise InvalidInputError(msg)


def calibration_of(model: ModelVersion | None, prompt_style: str | None) -> dict[str, Any] | None:
    """The numbers of the version's calibration for the style, or None (raw scores)."""
    if model is None:
        return None
    calibration = model_selectors.calibration_for(model, prompt_style)
    if calibration is None:
        return None
    return {"method": calibration.method, "params": calibration.params}


def behaviour_of(
    entry: EntryModel, settings: Settings, calibration: Mapping[str, Any] | None
) -> dict[str, object]:
    """What defines a threshold configuration's output: the model's behaviour, the
    settings and the calibration its scores pass through, as values (never row ids)."""
    identity = entry.identity
    scores = entry.behaviour or registry.behaviour(identity.name, identity.prompt_style)
    return {
        **scores,
        THRESHOLDS_KEY: {
            **settings.as_dict(),
            "calibration": None if calibration is None else dict(calibration),
        },
    }


def source_of(
    run_id: uuid.UUID,
    *,
    label: str,
    owner: Organization | None,
    version: DatasetVersion,
    entry: EntryModel,
    params: PolicyParams,
    guards: GuardSet = V1,
) -> ExperimentRun:
    """The val run a threshold entry reads, checked before anything is recorded: among
    the rest, its key is this build's `eval` key for the entry's model, with the guard set
    the threshold config names (a source scored by other guards is refused)."""
    source = selectors.readable_run(owner, run_id)
    if source is None:
        whose = "the project" if owner is None else f"{owner.slug}"
        msg = f"{label}: {whose} may read no run {run_id}"
        raise InvalidInputError(msg)
    check_source(
        source,
        label=label,
        owner=owner,
        version=version,
        scorer=entry.identity,
        params=asdict(params),
        model=entry.model,
        config_key=eval_key(
            scorer=entry.identity,
            params=params,
            version=version,
            behaviour=entry.behaviour,
            guards=guards,
        ),
    )
    return source


def source_artifacts(source: ExperimentRun) -> dict[str, object]:
    """What a selection records of the bytes behind its rows: a trained model's bundle
    checksum, as its source recorded it (ADR-0031)."""
    artifacts = source.artifacts if isinstance(source.artifacts, dict) else {}
    scored = artifacts.get("bundle_sha256")
    return {"bundle_sha256": scored} if scored else {}


def selection(
    rows: Sequence[Row],
    settings: Settings,
    calibration: Mapping[str, Any] | None,
    *,
    seed: int,
    source_id: uuid.UUID | str,
    source_config_key: str,
) -> dict[str, object]:
    """A selection run's block, naming the run its rows came from and that run's key."""
    return {
        **selection_block(rows, settings, calibration, seed=seed),
        SOURCE_RUN_ID: str(source_id),
        SOURCE_CONFIG_KEY: source_config_key,
    }


def frozen(rows: Sequence[Row], chosen_by: ExperimentRun, *, seed: int) -> dict[str, object]:
    """A test run's block: the values `chosen_by` froze, applied to the test rows."""
    chosen = chosen_by.threshold
    if chosen is None:
        msg = f"run {chosen_by.pk} is not a threshold run: it froze no threshold"
        raise ThresholdError(msg)
    return {**frozen_block(rows, chosen, seed=seed), SOURCE_RUN_ID: None, SOURCE_CONFIG_KEY: None}


def block_again(
    *,
    purpose: str,
    rows: Sequence[Row],
    recorded: Mapping[str, Any],
    config: Mapping[str, Any],
    seed: int | None,
    selected_by: ExperimentRun | None,
) -> dict[str, object]:
    """An imported run's block computed again from its rows: a selection's from its
    config's settings (the defaults when it states none, bounded by the config model)
    and the calibration it recorded, a test run's from what its selection froze."""
    seed = BOOTSTRAP_SEED if seed is None else seed
    try:
        if purpose == "selection":
            try:
                settings = settings_from(
                    ThresholdSettings.model_validate(effective_settings(config))
                )
            except ValueError:
                raise ThresholdError("its config's settings do not validate") from None
            return selection(
                rows,
                settings,
                recorded.get("calibration"),
                seed=seed,
                source_id=str(recorded.get(SOURCE_RUN_ID)),
                source_config_key=str(recorded.get(SOURCE_CONFIG_KEY)),
            )
        if selected_by is None:
            raise ThresholdError("a test threshold run follows a selection run")
        return frozen(rows, selected_by, seed=seed)
    except ThresholdError as exc:
        raise RunRefusedError(f"its thresholds cannot be computed again ({exc})") from None


def source_run_id(recorded: Mapping[str, Any] | None) -> uuid.UUID | None:
    """The run a recorded selection block names, or None."""
    value = None if recorded is None else recorded.get(SOURCE_RUN_ID)
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        raise RunRefusedError(f"its block names no run ({value!r})") from None


__all__ = [
    "behaviour_of",
    "block_again",
    "calibration_of",
    "check_judged",
    "frozen",
    "rows_of",
    "selection",
    "settings_from",
    "source_artifacts",
    "source_of",
    "source_run_id",
]

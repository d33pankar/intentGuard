"""Recording runs (ADR-0028). Every run meets the registry's rules
(`experiments.services.rules`) before it is written, whoever records it: the
command line here, an import in `transfer`.

A run row holds its metrics, intervals and per-item rows (ids, labels, scores,
never text), its config, commit and environment, the dataset version it read, the
hash of the split it read, and its two keys.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import PurePosixPath
from typing import Any, Protocol

from django.db import IntegrityError, transaction

from intentguard.core.db import violated_constraint
from intentguard.datasets import selectors as dataset_selectors
from intentguard.datasets.models import DatasetVersion
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.guards import V1, GuardSet
from intentguard.domain.research import RunKind
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.provenance import GitState
from intentguard.experiments.services.rules import (
    FinalRunExistsError,
    Keys,
    RunFacts,
    ScorerIdentity,
    check_rules,
    eval_key,
    model_behaviour,
    not_run_figures,
    run_keys,
)
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs.models import Organization
from intentguard.scoring.benchmark import Row, metrics

FINAL_INDEXES = frozenset({"uniq_experimentrun_final", "uniq_experimentrun_final_items"})
RESULTS_FOLDER = "results"


class ConfigFile(Protocol):
    """The config file a run came from: an `eval` or `calibrate` config
    (`configs.LoadedConfig`) or a `train` config (`train_config.LoadedTrainConfig`)."""

    @property
    def path(self) -> str: ...

    @property
    def sha256(self) -> str: ...

    @property
    def parsed(self) -> dict[str, Any]: ...


@dataclass(frozen=True, slots=True)
class DataUsed:
    version: DatasetVersion
    sha256: str  # the content hash as verified when the run read the data


@dataclass(frozen=True, slots=True)
class NewRun:
    """Everything a run row records, before it is written."""

    name: str
    purpose: str
    split: str
    scorer: ScorerIdentity
    params: PolicyParams
    rows: Sequence[Row]
    data: DataUsed
    seed: int
    duration_ms: int
    git: GitState | None
    environment: Mapping[str, object]
    kind: str = "eval"
    # The guard set the rows were scored with (ADR-0037): part of the run's keys.
    guards: GuardSet = V1
    config: ConfigFile | None = None
    registered_model: ModelVersion | None = None
    selected_by: ExperimentRun | None = None
    reproduced: bool | None = None
    artifacts: Mapping[str, object] = field(default_factory=dict)
    # What defines a bundle model's scores (`registry.bundle_behaviour`); None for a
    # built-in, whose behaviour the registry knows by name.
    behaviour: Mapping[str, object] | None = None
    # A `calibrate` run's calibration and figures (`scoring.calibration_fit`), kept in
    # its metrics under `calibration` (ADR-0031).
    calibration: Mapping[str, object] | None = None
    # A `train` run the probe refused (ADR-0031): the probe's figures, and no rows.
    not_run: Mapping[str, object] | None = None
    # A `threshold` run's block (`scoring.thresholds`), kept in its metrics under
    # `threshold`, and for its selection the val run whose rows it read (ADR-0033).
    threshold: Mapping[str, object] | None = None
    source_run: ExperimentRun | None = None
    # The run's id when the caller chose it first (`manage.py train --register` names the
    # run in its candidate's metrics before the run is written; a fusion selection names
    # it as its learned numbers' `fitted_by`); a new one otherwise.
    run_id: uuid.UUID | None = None
    # A `fusion` run's block (`scoring.fusion_runs`), kept in its metrics under `fusion`:
    # its texts, choices, figures and per case, pattern and method rows (slice 4.9). Such
    # a run has no item rows.
    fusion: Mapping[str, object] | None = None


def export_path(config_path: str, run_id: object) -> str:
    """Where a config's run is exported, relative to the repository: `results/` beside
    the config file."""
    return (PurePosixPath(config_path).parent / RESULTS_FOLDER / f"{run_id}.json").as_posix()


def record_run(new: NewRun, *, owner: Organization | None = None) -> ExperimentRun:
    """Write one run for `owner` (`None`: the project) after checking the registry's
    rules; the metrics, intervals and rows come from `new.rows` and `new.seed`."""
    keys = run_keys(
        kind=new.kind,
        scorer=new.scorer,
        params=new.params,
        version=new.data.version,
        behaviour=new.behaviour,
        guards=new.guards,
    )
    facts = RunFacts(
        label=f"{new.scorer.name} on {new.split}",
        purpose=new.purpose,
        split=new.split,
        keys=keys,
        split_sha256=dataset_selectors.split_sha256_of(new.data.version, new.split),
        version=new.data.version,
        data_sha256=new.data.sha256,
        rows=new.rows,
        from_config=new.config is not None,
        commit=new.git.commit if new.git else "",
        dirty=new.git.dirty if new.git else None,
        selected_by=new.selected_by,
        reproduced=new.reproduced,
        model_org_id=None if new.registered_model is None else new.registered_model.org_id,
        not_run=new.not_run is not None and new.kind == RunKind.TRAIN,
        kind=new.kind,
        scorer=new.scorer,
        params=asdict(new.params),
        registered_model=new.registered_model,
        threshold=new.threshold,
        source_run=new.source_run,
        config=None if new.config is None else new.config.parsed,
        source_key_now=_source_key_now(new),
        fusion=new.fusion,
        run_id=new.run_id,
    )
    check_rules(facts, owner)
    return insert_run(_row(new, facts, owner))


def _source_key_now(new: NewRun) -> str | None:
    """For a threshold selection, this build's `eval` key of its model, pipeline, policy
    and dataset version: the key its source must have (ADR-0033)."""
    if new.kind != RunKind.THRESHOLD or new.source_run is None or new.behaviour is None:
        return None
    return eval_key(
        scorer=new.scorer,
        params=new.params,
        version=new.data.version,
        behaviour=model_behaviour(new.behaviour) or None,
        guards=new.guards,
    )


def insert_run(run: ExperimentRun, *, raw: bool = False) -> ExperimentRun:
    """Insert a checked run. A final run that loses a race to another meets a partial
    unique index and is refused as the check would have refused it. `raw` writes the
    timestamps as given, as loading a fixture does: an import keeps them."""
    try:
        with transaction.atomic():
            if raw:
                run.save_base(raw=True, force_insert=True)
            else:
                run.save(force_insert=True)
    except IntegrityError as exc:
        if violated_constraint(exc) in FINAL_INDEXES:
            msg = f"Run {run.pk}: another final run of these test items committed first"
            raise FinalRunExistsError(msg) from None
        raise
    return run


def _row(new: NewRun, facts: RunFacts, owner: Organization | None) -> ExperimentRun:
    """The unsaved row: its id is set, so its export path can name it."""
    rows: object = []
    if new.not_run is not None:
        figures = not_run_figures(new.not_run)
    elif new.kind == RunKind.FUSION:
        figures = {}
    else:
        figures = metrics(new.rows, seed=new.seed)
        rows = figures.pop("rows")
    if new.calibration is not None:
        figures["calibration"] = dict(new.calibration)
    if new.threshold is not None:
        figures["threshold"] = dict(new.threshold)
    if new.fusion is not None:
        figures["fusion"] = dict(new.fusion)
    keys: Keys = facts.keys
    run = ExperimentRun(
        **({"id": new.run_id} if new.run_id is not None else {}),
        org=owner,
        name=new.name,
        kind=new.kind,
        purpose=new.purpose,
        split=new.split,
        model_name=new.scorer.name,
        model_version=new.scorer.version,
        prompt_style=new.scorer.prompt_style or "",
        dataset=new.data.version.dataset_name,
        dataset_version=str(new.data.version.version),
        params=asdict(new.params),
        metrics=figures,
        rows=rows,
        config_key=keys.config,
        method_key=keys.method,
        split_sha256=facts.split_sha256,
        commit=facts.commit,
        dirty=facts.dirty,
        data_version=new.data.version,
        data_sha256=new.data.sha256,
        registered_model=new.registered_model,
        selected_by=new.selected_by,
        seed=new.seed,
        environment=dict(new.environment),
        duration_ms=new.duration_ms,
        reproduced=new.reproduced,
    )
    if new.config is not None:
        run.config_path = new.config.path
        run.config_sha256 = new.config.sha256
        run.config = new.config.parsed
        # Only the project's runs are exported (ADR-0028): a tenant's stays in its database.
        exported = {"export": export_path(new.config.path, run.pk)} if owner is None else {}
        run.artifacts = {**new.artifacts, **exported}
    else:
        run.artifacts = dict(new.artifacts)
    return run

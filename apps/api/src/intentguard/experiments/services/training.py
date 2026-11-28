"""Training a config (ADR-0031), the work behind `manage.py train`:

1. read the config and the commit, and refuse a tree with changes unless the run may
   go on with `allow_dirty` (and records `dirty`); the dataset's files are always
   tracked and equal to HEAD;
2. register the dataset version on demand, verify its checksum, and read train and
   val only, through `FileDataset.records` as a selection run reads them; each text is
   prepared as the worker prepares it, and the train items a guard decides are left
   out (`scoring.training.training_data`);
3. with `probe` (always for `finetune`), time 20 optimizer steps on a throwaway copy;
   a configuration predicted over 30 minutes is not run, and its run records the
   probe's figures and no rows;
4. train with the config's seed, and score val through the worker's pipeline: a
   `train` run with purpose `selection`;
5. with `register`, export the bundle (parity checked against the model as trained),
   build it, check it as registration does and score val with the scorer the worker
   builds from those bytes, keep a copy in `var/artifacts/<sha256>.zip`, then record
   the run (with `artifacts.bundle_sha256` the bundle's as built and verified) and
   register the candidate in one transaction.

A model belongs to whoever owns the data that trained it (question 7): the files in the
repository are the project's synthetic datasets, so a registered model is the
project's candidate (`org` null, written as the system) and its run the project's, its
export beside the config. With `org` it is that organization's candidate and its run
the organization's, which stays in its database. A model that fails to score fails the
command: nothing is recorded in its place.
"""

from __future__ import annotations

import importlib.util
import shutil
import tempfile
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from django.db import transaction

from intentguard.core.errors import ConflictError
from intentguard.domain.auth import Permission
from intentguard.domain.research import RunKind, RunPurpose, headline_metrics
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.provenance import GitState, environment, git_state, uncommitted
from intentguard.experiments.services.execute import DirtyTreeError, ReadData, resolve_data
from intentguard.experiments.services.rules import ScorerIdentity
from intentguard.experiments.services.runs import NewRun, record_run
from intentguard.experiments.services.transfer import write_export
from intentguard.experiments.train_config import LoadedTrainConfig
from intentguard.modelregistry import selectors as model_selectors
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import (
    ModelVersionTakenError,
    check_bundle,
    register_candidate,
    register_project_candidate,
)
from intentguard.orgs.context import SystemActor
from intentguard.orgs.models import Organization
from intentguard.scoring import artifacts, bundles, registry
from intentguard.scoring.benchmark import Record, Row, evaluate
from intentguard.scoring.benchmark import metrics as benchmark_metrics
from intentguard.scoring.protocol import Scorer
from intentguard.scoring.training import (
    Probe,
    TrainedModel,
    Trainer,
    TrainingData,
    TrainingError,
    always_probes,
    trainer_for,
    training_data,
)

ACTOR = "train"
SELECTION = RunPurpose.SELECTION.value
VAL = "val"
ARTIFACTS = ("var", "artifacts")
GIB = 1024**3
MIN_FREE_BYTES = 5 * GIB  # the plan's rule: stop below 5 GiB free


class TrainRefusedError(ConflictError):
    code = "train_refused"
    title = "The configuration cannot be trained here"


@dataclass(frozen=True, slots=True)
class TrainOutcome:
    run: ExperimentRun
    probe: Probe | None = None
    model: ModelVersion | None = None  # the candidate `register` wrote
    bundle: Path | None = None  # its kept copy under var/artifacts/
    export: Path | None = None  # a project run's export beside its config
    checks: Mapping[str, object] = field(default_factory=dict)

    @property
    def not_run(self) -> bool:
        return self.probe is not None and not self.probe.within_limit


@dataclass(frozen=True, slots=True)
class _Context:
    loaded: LoadedTrainConfig
    repo_root: Path
    git: GitState
    data: ReadData
    records: Mapping[str, list[Record]]
    examples: TrainingData
    trainer: Trainer
    owner: Organization | None
    environment: Mapping[str, object]

    @property
    def identity(self) -> ScorerIdentity:
        model = self.loaded.config.model
        return ScorerIdentity(model.name, model.version, None)


def _quiet(_: str) -> None:
    return None


def artifacts_folder(repo_root: Path) -> Path:
    """Where kept bundles go: `var/artifacts/`, which git ignores and `just reset`
    leaves alone."""
    return repo_root.joinpath(*ARTIFACTS)


def check_disk(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(folder).free
    if free < MIN_FREE_BYTES:
        msg = f"{free / GIB:.1f} GiB free on the disk; training stops below {MIN_FREE_BYTES // GIB}"
        raise TrainRefusedError(msg)


def train_config(
    loaded: LoadedTrainConfig,
    *,
    repo_root: Path,
    register: bool = False,
    org: Organization | None = None,
    probe: bool = False,
    allow_dirty: bool = False,
    download: bool = False,
    say: Callable[[str], None] = _quiet,
) -> TrainOutcome:
    """Train one config; see the module docstring for the steps."""
    config = loaded.config
    if org is not None and not register:
        msg = "An organization's run registers its model: pass register with org"
        raise TrainRefusedError(msg)
    git = _checked_tree(loaded, repo_root=repo_root, allow_dirty=allow_dirty)
    if register:
        _check_free(org, config.model.name, config.model.version)
    trainer = trainer_for(config.train, download=download)
    trainer.check_ready()  # cheap refusals first: nothing here imports torch
    _check_packages(trainer)
    if download or register or config.train.rung != "tfidf":
        # Bundles go to var/artifacts/, base models to the model cache: both volumes.
        check_disk(artifacts_folder(repo_root))
        check_disk(artifacts.cache_dir())
    data = resolve_data(config.dataset, repo_root=repo_root)
    records = {split: data.files.records(split, purpose=SELECTION) for split in ("train", VAL)}
    examples = training_data(records["train"], records[VAL], config.guard_set)
    trainer.check_data(examples)  # before the environment, which imports torch
    context = _Context(
        loaded,
        repo_root,
        git,
        data,
        records,
        examples,
        trainer,
        org,
        {**environment(repo_root), "training": dict(trainer.environment())},
    )
    say(
        f"{config.name}: {data.used.version}, {len(examples.train)} training item(s) "
        f"({len(examples.left_out)} left out by a guard), {len(examples.val)} val; "
        f"commit {git.commit}{' (dirty)' if git.dirty else ''}"
    )
    measured = _probe(context, say) if probe or always_probes(trainer) else None
    if measured is not None and not measured.within_limit:
        return TrainOutcome(_not_run(context, measured), probe=measured)
    started = time.perf_counter()
    model = trainer.train(examples)
    say(f"trained: {dict(model.details())}")
    if not register:
        return _project_run(context, model, measured, started)
    return _registered(context, model, measured, started)


def _check_packages(trainer: Trainer) -> None:
    """An encoder rung needs the `train` group: refused before the dataset is read."""
    missing = [name for name in trainer.requires if importlib.util.find_spec(name) is None]
    if missing:
        msg = (
            f"The {trainer.rung} rung needs the train dependency group ({', '.join(missing)} "
            "missing): run it with `just train`, which runs `uv run --group train`"
        )
        raise TrainRefusedError(msg)


def _checked_tree(loaded: LoadedTrainConfig, *, repo_root: Path, allow_dirty: bool) -> GitState:
    git = git_state(repo_root)
    if allow_dirty:
        return git
    if git.dirty:
        msg = "The tree has changes: commit them first (a selection run may pass --allow-dirty)"
        raise DirtyTreeError(msg)
    if uncommitted(repo_root, [loaded.path]):
        msg = f"{loaded.path} is not committed as it is: commit it first"
        raise DirtyTreeError(msg)
    return git


def _check_free(org: Organization | None, name: str, version: str) -> None:
    """Refused before anything trains: the owner already has this version."""
    if org is None:
        if model_selectors.versions_named(None, name).filter(version=version).exists():
            raise ModelVersionTakenError(f"The project already has {name} {version}")
    elif model_selectors.version_named(org, name, version) is not None:
        raise ModelVersionTakenError(f"The organization already has {name} {version}")


def _probe(context: _Context, say: Callable[[str], None]) -> Probe:
    measured = context.trainer.probe(context.examples)
    figures = measured.describe()
    verdict = "within" if measured.within_limit else "OVER"
    say(
        f"probe: {figures['seconds_per_step']} s per step over {measured.steps} step(s); "
        f"{measured.planned_steps} planned, about {figures['predicted_seconds']} s, "
        f"{verdict} the {measured.limit_seconds:.0f} s limit"
    )
    return measured


def _training_block(context: _Context, model: TrainedModel | None) -> dict[str, object]:
    settings = context.loaded.config.train
    block: dict[str, object] = {
        "rung": settings.rung,
        "family": context.trainer.family,
        "seed": settings.seed,
        "items": len(context.examples.train),
        "label_counts": context.examples.counts(),
        "left_out": list(context.examples.left_out),
    }
    if model is not None:
        block.update(details=dict(model.details()), base_model=model.base_model)
    return block


def _new_run(
    context: _Context,
    *,
    rows: list[Row],
    duration_ms: int,
    artifacts: Mapping[str, object],
    behaviour: Mapping[str, object],
    not_run: Mapping[str, object] | None = None,
    registered: ModelVersion | None = None,
    run_id: uuid.UUID | None = None,
) -> NewRun:
    config = context.loaded.config
    return NewRun(
        run_id=run_id,
        registered_model=registered,
        name=config.name,
        kind=RunKind.TRAIN.value,
        guards=config.guard_set,
        purpose=SELECTION,
        split=VAL,
        scorer=context.identity,
        params=config.policy.params(),
        rows=rows,
        data=context.data.used,
        seed=config.seed,
        duration_ms=duration_ms,
        git=context.git,
        environment=context.environment,
        config=context.loaded,
        artifacts=artifacts,
        behaviour=behaviour,
        not_run=not_run,
    )


def _recipe(context: _Context) -> dict[str, object]:
    """What defines an unregistered model's scores: its family and its training
    configuration (the dataset version is in the config key already)."""
    return {
        "family": context.trainer.family,
        "training": context.loaded.config.train.model_dump(mode="json"),
    }


def _not_run(context: _Context, measured: Probe) -> ExperimentRun:
    run = record_run(
        _new_run(
            context,
            rows=[],
            duration_ms=0,
            artifacts={"training": _training_block(context, None)},
            behaviour=_recipe(context),
            not_run=measured.describe(),
        ),
        owner=context.owner,
    )
    if context.owner is None:
        write_export(run, repo_root=context.repo_root)
    return run


def _evaluate(context: _Context, scorer: Scorer) -> list[Row]:
    config = context.loaded.config
    return evaluate(context.records[VAL], scorer, config.policy.params(), config.guard_set)


def _elapsed_ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


def _project_run(
    context: _Context, model: TrainedModel, measured: Probe | None, started: float
) -> TrainOutcome:
    identity = context.identity
    rows = _evaluate(context, model.scorer(name=identity.name, version=identity.version))
    artifacts: dict[str, object] = {"training": _training_block(context, model)}
    if measured is not None:
        artifacts["probe"] = measured.describe()
    run = record_run(
        _new_run(
            context,
            rows=rows,
            duration_ms=_elapsed_ms(started),
            artifacts=artifacts,
            behaviour=_recipe(context),
        )
    )
    return TrainOutcome(run, probe=measured, export=write_export(run, repo_root=context.repo_root))


def _manifest(context: _Context, model: TrainedModel, checks: Mapping[str, object]) -> bytes:
    config = context.loaded.config
    files = context.data.files
    return bundles.manifest_bytes(
        bundles.Manifest(
            family=model.family,
            base_model=model.base_model,
            config={
                "trainer": "manage.py train",
                "config_path": context.loaded.path,
                "config_sha256": context.loaded.sha256,
                "commit": context.git.commit,
                "dirty": context.git.dirty,
                "dataset": config.dataset.name,
                "dataset_version": files.version,
                "content_sha256": files.content_sha256,
                "split": "train",
                "items": len(context.examples.train),
                "left_out": len(context.examples.left_out),
                "training": config.train.model_dump(mode="json"),
                "packages": context.trainer.environment().get("packages", {}),
                "checks": dict(checks),
            },
        )
    )


def _registered(
    context: _Context,
    model: TrainedModel,
    measured: Probe | None,
    started: float,
) -> TrainOutcome:
    folder = artifacts_folder(context.repo_root)
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".train-", dir=folder) as work:
        workdir = Path(work)
        exported = model.export(workdir, context.examples, context.loaded.config.policy.params())
        members = {bundles.MANIFEST: _manifest(context, model, exported.checks)}
        members.update(exported.members)
        path = workdir / registry.BUNDLE_FILE
        with path.open("xb") as handle:
            bundles.write_bundle(members, handle)
        with bundles.open_regular(path) as handle:
            bundle = check_bundle(handle)  # every rule registration applies
        rows = _evaluate(context, _bundle_scorer(context, model.family, workdir, bundle.sha256))
        kept = _keep(path, bundle.sha256, folder)
    artifacts: dict[str, object] = {
        "bundle_sha256": bundle.sha256,
        "bundle_size": bundle.size,
        "bundle_file": kept.relative_to(context.repo_root).as_posix(),
        "training": _training_block(context, model),
        "checks": dict(exported.checks),
    }
    if measured is not None:
        artifacts["probe"] = measured.describe()
    # The candidate first, then the run that names it (`registered_model`, so the model's
    # runs list the run that trained it), in one transaction: the candidate's metrics name
    # the run's id, chosen here, and its headline figures, computed from the same rows.
    run_id = uuid.uuid7()
    seed = context.loaded.config.seed
    with transaction.atomic():
        candidate = _register(
            context, run_id=run_id, rows=rows, seed=seed, bundle=kept, sha256=bundle.sha256
        )
        run = record_run(
            _new_run(
                context,
                rows=rows,
                duration_ms=_elapsed_ms(started),
                artifacts=artifacts,
                behaviour=registry.bundle_behaviour(model.family, bundle.sha256),
                registered=candidate,
                run_id=run_id,
            ),
            owner=context.owner,
        )
    export = write_export(run, repo_root=context.repo_root) if context.owner is None else None
    return TrainOutcome(
        run, probe=measured, model=candidate, bundle=kept, export=export, checks=exported.checks
    )


def _bundle_scorer(context: _Context, family: str, folder: Path, sha256: str) -> Scorer:
    """The scorer the worker builds from the bundle's bytes: its checksum verified on
    the file it parses, its members checked, its runtimes loaded."""
    identity = context.identity
    ref = registry.ScorerRef(
        name=identity.name, version=identity.version, family=family, bundle=folder, sha256=sha256
    )
    return registry.get_scorer(ref)


def _keep(path: Path, sha256: str, folder: Path) -> Path:
    """A copy of the bundle in `var/artifacts/<sha256>.zip`, kept when it is there
    already with these bytes, otherwise written beside it and moved into place."""
    target = folder / f"{sha256}.zip"
    try:
        with bundles.open_regular(target) as handle:
            if bundles.digest(handle)[0] == sha256:
                return target
    except bundles.BundleError:
        pass
    partial = folder / f".{uuid.uuid4().hex}.part"
    try:
        shutil.copyfile(path, partial)
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
    return target


def _register(
    context: _Context,
    *,
    run_id: uuid.UUID,
    rows: list[Row],
    seed: int,
    bundle: Path,
    sha256: str,
) -> ModelVersion:
    """The candidate: the project's as the system, or the organization's as the system
    actor `train`, with the headline figures of the val run about to be recorded."""
    model = context.loaded.config.model
    version = context.data.used.version
    metrics = {
        "run_id": str(run_id),
        "dataset": version.dataset_name,
        "dataset_version": str(version.version),
        "split": VAL,
        **headline_metrics(benchmark_metrics(rows, seed=seed)),
    }
    if context.owner is None:
        return register_project_candidate(
            bundle_path=bundle,
            name=model.name,
            version=model.version,
            label=model.label,
            description=model.description,
            metrics=metrics,
            measured_sha256=sha256,
        )
    actor = SystemActor(
        org=context.owner, name=ACTOR, permissions=frozenset({Permission.RESEARCH_MANAGE})
    )
    return register_candidate(
        actor=actor,
        bundle_path=bundle,
        name=model.name,
        version=model.version,
        label=model.label,
        description=model.description,
        metrics=metrics,
        measured_sha256=sha256,
    )


__all__ = [
    "MIN_FREE_BYTES",
    "TrainOutcome",
    "TrainRefusedError",
    "TrainingError",
    "artifacts_folder",
    "check_disk",
    "train_config",
]

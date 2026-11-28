"""Running a `calibrate` config (ADR-0031), the other half of `manage.py run_experiment`.

A calibrate entry fits one calibration for one model version and prompt style, on data
the model did not train on and that is never test, by a run of the model's owner:

- a built-in (the baseline, the zero-shot model) never saw any dataset, so it fits on
  the train split, and the run is the project's, as is the calibration, which every
  organization's worker uses; such a run never takes `--allow-dirty`;
- a trained model (the project's, or an organization's with `--org`) was trained on a
  train split, so it fits on val, and the run and the calibration are its owner's.
  An organization's run never calibrates a built-in or a project model.

Entries name their model as `eval` entries do (`entry_models`: a built-in by its name, a
trained model by its name and `version`). Before anything is scored, every entry is
checked: its model, that the run's owner is the model's and the split the one it fits
on (`modelregistry.services.check_fit`, the rule an import meets too), and that the
version has no calibration for the style yet (one per version and style, never
replaced). Then each entry scores its split through the worker's pipeline
(`scoring.benchmark.evaluate`; the reader refuses the test split to a selection run),
fits (`scoring.calibration_fit`, its "after" figures out of fold), and records, in one
transaction, a `calibrate` run whose metrics carry the calibration block and the
calibration row itself. A project run's export is written beside the config, and
`import_runs` gives the calibration back with the run. A model that fails, and a split
too small for its folds, fail the entry: nothing is recorded for it.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from django.db import transaction

from intentguard.core.errors import InvalidInputError
from intentguard.domain.research import RunKind, RunPurpose
from intentguard.experiments.configs import CalibrationSettings, LoadedConfig, RunSpec
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.provenance import GitState, environment
from intentguard.experiments.services.entry_models import (
    EntryModel,
    entry_model,
    verified_scorer,
)
from intentguard.experiments.services.execute import (
    NOT_CACHED,
    DirtyTreeError,
    Outcome,
    ReadData,
    checked_tree,
    resolve_data,
)
from intentguard.experiments.services.runs import NewRun, record_run
from intentguard.experiments.services.transfer import fit_record, write_export
from intentguard.modelregistry import services as model_services
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs.models import Organization
from intentguard.scoring import registry
from intentguard.scoring.benchmark import Row, evaluate
from intentguard.scoring.bundles import BundleError
from intentguard.scoring.calibration_fit import CalibrationFitError, Settings, calibration_block
from intentguard.scoring.protocol import ScorerError


def _quiet(_: str) -> None:
    return None


@dataclass(frozen=True, slots=True)
class _Target:
    spec: RunSpec
    entry: EntryModel
    model: ModelVersion
    skip: str = ""

    @property
    def tag(self) -> str:
        identity = self.entry.identity
        style = f"/{identity.prompt_style}" if identity.prompt_style else ""
        return f"{identity.name}{style} {self.spec.method} on {self.spec.split}"


def run_calibration(
    loaded: LoadedConfig,
    *,
    repo_root: Path,
    owner: Organization | None = None,
    allow_dirty: bool = False,
    say: Callable[[str], None] = _quiet,
) -> list[Outcome]:
    """Run every entry of a loaded `calibrate` config for `owner` (None: the project)."""
    config = loaded.config
    if config.kind != "calibrate":
        msg = f"{loaded.path} is an {config.kind} config, not a calibrate config"
        raise InvalidInputError(msg)
    if allow_dirty and owner is None:
        msg = (
            "A project calibration is permanent and every organization's worker uses it: "
            "it never takes --allow-dirty"
        )
        raise DirtyTreeError(msg)
    git = checked_tree(loaded, repo_root=repo_root, allow_dirty=allow_dirty)
    data = resolve_data(config.dataset, repo_root=repo_root)
    targets = [_target(spec, loaded, data, owner) for spec in config.runs]
    who = "the project" if owner is None else owner.slug
    say(f"{config.name}: {data.used.version}, commit {git.commit}, for {who}")
    settings = config.calibration or CalibrationSettings()
    context = _Context(loaded, repo_root, data, git, environment(repo_root), settings, owner, say)
    return [_calibrate(target, context) for target in targets]


def _target(
    spec: RunSpec, loaded: LoadedConfig, data: ReadData, owner: Organization | None
) -> _Target:
    """An entry checked before anything is scored: its model, its owner and split, and
    that the version has no calibration for the style yet."""
    if not data.files.split_size(spec.split):
        msg = f"{loaded.path}: {data.used.version} holds no item in its {spec.split} split"
        raise InvalidInputError(msg)
    entry = entry_model(spec, owner, source=loaded.path)
    if entry.model is None:  # registered_version syncs every built-in
        msg = f"{loaded.path}: {spec.model} is not in the model registry"
        raise InvalidInputError(msg)
    try:
        model_services.check_fit(
            entry.model, run_owner_id=None if owner is None else owner.pk, split=spec.split
        )
    except model_services.CalibrationRefusedError as exc:
        raise InvalidInputError(f"{loaded.path}: {exc}") from None
    model_services.check_not_calibrated(entry.model, entry.identity.prompt_style)
    skip = "" if entry.trained or registry.cached(spec.model) else NOT_CACHED
    return _Target(spec=spec, entry=entry, model=entry.model, skip=skip)


def _behaviour(target: _Target) -> dict[str, object]:
    """What defines the run's output: the model's behaviour and the method fitted."""
    identity = target.entry.identity
    scores = target.entry.behaviour or registry.behaviour(identity.name, identity.prompt_style)
    return {**scores, "calibration": target.spec.method}


@dataclass(frozen=True, slots=True)
class _Context:
    loaded: LoadedConfig
    repo_root: Path
    data: ReadData
    git: GitState
    environment: Mapping[str, object]
    settings: CalibrationSettings
    owner: Organization | None
    say: Callable[[str], None]


def _failed(target: _Target, context: _Context, reason: str) -> Outcome:
    context.say(f"- {target.tag}: FAILED ({reason})")
    return Outcome(target.tag, target.spec.split, failed=reason)


def _score(target: _Target, context: _Context) -> tuple[list[Row], dict[str, object]]:
    """The split's rows, and for a trained model the checksum of the bundle it loaded."""
    records = context.data.files.records(target.spec.split, purpose=RunPurpose.SELECTION)
    params = context.loaded.config.policy.params()
    guards = context.loaded.config.guard_set
    if not target.entry.trained:
        identity = target.entry.identity
        scorer = registry.get_scorer(identity.name, identity.prompt_style)
        return evaluate(records, scorer, params, guards), {}
    scorer, sha256 = verified_scorer(target.model)
    return evaluate(records, scorer, params, guards), {"bundle_sha256": sha256}


def _calibrate(target: _Target, context: _Context) -> Outcome:
    if target.skip:
        context.say(f"- {target.tag}: SKIPPED ({target.skip})")
        return Outcome(target.tag, target.spec.split, skipped=target.skip)
    config = context.loaded.config
    params = config.policy.params()
    started = time.perf_counter()
    try:
        rows, artifacts = _score(target, context)
    except (ScorerError, BundleError, OSError, model_services.ArtifactMismatchError) as exc:
        return _failed(target, context, f"the model could not score ({type(exc).__name__})")
    method = str(target.spec.method)
    settings = Settings(method, context.settings.folds, context.settings.bins, config.seed)
    try:
        block = calibration_block(rows, settings)
    except CalibrationFitError as exc:
        return _failed(target, context, f"the split cannot be calibrated: {exc}")
    with transaction.atomic():
        run = record_run(
            NewRun(
                name=config.name,
                kind=RunKind.CALIBRATE,
                guards=config.guard_set,
                purpose=RunPurpose.SELECTION,
                split=target.spec.split,
                scorer=target.entry.identity,
                params=params,
                rows=rows,
                data=context.data.used,
                seed=config.seed,
                duration_ms=round((time.perf_counter() - started) * 1000),
                git=context.git,
                environment=context.environment,
                config=context.loaded,
                registered_model=target.model,
                artifacts=artifacts,
                behaviour=_behaviour(target),
                calibration=block,
            ),
            owner=context.owner,
        )
        calibration = model_services.record_calibration(
            model=target.model,
            prompt_style=target.entry.identity.prompt_style,
            method=method,
            params=block["params"],  # type: ignore[arg-type]  # calibration_block's shape
            fit=fit_record(run, block),
            metrics=block["metrics"],  # type: ignore[arg-type]
            run_id=run.pk,
            run_owner_id=run.org_id,
        )
    export = None
    if context.owner is None:
        export = write_export(run, repo_root=context.repo_root)
    context.say(_summary(target, run, block, calibration.pk))
    return Outcome(target.tag, target.spec.split, run=run, export=export)


def _summary(target: _Target, run: ExperimentRun, block: Mapping[str, object], cid: object) -> str:
    figures = block["metrics"]
    assert isinstance(figures, dict)  # noqa: S101 - calibration_block's shape
    brier, ece = figures["brier"], figures["ece"]
    return (
        f"- {target.tag}: calibrate run {run.pk}, calibration {cid}, n={block['n']}: "
        f"Brier {brier['before']['estimate']} -> {brier['after']['estimate']}, "
        f"ECE {ece['before']['estimate']} -> {ece['after']['estimate']} (out of fold)"
    )

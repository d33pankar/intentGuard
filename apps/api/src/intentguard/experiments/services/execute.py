"""Running a config (ADR-0028), the work behind `manage.py run_experiment`:

1. read the config and the commit, and refuse a tree with changes, unless a
   selection run is allowed to go on with `allow_dirty` (and records `dirty`). The
   config and the dataset's files must also be tracked and equal to HEAD, since a
   clean status says nothing of ignored files; with `allow_dirty` the config may
   differ, the data never;
2. register the config's dataset on demand and verify its checksum;
3. read each split through the reader that hands the test split only to a final
   run or a reproduction; train and val entries run before test entries, so a
   final run can follow the val run recorded a moment before;
4. score through `scoring.benchmark.evaluate`, the worker's pipeline;
5. record each run and write its export beside the config.

An entry names a built-in by its name, or a registered trained model by its name and
`version` (ADR-0031, `entry_models`): the project's, or with `owner` (`run_experiment
--org`) the organization's. An organization's runs are its own: their final runs and
reproductions are counted per owner, they are promotion evidence (ADR-0030), and they
stay in its database (no export).

A `threshold` config (ADR-0033, `thresholds`) runs here too: its val entries read the
rows of a recorded val run instead of scoring, and its test entries score test and apply
the values their selection run froze. So does a `fusion` config (slice 4.9, `fusion`):
its val entry scores train and val and chooses how a case's channels fuse, its test
entry scores test and applies those choices.

A test entry is the configuration's final run the first time its owner reads those
test items with it, and a reproduction after that. Each test entry first claims its
slot with an advisory lock, so a second process reading the same test items for the
same method is refused before it scores anything. Figures the config expects, and a
reproduction that differs from its final run, are reported as mismatches: the run
is recorded all the same, because every look at the test split is a fact.
"""

from __future__ import annotations

import math
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from intentguard.core.db import advisory_lock
from intentguard.core.errors import ConflictError, InvalidInputError
from intentguard.datasets.models import DatasetVersion
from intentguard.datasets.services import register_files, source_path_of
from intentguard.domain.research import TEST_SPLIT, RunKind, RunPurpose
from intentguard.experiments import selectors
from intentguard.experiments.configs import DatasetRef, Expectation, LoadedConfig, RunSpec
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.provenance import GitState, environment, git_state, uncommitted
from intentguard.experiments.services import fusion, thresholds
from intentguard.experiments.services.entry_models import (
    EntryModel,
    entry_model,
    verified_scorer,
)
from intentguard.experiments.services.rules import (
    FinalRunExistsError,
    Keys,
    ScorerIdentity,
    SelectionMissingError,
    SplitGuardError,
    fusion_settings,
    run_keys,
    same_fusion,
    same_rows,
)
from intentguard.experiments.services.runs import DataUsed, NewRun, record_run
from intentguard.experiments.services.transfer import write_export
from intentguard.modelregistry.services import ArtifactMismatchError
from intentguard.orgs.models import Organization
from intentguard.scoring import registry
from intentguard.scoring.benchmark import Row, evaluate
from intentguard.scoring.bundles import BundleError
from intentguard.scoring.dataset_files import INTENT, MULTICHANNEL, FileDataset, read_folder
from intentguard.scoring.fusion_runs import FusionRunError
from intentguard.scoring.protocol import Scorer, ScorerError
from intentguard.scoring.thresholds import ThresholdError

FLOAT_TOLERANCE = 1e-9
NOT_CACHED = "the model's files are not in the model cache; the run downloads nothing"
BUSY = "another process is reading these test items for this method; run it again later"


class DirtyTreeError(ConflictError):
    code = "dirty_tree"
    title = "The working tree has changes"


@dataclass(frozen=True, slots=True)
class ReadData:
    files: FileDataset
    used: DataUsed


@dataclass(frozen=True, slots=True)
class Outcome:
    """What became of one entry: a recorded run, a skip with its reason, or a failure."""

    tag: str
    split: str
    run: ExperimentRun | None = None
    skipped: str = ""
    failed: str = ""
    mismatches: tuple[str, ...] = ()
    export: Path | None = None

    @property
    def ok(self) -> bool:
        return not self.failed and not self.mismatches


@dataclass(frozen=True, slots=True)
class _Plan:
    spec: RunSpec
    model: EntryModel
    keys: Keys
    split_sha256: str
    skip: str  # why the entry cannot run here, or ""
    owner: Organization | None = None  # the run's: None for the project
    # What defines the scores (`NewRun.behaviour`): a trained model's bundle, or for a
    # threshold entry the model's behaviour with the settings and calibration.
    behaviour: Mapping[str, object] | None = None
    # A threshold entry's: the calibration its scores pass through (None: raw), and for
    # a val entry the recorded val run whose rows it reads.
    calibration: Mapping[str, object] | None = None
    source: ExperimentRun | None = None

    @property
    def scorer(self) -> ScorerIdentity:
        return self.model.identity

    @property
    def tag(self) -> str:
        style = f"/{self.scorer.prompt_style}" if self.scorer.prompt_style else ""
        return f"{self.scorer.name}{style} on {self.spec.split}"

    @property
    def lock_name(self) -> str:
        return final_lock_name(self.split_sha256, self.keys.method, owner=self.owner)


def final_lock_name(
    split_sha256: str, method_key: str, *, owner: Organization | None = None
) -> str:
    """The advisory lock a run holds while it reads these test items with this method:
    one first look at a time per owner (the project, or an organization)."""
    who = "project" if owner is None else str(owner.pk)
    return f"experiments.final:{who}:{split_sha256}:{method_key}"


def _quiet(_: str) -> None:
    return None


def resolve_data(ref: DatasetRef, *, repo_root: Path, task: str = INTENT) -> ReadData:
    """The config's dataset version, registered on demand from its folder, with the
    folder's bytes verified against the registered checksums. Its files must be
    tracked and equal to HEAD, and its task the config's: a `multichannel` version is
    read by a `fusion` config alone, and every other config (eval, calibrate, threshold,
    train: one text, one label) refuses it before anything is registered or scored."""
    folder = repo_root / ref.path
    source_path = source_path_of(folder, repo_root)
    files = read_folder(folder)
    if files.task != task:
        msg = (
            f"{ref.path} holds a multichannel dataset version: only a fusion config reads one"
            if files.task == MULTICHANNEL
            else f"{ref.path} holds one text, one label: a fusion config reads a multichannel "
            "dataset version"
        )
        raise InvalidInputError(msg)
    if files.version != ref.version:
        msg = f"{ref.path} holds version {files.version}; the config names {ref.version}"
        raise InvalidInputError(msg)
    if changed := uncommitted(repo_root, [f"{source_path}/{name}" for name in files.files]):
        msg = f"The dataset's files are not committed as they are: {', '.join(changed)}"
        raise DirtyTreeError(msg)
    registration = register_files(files=files, name=ref.name, source_path=source_path)
    return ReadData(files, DataUsed(registration.version, files.content_sha256))


def run_config(
    loaded: LoadedConfig,
    *,
    repo_root: Path,
    final: bool = False,
    allow_dirty: bool = False,
    owner: Organization | None = None,
    say: Callable[[str], None] = _quiet,
    export: bool = True,
) -> list[Outcome]:
    """Run every entry of a loaded config for `owner` (None: the project); see the
    module docstring for the order. A project run is exported beside its config unless
    `export` is false (its `artifacts.export` still names the file: `manage.py export_runs`
    writes it later)."""
    config = loaded.config
    _require_runnable(loaded)
    if final and allow_dirty:
        msg = "A final or a reproduction run never takes --allow-dirty"
        raise DirtyTreeError(msg)
    if any(spec.split == TEST_SPLIT for spec in config.runs) and not final:
        msg = f"{loaded.path} reads the test split: run it with --final (ADR-0028)"
        raise SplitGuardError(msg)
    git = checked_tree(loaded, repo_root=repo_root, allow_dirty=allow_dirty)
    data, plans = _plans(loaded, repo_root=repo_root, owner=owner)
    _check_selections(plans, data)
    say(f"{config.name}: {data.used.version}, content {data.used.sha256[:12]}, commit {git.commit}")
    context = _Context(loaded, repo_root, data, git, environment(repo_root), say, export)
    return [_execute(plan, context) for plan in plans]


def _require_runnable(loaded: LoadedConfig) -> None:
    if loaded.config.kind not in (RunKind.EVAL, RunKind.THRESHOLD, RunKind.FUSION):
        msg = f"{loaded.path} is a {loaded.config.kind} config: `run_calibration` runs it"
        raise InvalidInputError(msg)


def _plans(
    loaded: LoadedConfig, *, repo_root: Path, owner: Organization | None
) -> tuple[ReadData, list[_Plan]]:
    """The config's data and one plan per entry, train and val before test."""
    config = loaded.config
    _require_runnable(loaded)
    fused = config.kind == "fusion"
    data = resolve_data(config.dataset, repo_root=repo_root, task=MULTICHANNEL if fused else INTENT)
    if fused:
        fusion.check_data(data.files, label=loaded.path)
    return data, [_plan(spec, loaded, data, owner) for spec in _ordered(config.runs)]


@dataclass(frozen=True, slots=True)
class PlannedTest:
    """What a test entry would be, found without scoring or recording anything."""

    tag: str
    keys: Keys
    skip: str  # why it cannot run here, or ""
    final_here: bool  # this database holds the final run it would repeat


def planned_tests(
    loaded: LoadedConfig, *, repo_root: Path, owner: Organization | None = None
) -> list[PlannedTest]:
    """Each test entry of a config as this build would run it: its keys (which define
    whether a run repeats a recorded final run or is a first look) and whether the final
    run is in this database. Nothing is scored and no run is recorded."""
    data, plans = _plans(loaded, repo_root=repo_root, owner=owner)
    version = data.used.version
    return [
        PlannedTest(plan.tag, plan.keys, plan.skip, _final_of(plan, version) is not None)
        for plan in plans
        if plan.spec.split == TEST_SPLIT
    ]


def checked_tree(loaded: LoadedConfig, *, repo_root: Path, allow_dirty: bool) -> GitState:
    """The commit a config's runs record, refused unless the tree and the config are
    committed as they are (a selection run may go on with `allow_dirty`)."""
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


def _ordered(specs: Sequence[RunSpec]) -> list[RunSpec]:
    """Train and val entries first, then test entries, each in the config's order."""
    return [s for s in specs if s.split != TEST_SPLIT] + [s for s in specs if s.split == TEST_SPLIT]


def _plan(spec: RunSpec, loaded: LoadedConfig, data: ReadData, owner: Organization | None) -> _Plan:
    model = entry_model(spec, owner, source=loaded.path)
    if not data.files.split_size(spec.split):
        msg = f"{loaded.path}: {data.used.version} holds no item in its {spec.split} split"
        raise InvalidInputError(msg)
    params = loaded.config.policy.params()
    behaviour, calibration, source = model.behaviour, None, None
    if loaded.config.kind == "fusion":
        label = f"{loaded.path}: {model.identity.name} on {spec.split}"
        fusion.check_judged(data.files, spec.split, label=label)
        calibration = fusion.calibration_for(model, spec, label=label)
        chosen = fusion_settings(loaded.parsed, params)
        behaviour = fusion.behaviour_of(model, chosen, calibration)
    if loaded.config.kind == "threshold":
        thresholds.check_judged(data.used.version, spec.split, label=loaded.path)
        calibration = thresholds.calibration_of(model.model, model.identity.prompt_style)
        settings = thresholds.settings_from(loaded.config.threshold_settings)
        behaviour = thresholds.behaviour_of(model, settings, calibration)
        if spec.source_run is not None:
            source = thresholds.source_of(
                spec.source_run,
                label=f"{loaded.path}: {model.identity.name} on {spec.split}",
                owner=owner,
                version=data.used.version,
                entry=model,
                params=params,
                guards=loaded.config.guard_set,
            )
    keys = run_keys(
        kind=loaded.config.kind,
        scorer=model.identity,
        params=params,
        version=data.used.version,
        behaviour=behaviour,
        guards=loaded.config.guard_set,
    )
    # A threshold val entry reads its source's rows: it needs no model files.
    scores = source is None and not model.trained
    skip = NOT_CACHED if scores and not registry.cached(spec.model) else ""
    return _Plan(
        spec,
        model,
        keys,
        data.files.split_sha256(spec.split),
        skip,
        owner,
        behaviour=behaviour,
        calibration=calibration,
        source=source,
    )


def _check_selections(plans: Sequence[_Plan], data: ReadData) -> None:
    """Before anything is scored: each test entry is a reproduction of its final run,
    or a final run with its clean val run recorded before or about to be recorded by
    this config; never a second first look at the same test items."""
    version = data.used.version
    coming = {plan.keys.config for plan in plans if plan.spec.split == "val" and not plan.skip}
    for plan in plans:
        if plan.spec.split != TEST_SPLIT or plan.skip:
            continue
        if _final_of(plan, version) is not None or plan.keys.config in coming:
            continue
        selection = selectors.selection_run(
            plan.owner, data_version=version, config_key=plan.keys.config
        )
        if selection is None:
            msg = (
                f"{plan.tag}: a final run follows a clean val run of its configuration; add "
                "the val entry to the config, or run it first"
            )
            raise SelectionMissingError(msg)


def _final_of(plan: _Plan, version: DatasetVersion) -> ExperimentRun | None:
    """The final run this entry repeats; refused when the same test items had theirs
    for this method under another dataset or version."""
    final = selectors.final_run(plan.owner, data_version=version, config_key=plan.keys.config)
    if final is not None:
        return final
    twin = selectors.final_for_items(
        plan.owner, split_sha256=plan.split_sha256, method_key=plan.keys.method
    )
    if twin is not None:
        msg = (
            f"{plan.tag}: these test items had their final run for this method under "
            f"{twin.dataset} v{twin.dataset_version} (run {twin.pk})"
        )
        raise FinalRunExistsError(msg)
    return None


@dataclass(frozen=True, slots=True)
class _Context:
    loaded: LoadedConfig
    repo_root: Path
    data: ReadData
    git: GitState
    environment: Mapping[str, object]
    say: Callable[[str], None]
    export: bool = True


def _purpose(
    plan: _Plan, version: DatasetVersion
) -> tuple[str, ExperimentRun | None, ExperimentRun | None]:
    """The run's purpose, the selection run it follows, and the final run it repeats."""
    if plan.spec.split != TEST_SPLIT:
        return RunPurpose.SELECTION, None, None
    final = _final_of(plan, version)
    if final is not None:
        return RunPurpose.REPRODUCTION, final.selected_by, final
    selection = selectors.selection_run(
        plan.owner, data_version=version, config_key=plan.keys.config
    )
    if selection is None:
        raise SelectionMissingError(f"{plan.tag}: its clean val run was not recorded")
    return RunPurpose.FINAL, selection, None


def _execute(plan: _Plan, context: _Context) -> Outcome:
    if plan.skip:
        context.say(f"- {plan.tag}: SKIPPED ({plan.skip})")
        return Outcome(plan.tag, plan.spec.split, skipped=plan.skip)
    if plan.spec.split != TEST_SPLIT:
        return _score(plan, context)
    # The test split's slot is claimed before scoring, so a run that would lose a race
    # for the first look is refused before it reads the test items.
    with advisory_lock(plan.lock_name) as held:
        if not held:
            return _failed(plan, context, BUSY)
        return _score(plan, context)


def _exported(run: ExperimentRun, plan: _Plan, context: _Context) -> Path | None:
    """The run's export, written beside its config: only the project's runs are exported
    (an organization's stays in its database), and only when the caller wants the file."""
    if plan.owner is not None or not context.export:
        return None
    return write_export(run, repo_root=context.repo_root)


def _failed(plan: _Plan, context: _Context, reason: str) -> Outcome:
    context.say(f"- {plan.tag}: FAILED ({reason})")
    return Outcome(plan.tag, plan.spec.split, failed=reason)


def _score(plan: _Plan, context: _Context) -> Outcome:
    try:
        purpose, selected_by, repeated = _purpose(plan, context.data.used.version)
    except (SelectionMissingError, FinalRunExistsError) as exc:
        return _failed(plan, context, str(exc))
    if context.loaded.config.kind == "fusion":
        return _score_fusion(plan, context, purpose, selected_by, repeated)
    params = context.loaded.config.policy.params()
    started = time.perf_counter()
    try:
        rows, artifacts = _rows(plan, context, purpose)
    except (ScorerError, OSError, BundleError, ArtifactMismatchError) as exc:
        return _failed(plan, context, f"the model could not score ({type(exc).__name__})")
    try:
        block = _block(plan, context, rows, selected_by)
    except ThresholdError as exc:
        return _failed(plan, context, f"no threshold can be chosen ({exc})")
    run = record_run(
        NewRun(
            name=context.loaded.config.name,
            kind=context.loaded.config.kind,
            guards=context.loaded.config.guard_set,
            purpose=purpose,
            split=plan.spec.split,
            scorer=plan.scorer,
            params=params,
            rows=rows,
            data=context.data.used,
            seed=context.loaded.config.seed,
            duration_ms=round((time.perf_counter() - started) * 1000),
            git=context.git,
            environment=context.environment,
            config=context.loaded,
            registered_model=plan.model.model,
            selected_by=selected_by,
            reproduced=None if repeated is None else same_rows(rows, repeated),
            artifacts=artifacts,
            behaviour=plan.behaviour,
            threshold=block,
            source_run=plan.source,
        ),
        owner=plan.owner,
    )
    mismatches = _mismatches(plan.spec.expect, run, repeated)
    # An organization's run stays in its database: only the project's are exported.
    export = _exported(run, plan, context)
    context.say(_summary(plan, run, mismatches))
    return Outcome(plan.tag, plan.spec.split, run=run, mismatches=mismatches, export=export)


def _score_fusion(
    plan: _Plan,
    context: _Context,
    purpose: str,
    selected_by: ExperimentRun | None,
    repeated: ExperimentRun | None,
) -> Outcome:
    """A fusion entry: its texts scored once, its block computed, the run recorded with
    the block and no item rows (`fusion`)."""
    config = context.loaded.config
    params = config.policy.params()
    started = time.perf_counter()
    try:
        scorer, artifacts = _scorer(plan)
        texts = fusion.score_texts(context.data.files, purpose, scorer, params, config.guard_set)
    except (ScorerError, OSError, BundleError, ArtifactMismatchError) as exc:
        return _failed(plan, context, f"the model could not score ({type(exc).__name__})")
    run_id = uuid.uuid7()
    try:
        block = fusion.block_of(
            purpose,
            texts,
            fusion_settings(context.loaded.parsed, params),
            plan.calibration,
            seed=config.seed,
            run_id=run_id,
            selected_by=selected_by,
        )
    except (FusionRunError, InvalidInputError) as exc:
        return _failed(plan, context, f"no fusion can be chosen ({exc})")
    run = record_run(
        NewRun(
            name=config.name,
            kind=config.kind,
            guards=config.guard_set,
            purpose=purpose,
            split=plan.spec.split,
            scorer=plan.scorer,
            params=params,
            rows=[],
            data=context.data.used,
            seed=config.seed,
            duration_ms=round((time.perf_counter() - started) * 1000),
            git=context.git,
            environment=context.environment,
            config=context.loaded,
            registered_model=plan.model.model,
            selected_by=selected_by,
            reproduced=None if repeated is None else same_fusion(block, repeated),
            artifacts=artifacts,
            behaviour=plan.behaviour,
            run_id=run_id,
            fusion=block,
        ),
        owner=plan.owner,
    )
    mismatches = (
        (f"its texts or rows differ from final run {repeated.pk}",)
        if repeated is not None and run.reproduced is False
        else ()
    )
    export = _exported(run, plan, context)
    line = f"- {plan.tag}: {run.purpose} fusion run {run.pk}"
    if run.reproduced is not None:
        line += " reproduced" if run.reproduced else " NOT REPRODUCED"
    context.say("\n".join([line, *fusion.summary_lines(block)]))
    return Outcome(plan.tag, plan.spec.split, run=run, mismatches=mismatches, export=export)


def _rows(plan: _Plan, context: _Context, purpose: str) -> tuple[list[Row], dict[str, object]]:
    """The entry's rows: a threshold val entry's are its source's, as recorded; every
    other entry scores its split through the worker's pipeline."""
    if plan.source is not None:
        return thresholds.rows_of(plan.source), thresholds.source_artifacts(plan.source)
    scorer, artifacts = _scorer(plan)
    records = context.data.files.records(plan.spec.split, purpose=purpose)
    config = context.loaded.config
    return evaluate(records, scorer, config.policy.params(), config.guard_set), artifacts


def _block(
    plan: _Plan, context: _Context, rows: list[Row], selected_by: ExperimentRun | None
) -> dict[str, object] | None:
    """A threshold run's block: on val the choices, on test what its selection froze."""
    config = context.loaded.config
    if config.kind != "threshold":
        return None
    if plan.source is not None:
        return thresholds.selection(
            rows,
            thresholds.settings_from(config.threshold_settings),
            plan.calibration,
            seed=config.seed,
            source_id=plan.source.pk,
            source_config_key=plan.source.config_key,
        )
    if selected_by is None:
        raise ThresholdError("a test threshold run follows its selection run")
    return thresholds.frozen(rows, selected_by, seed=config.seed)


def _scorer(plan: _Plan) -> tuple[Scorer, dict[str, object]]:
    """The entry's scorer, and what the run records of the bytes it scored: a trained
    model's verified bundle checksum (ADR-0031); nothing for a built-in."""
    model = plan.model.model
    if plan.model.trained and model is not None:
        scorer, sha256 = verified_scorer(model)
        return scorer, {"bundle_sha256": sha256}
    return registry.get_scorer(plan.scorer.name, plan.scorer.prompt_style), {}


def _mismatches(
    expect: Expectation | None, run: ExperimentRun, repeated: ExperimentRun | None
) -> tuple[str, ...]:
    found = expectation_mismatches(expect, run.metrics)
    if repeated is not None and run.reproduced is False:
        found.append(f"its rows differ from final run {repeated.pk}")
    return tuple(found)


def expectation_mismatches(expect: Expectation | None, figures: Mapping[str, object]) -> list[str]:
    """Each figure the config expects that the run did not reproduce exactly."""
    if expect is None:
        return []
    return [
        f"{name} {figures.get(name)} (expected {wanted})"
        for name, wanted in expect.model_dump(exclude_none=True).items()
        if not _equal(figures.get(name), wanted)
    ]


def _equal(got: object, wanted: object) -> bool:
    if isinstance(got, bool) or isinstance(wanted, bool):
        return got is wanted
    if isinstance(got, int) and isinstance(wanted, int):
        return got == wanted
    if isinstance(got, (int, float)) and isinstance(wanted, (int, float)):
        return math.isclose(got, wanted, rel_tol=0.0, abs_tol=FLOAT_TOLERANCE)
    return False


def _summary(plan: _Plan, run: ExperimentRun, mismatches: Sequence[str]) -> str:
    figures = run.metrics
    line = (
        f"- {plan.tag}: {run.purpose} run {run.pk} acc={figures.get('accuracy')} "
        f"macroF1={figures.get('macro_f1')} false_stop={figures.get('false_stop')} "
        f"false_continue={figures.get('false_continue')} review={figures.get('review_rate')}"
    )
    if run.reproduced is not None:
        line += " reproduced" if run.reproduced else " NOT REPRODUCED"
    if mismatches:
        line += " MISMATCH: " + "; ".join(mismatches)
    block = run.threshold
    if block is not None:
        line += "\n" + "\n".join(_threshold_lines(block))
    return line


def _threshold_lines(block: Mapping[str, object]) -> list[str]:
    """A threshold run's choices, one per line, and on test the comparisons' verdicts."""
    lines = [f"  scores: {block.get('score_kind')}"]
    choices = block.get("choices")
    for choice in choices if isinstance(choices, list) else []:
        figures = choice["figures"]
        band = (
            f"t={choice['threshold']:.4g}"
            if choice["policy"] != "three_way"
            else f"band=[{choice['review_low']:.4g}, {choice['review_high']:.4g})"
        )
        lines.append(
            f"  {choice['policy']} {choice['cost_ratio']:g}:1 review={choice['costs']['review']:g} "
            f"{choice['objective'] or 'analytic'}: {band} loss={figures['loss']['estimate']} "
            f"fs={figures['false_stop']} fc={figures['false_continue']} "
            f"review={figures['review']}"
        )
    comparisons = block.get("comparisons")
    for compared in comparisons if isinstance(comparisons, list) else []:
        difference = compared["difference"]
        lines.append(
            f"  {compared['policy']} {compared['cost_ratio']:g}:1 "
            f"review={compared['review_cost']:g} {compared['chosen_by']} - accuracy: "
            f"{difference['estimate']} [{difference['low']}, {difference['high']}] "
            f"{compared['verdict']}"
        )
    return lines

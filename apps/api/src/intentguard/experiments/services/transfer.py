"""Exports and imports of runs (ADR-0028). An export is the durable record of a project
run, written beside its config; an import gives a database the run back with its id,
its timestamps and its dataset version, so the numbers survive `just reset`.

An import meets the same rules as a run recorded now (`rules.check_rules`). Its
figures must follow from its rows, its rows must be the items of its split, and its
config path must lie inside `experiments/`. A file that passes is still only as
trustworthy as its review in git: predictions cannot be checked without scoring
again, which `run_experiment` does. A `calibrate` run's calibration block is computed
again from its rows and settings, and the calibration it fitted is given back to its
model version when that version has none for the style (ADR-0031). A `threshold`
run's block is computed again from its rows: a selection's from its settings and the
calibration it read, a test run's from what its selection froze; a selection's source
run must be here first (ADR-0033). A `fusion` run's block is computed again from its
texts by the rules a recorded run meets (`rules.fusion_block_again`): a selection's with
its learned numbers refitted, a test run's from what its selection froze. Only the
project's runs are exported; a tenant's run, and the data behind it, stay in the
tenant's database. An organization imports
a run of its own only from a file the package ships (the demo candidate's val run,
ADR-0030). Importing is idempotent: a run already here is checked against its export
and left alone.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from django.db import transaction

from intentguard.datasets import selectors as dataset_selectors
from intentguard.datasets.models import DatasetVersion
from intentguard.datasets.services import restore_version
from intentguard.domain.research import RunKind
from intentguard.experiments import selectors
from intentguard.experiments.configs import ConfigError, check_config_path
from intentguard.experiments.export_format import (
    EXPORT_FORMAT,
    ModelRecord,
    RowRecord,
    RunExport,
    RunRecord,
    dump,
)
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.services import thresholds
from intentguard.experiments.services.rules import (
    Keys,
    RunFacts,
    RunRefusedError,
    ScorerIdentity,
    check_rules,
    is_not_run,
)
from intentguard.experiments.services.runs import export_path, insert_run
from intentguard.modelregistry import selectors as model_selectors
from intentguard.modelregistry.models import ModelVersion
from intentguard.modelregistry.services import (
    CalibrationRefusedError,
    check_fit,
    record_calibration,
    registered_version,
)
from intentguard.orgs.models import Organization
from intentguard.scoring.benchmark import BOOTSTRAP_SEED, Row, metrics
from intentguard.scoring.calibration_fit import (
    CalibrationFitError,
    calibration_block,
    settings_of,
)


@dataclass(frozen=True, slots=True)
class Imported:
    run: ExperimentRun
    created: bool


def _named_model(run: ExperimentRun) -> ModelRecord | None:
    """The model an export names: the linked version, or for a run that scored a trained
    model's bundle (`artifacts.bundle_sha256`) its recorded name and version, linked or
    not (ADR-0031), so a run imported where its model is missing exports the same bytes
    again."""
    model = run.registered_model
    if model is not None:
        return ModelRecord(name=model.name, version=model.version)
    artifacts = run.artifacts if isinstance(run.artifacts, dict) else {}
    if artifacts.get("bundle_sha256"):
        return ModelRecord(name=run.model_name, version=run.model_version)
    return None


def run_record(run: ExperimentRun) -> RunRecord:
    return RunRecord(
        id=run.pk,
        created_at=run.created_at,
        name=run.name,
        kind=run.kind,  # type: ignore[arg-type]  # the CHECKs hold these to the literals
        purpose=run.purpose,  # type: ignore[arg-type]
        split=run.split,  # type: ignore[arg-type]
        model_name=run.model_name,
        model_version=run.model_version,
        prompt_style=run.prompt_style,
        registered_model=_named_model(run),
        dataset=run.dataset,
        dataset_version=run.dataset_version,
        data_sha256=run.data_sha256,
        params=run.params,
        metrics=run.metrics,
        rows=[RowRecord.model_validate(row) for row in run.rows],
        config_path=run.config_path,
        config_sha256=run.config_sha256,
        config=run.config,
        config_key=run.config_key,
        method_key=run.method_key,
        split_sha256=run.split_sha256,
        commit=run.commit,
        dirty=run.dirty,
        selected_by_id=run.selected_by_id,
        seed=run.seed,
        environment=run.environment,
        duration_ms=run.duration_ms,
        artifacts=run.artifacts,
        reproduced=run.reproduced,
    )


def export_of(run: ExperimentRun) -> RunExport:
    if run.org_id is not None:
        msg = "Only the project's runs are exported: a tenant's run stays in its database"
        raise RunRefusedError(msg)
    version = run.data_version
    return RunExport(
        format=EXPORT_FORMAT,
        run=run_record(run),
        data_version=None if version is None else dataset_selectors.version_record(version),
    )


def write_export(run: ExperimentRun, *, repo_root: Path, out_dir: Path | None = None) -> Path:
    """Write the run's export: to `out_dir`, or to `results/` beside its config. Either
    way the file lands inside the repository."""
    if out_dir is not None:
        target = out_dir / f"{run.pk}.json"
    elif run.config_path:
        target = repo_root / export_path(run.config_path, run.pk)
    else:
        msg = f"Run {run.pk} has no config file: name a folder to export it to"
        raise RunRefusedError(msg)
    if not target.resolve().is_relative_to(repo_root.resolve()):
        msg = f"Run {run.pk}: an export is written inside the repository, not to {target}"
        raise RunRefusedError(msg)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(dump(export_of(run)))
    return target


def import_run(export: RunExport, *, owner: Organization | None = None) -> Imported:
    """The export's run in this database, written with its id when it is not here yet,
    after the checks the module docstring lists.

    `owner` None imports a project run, as `import_runs` does from the committed
    exports. An organization imports a run of its own that a file outside the
    repository carries (the demo candidate's val run, `seed_demo --candidate`): its
    dataset version is still the project's, and the model it names is the
    organization's version of that name and version, which must be registered first."""
    record = export.run
    rows = [row.as_row() for row in record.rows]
    _check_record(record, rows)
    if export.data_version is None:
        msg = f"Run {record.id} names no dataset version: there is nothing to check it against"
        raise RunRefusedError(msg)
    owner_id = None if owner is None else owner.pk
    with transaction.atomic():
        version = restore_version(export.data_version)
        existing = selectors.run_by_id(record.id)
        if existing is not None:
            if existing.org_id != owner_id or run_record(existing) != record:
                msg = f"Run {existing.pk} is here and differs from its export"
                raise RunRefusedError(msg)
            return Imported(existing, created=False)
        model = _model_of(record, owner)
        selected_by = _selection_of(record)
        source = _source_of(record)
        if record.kind == "threshold":
            _check_thresholds(record, rows, selected_by)
        facts = _facts(record, rows, version, selected_by, model, source=source)
        check_rules(facts, owner)
        run = insert_run(_restored(record, version, selected_by, owner, model), raw=True)
        if run.kind == RunKind.CALIBRATE and model is not None:
            _restore_calibration(run, model)
    return Imported(run, created=True)


def fit_record(run: ExperimentRun, block: Mapping[str, object]) -> dict[str, object]:
    """A calibration's `fit`, from its run: the data as plain values, the items fitted
    on and what was left out, and the folds and seed of its figures."""
    settings = block["settings"]
    assert isinstance(settings, dict)  # noqa: S101 - calibration_block's shape
    return {
        "dataset": run.dataset,
        "version": int(run.dataset_version),
        "content_sha256": run.data_sha256,
        "split": run.split,
        "n": block["n"],
        "folds": settings["folds"],
        "seed": settings["seed"],
        "left_out": block["left_out"],
        "targets": block["targets"],
    }


def _restore_calibration(run: ExperimentRun, model: ModelVersion) -> None:
    """The calibration an imported `calibrate` run fitted, given back to its version
    when the version has none for the style: one calibration, never replaced. It meets
    the rules of the run path (`check_fit`): the run is its model's owner's, so an
    organization's import never writes a built-in's (the project's) calibration, and it
    fitted on the split its model fits on. A run that breaks them is refused whole."""
    try:
        check_fit(model, run_owner_id=run.org_id, split=run.split)
    except CalibrationRefusedError as exc:
        raise RunRefusedError(f"Run {run.pk}: {exc}") from None
    if model_selectors.calibration_for(model, run.prompt_style) is not None:
        return
    block = run.metrics["calibration"]
    record_calibration(
        model=model,
        prompt_style=run.prompt_style,
        method=block["method"],
        params=block["params"],
        fit=fit_record(run, block),
        metrics=block["metrics"],
        run_id=run.pk,
        run_owner_id=run.org_id,
    )


def _model_of(record: RunRecord, owner: Organization | None) -> ModelVersion | None:
    """The registered version the run names, linked only when it is the bytes the run
    scored: a trained model's checksum is the run's `artifacts.bundle_sha256`. A project
    run whose model is not here (a project candidate not restored yet) links none."""
    named = record.registered_model
    if named is None:
        return None
    model = registered_version(owner, named.name, named.version)
    if model is not None and model.artifact_sha256:
        scored = record.artifacts.get("bundle_sha256")
        if scored != model.artifact_sha256:
            model = None  # another bundle under that name: not what the run scored
    if model is None and owner is not None:
        msg = f"Run {record.id} names {named.name} {named.version}, which is not registered here"
        raise RunRefusedError(msg)
    return model


def _check_record(record: RunRecord, rows: Sequence[Row]) -> None:
    if record.config_path:
        try:
            check_config_path(record.config_path)
        except ConfigError as exc:
            raise RunRefusedError(f"Run {record.id}: {exc}") from None
    if not rows and is_not_run(record.kind, record.metrics):
        return  # a train run the probe refused: its figures are the probe's (ADR-0031)
    if record.kind == "fusion":
        # Its rows are in its block, which the rules compute again (`check_rules`).
        if rows or set(record.metrics) != {"fusion"}:
            msg = f"Run {record.id}: a fusion run's figures are its block, and it has no rows"
            raise RunRefusedError(msg)
        return
    if not rows:
        msg = f"Run {record.id} has no rows"
        raise RunRefusedError(msg)
    figures = metrics(rows, seed=BOOTSTRAP_SEED if record.seed is None else record.seed)
    figures.pop("rows")
    if record.kind == "calibrate":
        figures["calibration"] = _calibration_again(record, rows)
    if record.kind == "threshold":
        # Computed again once its selection is read (`_check_thresholds`).
        figures["threshold"] = record.metrics.get("threshold")
    if figures != record.metrics:
        msg = f"Run {record.id}: its figures do not follow from its rows and seed"
        raise RunRefusedError(msg)


def _calibration_again(record: RunRecord, rows: Sequence[Row]) -> Mapping[str, object]:
    """A calibrate run's block computed again from its rows and recorded settings."""
    if record.purpose != "selection":
        msg = f"Run {record.id}: a calibrate run is a selection run on train or val"
        raise RunRefusedError(msg)
    try:
        return calibration_block(rows, settings_of(record.metrics.get("calibration")))
    except CalibrationFitError as exc:
        msg = f"Run {record.id}: its calibration cannot be computed again ({exc})"
        raise RunRefusedError(msg) from None


def _threshold_block(record: RunRecord) -> dict[str, object] | None:
    block = record.metrics.get("threshold")
    return block if isinstance(block, dict) else None


def _check_thresholds(
    record: RunRecord, rows: Sequence[Row], selected_by: ExperimentRun | None
) -> None:
    """A threshold run's block follows from its rows: refused otherwise."""
    block = _threshold_block(record)
    if block is None:
        msg = f"Run {record.id}: a threshold run holds its thresholds"
        raise RunRefusedError(msg)
    try:
        again = thresholds.block_again(
            purpose=record.purpose,
            rows=rows,
            recorded=block,
            config=record.config,
            seed=record.seed,
            selected_by=selected_by,
        )
    except RunRefusedError as exc:
        raise RunRefusedError(f"Run {record.id}: {exc}") from None
    if again != block:
        msg = f"Run {record.id}: its thresholds do not follow from its rows"
        raise RunRefusedError(msg)


def _source_of(record: RunRecord) -> ExperimentRun | None:
    """The val run a threshold selection read, which must be here first."""
    if record.kind != "threshold" or record.purpose != "selection":
        return None
    try:
        source_id = thresholds.source_run_id(_threshold_block(record))
    except RunRefusedError as exc:
        raise RunRefusedError(f"Run {record.id}: {exc}") from None
    if source_id is None:
        return None  # the rules refuse a selection that names no source
    source = selectors.run_by_id(source_id)
    if source is None:
        msg = f"Run {record.id} reads run {source_id}, which is not here: import that one first"
        raise RunRefusedError(msg)
    return source


def _selection_of(record: RunRecord) -> ExperimentRun | None:
    if record.selected_by_id is None:
        return None
    selection = selectors.run_by_id(record.selected_by_id)
    if selection is None:
        msg = (
            f"Run {record.id} follows run {record.selected_by_id}, which is not here: "
            "import that one first"
        )
        raise RunRefusedError(msg)
    return selection


def _facts(
    record: RunRecord,
    rows: Sequence[Row],
    version: DatasetVersion,
    selected_by: ExperimentRun | None,
    model: ModelVersion | None,
    *,
    source: ExperimentRun | None = None,
) -> RunFacts:
    return RunFacts(
        label=f"Run {record.id}",
        purpose=record.purpose,
        split=record.split,
        keys=Keys(config=record.config_key, method=record.method_key),
        split_sha256=record.split_sha256,
        version=version,
        data_sha256=record.data_sha256,
        rows=rows,
        from_config=bool(record.config_path and record.config_sha256),
        commit=record.commit,
        dirty=record.dirty,
        selected_by=selected_by,
        reproduced=record.reproduced,
        model_org_id=None if model is None else model.org_id,
        not_run=not rows and is_not_run(record.kind, record.metrics),
        kind=record.kind,
        scorer=ScorerIdentity(record.model_name, record.model_version, record.prompt_style or None),
        params=record.params,
        registered_model=model,
        threshold=_threshold_block(record),
        source_run=source,
        config=record.config,
        fusion=_fusion_block(record),
        run_id=record.id,
    )


def _fusion_block(record: RunRecord) -> dict[str, object] | None:
    block = record.metrics.get("fusion")
    return block if isinstance(block, dict) else None


def _restored(
    record: RunRecord,
    version: DatasetVersion,
    selected_by: ExperimentRun | None,
    owner: Organization | None,
    model: ModelVersion | None,
) -> ExperimentRun:
    return ExperimentRun(
        id=record.id,
        created_at=record.created_at,
        updated_at=record.created_at,
        org=owner,
        name=record.name,
        kind=record.kind,
        purpose=record.purpose,
        split=record.split,
        model_name=record.model_name,
        model_version=record.model_version,
        prompt_style=record.prompt_style,
        registered_model=model,
        dataset=record.dataset,
        dataset_version=record.dataset_version,
        data_version=version,
        data_sha256=record.data_sha256,
        params=record.params,
        metrics=record.metrics,
        rows=[row.model_dump() for row in record.rows],
        config_path=record.config_path,
        config_sha256=record.config_sha256,
        config=record.config,
        config_key=record.config_key,
        method_key=record.method_key,
        split_sha256=record.split_sha256,
        commit=record.commit,
        dirty=record.dirty,
        selected_by=selected_by,
        seed=record.seed,
        environment=record.environment,
        duration_ms=record.duration_ms,
        artifacts=record.artifacts,
        reproduced=record.reproduced,
    )

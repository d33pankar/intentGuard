"""Recording a model version's calibration (ADR-0031), for the command line only: a
`calibrate` run of the experiments slice writes it in the run's transaction, as the
system, and `import_runs` gives it back to a fresh database from the run's export.

One calibration per version and prompt style, never replaced: a second is refused
(`CalibrationExistsError`, and the unique index when two race). Its owner is its
version's (a trigger holds it): a built-in's calibration is the project's, an
organization's model's is that organization's, whose trail records
`model.calibrated`. Every calibration, recorded now or given back by an import, meets
the same rules (`check_fit`): the run that fitted it is its model's owner's, and it was
fitted on data the model did not train on (train for a built-in, which never trained on
a dataset; val for a trained model). The run itself is read, never taken on the
caller's word: the experiments slice, which sits above, connects its reader at start-up
(`connect_run_reader`), and a calibration is written only for a recorded `calibrate` run
of that version and style whose owner and split meet the rules; with no reader
connected, none is written. The numbers are checked with the code that applies them
(`scoring.calibration.from_params`) before anything is written.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from django.db import IntegrityError, transaction

from intentguard.audit.services import record
from intentguard.core.db import violated_constraint
from intentguard.core.errors import ConflictError, InvalidInputError
from intentguard.domain.audit import AuditAction, AuditActor
from intentguard.modelregistry import selectors
from intentguard.modelregistry.models import Calibration, ModelVersion
from intentguard.scoring import registry
from intentguard.scoring.calibration import CalibrationError, from_params

CALIBRATION_TAKEN = "uniq_calibration_version_style"
SYSTEM_ACTOR = "calibrate"
# The keys the API's calibration card reads (`schemas.CalibrationOut`).
FIT_KEYS = frozenset(
    {"dataset", "version", "content_sha256", "split", "n", "folds", "seed", "left_out", "targets"}
)
METRIC_KEYS = frozenset({"n", "scored_labels", "brier", "ece", "reliability"})
TRAIN_SPLIT = "train"
VAL_SPLIT = "val"
CALIBRATE_KIND = "calibrate"


@dataclass(frozen=True, slots=True)
class FittingRun:
    """What the registry reads of the run that fitted a calibration: plain values, as
    the experiments slice's reader hands them over."""

    id: uuid.UUID
    org_id: uuid.UUID | None
    kind: str
    model_version_id: uuid.UUID | None
    prompt_style: str
    split: str


type RunReader = Callable[[uuid.UUID], FittingRun | None]
_run_reader: list[RunReader] = []


def connect_run_reader(reader: RunReader) -> None:
    """The experiments slice's reader of runs by id, connected at start-up
    (`experiments.apps`), as promotion's evidence reader is."""
    _run_reader[:] = [reader]


class CalibrationExistsError(ConflictError):
    code = "calibration_exists"
    title = "The model version already has its calibration for this prompt style"


class CalibrationInvalidError(InvalidInputError):
    code = "calibration_invalid"
    title = "The numbers are not a calibration"


class CalibrationRefusedError(InvalidInputError):
    code = "calibration_refused"
    title = "A calibration is fitted by its model's owner, on data the model did not train on"


def fit_split(model: ModelVersion) -> str:
    """The split a version's calibration fits on: train for a built-in, which never
    trained on a dataset; val for a trained model, which trained on train."""
    return TRAIN_SPLIT if model.family in registry.BUILTIN_FAMILIES else VAL_SPLIT


def check_fit(model: ModelVersion, *, run_owner_id: uuid.UUID | None, split: str) -> None:
    """Refuse a calibration whose run is not its model's owner's, or that was fitted on
    another split than `fit_split` names. A built-in's calibration is the project's and
    every organization's worker uses it, so only a project run fits one."""
    if run_owner_id != model.org_id:
        whose = "the project's (run it without --org)" if model.org_id is None else "its owner's"
        msg = f"{model.name} {model.version}: a calibration is fitted by a run of {whose}"
        raise CalibrationRefusedError(msg)
    wanted = fit_split(model)
    if split != wanted:
        msg = (
            f"{model.name} {model.version}: a built-in never trained on a dataset and fits on "
            "train; a trained model fits on val, the split it did not train on"
        )
        raise CalibrationRefusedError(msg)


def check_not_calibrated(model: ModelVersion, prompt_style: str | None) -> None:
    """Refuse before any scoring a version and style that have their calibration."""
    existing = selectors.calibration_for(model, prompt_style)
    if existing is None:
        return
    again = (
        "a built-in has no bundle to register again: its calibration is permanent until a "
        "build ships a new version of it"
        if model.family in registry.BUILTIN_FAMILIES
        else "register a new version from the same bundle to calibrate again"
    )
    msg = (
        f"{model.name} {model.version} ({prompt_style or 'no prompt style'}) has its "
        f"calibration from run {existing.run_id}; {again}"
    )
    raise CalibrationExistsError(msg)


def _check_run(
    model: ModelVersion,
    prompt_style: str | None,
    run_id: uuid.UUID,
    *,
    run_owner_id: uuid.UUID | None,
    split: str,
) -> None:
    """The run named is a recorded `calibrate` run of this version and style, its owner
    and split the ones given, and they meet `check_fit`."""
    run = _run_reader[0](run_id) if _run_reader else None
    if (
        run is None
        or run.kind != CALIBRATE_KIND
        or run.model_version_id != model.pk
        or run.prompt_style != (prompt_style or "")
        or run.org_id != run_owner_id
        or run.split != split
    ):
        msg = (
            f"Run {run_id} is not a recorded calibrate run of {model.name} {model.version} "
            f"({prompt_style or 'no prompt style'}) on {split}"
        )
        raise CalibrationRefusedError(msg)
    check_fit(model, run_owner_id=run.org_id, split=run.split)


def record_calibration(
    *,
    model: ModelVersion,
    prompt_style: str | None,
    method: str,
    params: Mapping[str, object],
    fit: Mapping[str, object],
    metrics: Mapping[str, object],
    run_id: uuid.UUID,
    run_owner_id: uuid.UUID | None,
) -> Calibration:
    """The version's calibration for `prompt_style`, owned as the version is, inside the
    caller's transaction (the run's), from a run of `run_owner_id` (None: the project)
    that meets `check_fit`."""
    try:
        from_params(method, params)
    except CalibrationError as exc:
        raise CalibrationInvalidError(str(exc)) from None
    if set(fit) != FIT_KEYS or set(metrics) != METRIC_KEYS:
        msg = "a calibration records its data and its figures in full"
        raise CalibrationInvalidError(msg)
    check_fit(model, run_owner_id=run_owner_id, split=str(fit["split"]))
    _check_run(model, prompt_style, run_id, run_owner_id=run_owner_id, split=str(fit["split"]))
    check_not_calibrated(model, prompt_style)
    try:
        with transaction.atomic():
            calibration = Calibration.objects.create(
                org_id=model.org_id,
                model_version=model,
                prompt_style=prompt_style or "",
                method=method,
                params=dict(params),
                fit=dict(fit),
                metrics=dict(metrics),
                run_id=run_id,
            )
    except IntegrityError as exc:
        if violated_constraint(exc) != CALIBRATION_TAKEN:
            raise
        check_not_calibrated(model, prompt_style)  # names the run that won
        raise
    if model.org is not None:
        record(
            org=model.org,
            actor=AuditActor.system(SYSTEM_ACTOR),
            action=AuditAction.MODEL_CALIBRATED,
            subject_type="model_version",
            subject_id=model.pk,
            subject_label=f"{model.name} {model.version}"[:120],
            context={
                "calibration_id": str(calibration.pk),
                "prompt_style": calibration.prompt_style,
                "method": method,
                "run_id": str(run_id),
            },
        )
    return calibration

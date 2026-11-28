"""A calibration recorded through the service (ADR-0031), with the numbers a test
chooses and figures of the shape a `calibrate` run records, from a recorded `calibrate`
run of the model's owner on the split its model fits on (the registry reads the run)."""

from __future__ import annotations

from collections.abc import Mapping

from intentguard.domain.decisions import PolicyParams
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.services import NewRun, ScorerIdentity, record_run
from intentguard.modelregistry.models import Calibration, ModelVersion
from intentguard.modelregistry.services import fit_split, record_calibration
from intentguard.scoring import registry
from intentguard.scoring.calibration_fit import Settings, calibration_block
from support.research import register_frozen, rows_for


def calibrate_run(
    model: ModelVersion, *, method: str = "isotonic", prompt_style: str | None = None
) -> tuple[ExperimentRun, dict[str, object]]:
    """A `calibrate` run of `model`'s owner over the frozen benchmark's split its model
    fits on (every item predicted right at 0.5), and its block."""
    data = register_frozen()
    split = fit_split(model)
    rows = rows_for(data.version, split)
    block = calibration_block(rows, Settings(method, folds=2))
    behaviour = (
        registry.bundle_behaviour(model.family, model.artifact_sha256)
        if model.artifact_sha256
        else registry.behaviour(model.name, prompt_style)
    )
    run = record_run(
        NewRun(
            name="calibration",
            kind="calibrate",
            purpose="selection",
            split=split,
            scorer=ScorerIdentity(model.name, model.version, prompt_style),
            params=PolicyParams(),
            rows=rows,
            data=data,
            seed=0,
            duration_ms=5,
            git=None,
            environment={"python": "3.14"},
            registered_model=model,
            behaviour={**behaviour, "calibration": method},
            artifacts={"bundle_sha256": model.artifact_sha256} if model.artifact_sha256 else {},
            calibration=block,
        ),
        owner=model.org,
    )
    return run, block


def calibrate(
    model: ModelVersion,
    params: Mapping[str, object] | None = None,
    *,
    method: str = "isotonic",
    prompt_style: str | None = None,
) -> Calibration:
    """`model`'s calibration for `prompt_style`: `params` when given (else what the
    method fitted on its run), with that run's figures."""
    run, block = calibrate_run(model, method=method, prompt_style=prompt_style)
    return record_calibration(
        model=model,
        prompt_style=prompt_style,
        method=method,
        params=dict(params) if params is not None else block["params"],  # type: ignore[arg-type]
        fit={
            "dataset": "wts-synthetic",
            "version": 1,
            "content_sha256": "c" * 64,
            "split": run.split,
            "n": block["n"],
            "folds": 2,
            "seed": 0,
            "left_out": block["left_out"],
            "targets": block["targets"],
        },
        metrics=block["metrics"],  # type: ignore[arg-type]
        run_id=run.pk,
        run_owner_id=run.org_id,
    )

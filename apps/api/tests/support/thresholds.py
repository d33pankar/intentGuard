"""Threshold runs recorded through the services (ADR-0033), for the tests that need one
without scoring texts: a clean `eval` val run of a model with spread scores (the
source), and the `threshold` selection run that reads its rows."""

from __future__ import annotations

from dataclasses import asdict

from intentguard.datasets import selectors as dataset_selectors
from intentguard.datasets.models import DatasetVersion
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.labels import Label
from intentguard.experiments.configs import LoadedConfig, ThresholdSettings, parse_config
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.provenance import GitState
from intentguard.experiments.services import NewRun, ScorerIdentity, record_run
from intentguard.experiments.services import thresholds as service
from intentguard.experiments.services.entry_models import EntryModel
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs.models import Organization
from intentguard.scoring import registry
from intentguard.scoring.benchmark import Row
from support.research import register_frozen

CLEAN = GitState(commit="f" * 40, dirty=False)
CONFIG = """\
name = "{name}"
kind = "{kind}"
seed = 3

[dataset]
name = "wts-synthetic"
version = 1
path = "datasets/synthetic"
{thresholds}
[[runs]]
model = "baseline"
split = "test"
"""
SETTINGS = ThresholdSettings(cost_ratios=(1.0, 5.0), review_costs=(0.1,))


def _stated(settings: ThresholdSettings) -> str:
    return (
        "\n[thresholds]\n"
        f"cost_ratios = {list(settings.cost_ratios)}\n"
        f"review_costs = {list(settings.review_costs)}\n"
        f"objectives = {[str(o) for o in settings.objectives]}\n".replace("'", '"')
    )


def loaded(
    kind: str, name: str = "h2", *, settings: ThresholdSettings | None = SETTINGS
) -> LoadedConfig:
    """A parsed config of `kind`, as a file under `experiments/h2/` would give it; a
    threshold config states `settings` (None: it states none, and the defaults apply)."""
    thresholds = _stated(settings) if kind == "threshold" and settings is not None else ""
    data = CONFIG.format(name=name, kind=kind, thresholds=thresholds).encode()
    return LoadedConfig(parse_config(data, source="test"), f"experiments/h2/{name}.toml", "a" * 64)


# Interested items score a little higher than disengaged ones, with an overlap in the
# middle where a threshold errs one way or the other (a band can send it to review), and
# uncertain items sit across it.
BASES = {Label.INTERESTED: 0.55, Label.DISENGAGED: 0.45, Label.UNCERTAIN: 0.5}


def spread_rows(version: DatasetVersion, split: str) -> list[Row]:
    rows = []
    for index, item in enumerate(dataset_selectors.split_items(version, split)):
        score = round(BASES[Label(item.label)] + 0.04 * (index % 5) - 0.08, 3)
        rows.append(Row(item.key, item.scenario, item.label, item.label, score, None, item.style))
    return rows


def entry_of(model: ModelVersion, prompt_style: str | None = None) -> EntryModel:
    behaviour = (
        registry.bundle_behaviour(model.family, model.artifact_sha256)
        if model.artifact_sha256
        else None
    )
    return EntryModel(ScorerIdentity(model.name, model.version, prompt_style), model, behaviour)


def _behaviour(model: ModelVersion, prompt_style: str | None) -> dict[str, object]:
    if model.artifact_sha256:
        return dict(registry.bundle_behaviour(model.family, model.artifact_sha256))
    return dict(registry.behaviour(model.name, prompt_style))


def source_run(
    model: ModelVersion,
    *,
    owner: Organization | None = None,
    prompt_style: str | None = None,
    git: GitState | None = CLEAN,
    kind: str = "eval",
    bundle_sha256: str | None = None,
) -> ExperimentRun:
    """A val run of `model` from a config at a clean commit: what a threshold reads. A
    trained model's records its bundle's checksum, unless `bundle_sha256` says another."""
    data = register_frozen()
    scored = model.artifact_sha256 if bundle_sha256 is None else bundle_sha256
    return record_run(
        NewRun(
            name="h2-source",
            kind=kind,
            purpose="selection",
            split="val",
            scorer=ScorerIdentity(model.name, model.version, prompt_style),
            params=PolicyParams(),
            rows=spread_rows(data.version, "val"),
            data=data,
            seed=0,
            duration_ms=1,
            git=git,
            environment={},
            config=loaded("eval", "h2-source"),
            registered_model=model,
            behaviour=_behaviour(model, prompt_style),
            artifacts={"bundle_sha256": scored} if scored else {},
        ),
        owner=owner,
    )


def selection_new(
    source: ExperimentRun,
    model: ModelVersion,
    *,
    settings: ThresholdSettings = SETTINGS,
    calibration: dict[str, object] | None = None,
    prompt_style: str | None = None,
    **fields: object,
) -> NewRun:
    """The threshold selection run reading `source`, before it is recorded."""
    data = register_frozen()
    rows = service.rows_of(source)
    scoring_settings = service.settings_from(settings)
    defaults: dict[str, object] = {
        "name": "h2",
        "kind": "threshold",
        "purpose": "selection",
        "split": "val",
        "scorer": ScorerIdentity(model.name, model.version, prompt_style),
        "params": PolicyParams(),
        "rows": rows,
        "data": data,
        "seed": 3,
        "duration_ms": 1,
        "git": CLEAN,
        "environment": {},
        "config": loaded("threshold", settings=settings),
        "registered_model": model,
        "artifacts": service.source_artifacts(source),
        "behaviour": service.behaviour_of(
            entry_of(model, prompt_style), scoring_settings, calibration
        ),
        "threshold": service.selection(
            rows,
            scoring_settings,
            calibration,
            seed=3,
            source_id=source.pk,
            source_config_key=source.config_key,
        ),
        "source_run": source,
    }
    return NewRun(**{**defaults, **fields})  # type: ignore[arg-type]


def threshold_run(
    model: ModelVersion,
    *,
    owner: Organization | None = None,
    calibration: dict[str, object] | None = None,
    prompt_style: str | None = None,
) -> ExperimentRun:
    """A recorded threshold selection run of `model`, from its recorded source."""
    source = source_run(model, owner=owner, prompt_style=prompt_style)
    new = selection_new(source, model, calibration=calibration, prompt_style=prompt_style)
    return record_run(new, owner=owner)


def as_dicts(rows: list[Row]) -> list[dict[str, object]]:
    return [asdict(row) for row in rows]

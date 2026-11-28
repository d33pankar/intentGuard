"""The run registry's rules (ADR-0028), one set for a run recorded now and for a run
imported from its export.

- A selection run reads train or val and follows no other run.
- Final and reproduction runs read the test split only, come from a config file at
  a clean commit, and are their owner's: a run reads the project's data or its own
  organization's, and follows only a run of its own owner.
- A run read the content its dataset version holds (its checksum is the version's),
  and its rows are the items of its split, key for key and label for label, and its
  split hash is theirs.
- A final run follows a clean val run of the same configuration that a config file
  recorded. There is one per owner and configuration on a dataset version, and one
  per owner and method on the same test items under any dataset. The partial unique
  indexes back both checks when two runs race.
- A reproduction repeats a final run: it names that run's selection, and says
  whether its rows equal the final run's, which is checked.
- A `train` run the probe refused (ADR-0031) is a selection run with no rows, whose
  figures are the probe's alone (`not_run`), so the report can list it.
- A `threshold` run (ADR-0033) comes from a config file and holds its thresholds block,
  whose settings are its config's (the defaults when it states none). Its selection
  run reads the rows of one recorded val run (`source_run`): an `eval` run of the same
  model, policy and dataset version, from a config at a clean commit, the project's or
  the run owner's own, never a test run, whose configuration key is the one the block
  names (`source_config_key`: recorded now, this build's key for that model, pipeline
  and policy, so a source scored before a guard, prompt or pinned revision changed is
  refused; imported, the block's value); its rows are that run's, row for row. Its
  final run and reproductions follow a `threshold` selection run and score test with
  exactly the values, settings and calibration that run froze. A calibration the block
  names is its model's for the style.
- A `fusion` run (slice 4.9) comes from a config file and holds its fusion block
  (`metrics.fusion`, `scoring.fusion_runs`), no item rows: its texts are the items it
  read (train and val for its selection, test for its final run and reproductions), key
  for key and label for label, and the block is computed again from those texts, the
  config's settings and band, the calibration it read and, on test, the choices its
  selection froze; any difference refuses it. A reproduction matches when its texts and
  rows are its final run's.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from intentguard.core.errors import ConflictError
from intentguard.datasets import selectors as dataset_selectors
from intentguard.datasets.models import DatasetItem, DatasetVersion
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.guards import V1, GuardSet
from intentguard.domain.research import (
    TEST_SPLIT,
    RunKind,
    RunPurpose,
    SplitRefusedError,
    check_read,
)
from intentguard.experiments import selectors
from intentguard.experiments.configs import FusionSettings, ThresholdSettings
from intentguard.experiments.models import ExperimentRun
from intentguard.modelregistry import selectors as model_selectors
from intentguard.modelregistry.models import ModelVersion
from intentguard.orgs.models import Organization
from intentguard.scoring import fusion_runs, keys, registry
from intentguard.scoring.benchmark import Row
from intentguard.scoring.calibration import CALIBRATED, RAW
from intentguard.scoring.dataset_files import split_sha256
from intentguard.scoring.thresholds import SELECTION_STAGE, TEST_STAGE, identity

VAL_SPLIT = "val"
NOT_RUN = "not_run"  # a probe-refused train run's only figure: the probe's (ADR-0031)


class RunRefusedError(ConflictError):
    code = "run_refused"
    title = "The run breaks a rule of the run registry"


class SplitGuardError(RunRefusedError):
    code = "test_split_refused"
    title = "The test split is read only by a final or a reproduction run"


class FinalRunExistsError(RunRefusedError):
    code = "final_run_exists"
    title = "The configuration already has its final run on these test items"


class SelectionMissingError(RunRefusedError):
    code = "selection_run_missing"
    title = "A final run needs a clean val run of its configuration first"


@dataclass(frozen=True, slots=True)
class ScorerIdentity:
    """What identifies a model in a run: its name, exact version and prompt style."""

    name: str
    version: str
    prompt_style: str | None = None


@dataclass(frozen=True, slots=True)
class Keys:
    """`config`: the configuration on its dataset version. `method`: the same without
    the dataset, so the same test items under another dataset meet it again."""

    config: str
    method: str


def run_keys(
    *,
    kind: str,
    scorer: ScorerIdentity,
    params: PolicyParams,
    version: DatasetVersion,
    behaviour: Mapping[str, object] | None = None,
    guards: GuardSet = V1,
) -> Keys:
    """The keys of a configuration, from what defines its scores: the model's identity
    and behaviour (weights, training data, prompt; for a bundle model its family and its
    bundle's checksum, `registry.bundle_behaviour`), the pipeline's guards (the guard set's
    own hash: `v1`, the default, is the one every earlier key hashed) and the policy, and
    for `config` the dataset version, all by values that read the same in every
    database."""
    method = keys.method_identity(
        kind=kind,
        name=scorer.name,
        version=scorer.version,
        prompt_style=scorer.prompt_style,
        behaviour=behaviour
        if behaviour is not None
        else registry.behaviour(scorer.name, scorer.prompt_style),
        params=params,
        guards=guards,
    )
    config, method_key = keys.keys_of(
        method,
        dataset=version.dataset_name,
        version=version.version,
        content_sha256=version.content_sha256,
    )
    return Keys(config=config, method=method_key)


@dataclass(frozen=True, slots=True)
class RunFacts:
    """What the rules read of a run, recorded now or imported."""

    label: str  # how a refusal names the run
    purpose: str
    split: str
    keys: Keys
    split_sha256: str
    version: DatasetVersion
    data_sha256: str  # the content the run read, hashed as it read it
    rows: Sequence[Row]
    from_config: bool
    commit: str
    dirty: bool | None
    selected_by: ExperimentRun | None
    reproduced: bool | None
    # The owner of the registered model the run names (None: the project's, or none).
    model_org_id: uuid.UUID | None = None
    not_run: bool = False  # a train run the probe refused: no rows (ADR-0031)
    kind: str = RunKind.EVAL
    scorer: ScorerIdentity | None = None
    params: Mapping[str, object] | None = None  # the policy the rows were labelled with
    registered_model: ModelVersion | None = None
    # A `threshold` run's block (`metrics.threshold`), and the val run its selection read.
    threshold: Mapping[str, object] | None = None
    source_run: ExperimentRun | None = None
    config: Mapping[str, object] | None = None  # the config as parsed
    # Recorded now (never imported): this build's `eval` configuration key for the
    # selection's model, pipeline, policy and dataset version, which its source must have.
    source_key_now: str | None = None
    # A `fusion` run's block (`metrics.fusion`) and the run's id, which its learned
    # numbers name (`fitted_by`).
    fusion: Mapping[str, object] | None = None
    run_id: uuid.UUID | None = None


def not_run_figures(probe: Mapping[str, object]) -> dict[str, object]:
    """A probe-refused train run's metrics: the probe's figures, and nothing else."""
    return {NOT_RUN: dict(probe)}


def is_not_run(kind: str, figures: Mapping[str, object]) -> bool:
    return kind == RunKind.TRAIN and set(figures) == {NOT_RUN}


def same_rows(rows: Sequence[Row], final: ExperimentRun) -> bool:
    return bool([asdict(row) for row in rows] == final.rows)


def check_rules(facts: RunFacts, owner: Organization | None) -> None:
    """Refuse a run that breaks a rule; `owner` is None for the project."""
    _check_split(facts)
    _check_owner(facts, owner)
    _check_threshold(facts, owner)
    _check_fusion(facts)
    if facts.data_sha256 != facts.version.content_sha256:
        raise RunRefusedError(f"{facts.label}: it read other content than {facts.version} holds")
    if facts.not_run:
        if facts.purpose != RunPurpose.SELECTION or facts.rows or facts.selected_by is not None:
            raise RunRefusedError(
                f"{facts.label}: a train run the probe refused is a selection run with no rows"
            )
        _check_split_hash(facts, dataset_selectors.split_items(facts.version, facts.split))
        return
    if facts.purpose == RunPurpose.SELECTION:
        if facts.selected_by is not None:
            raise RunRefusedError(f"{facts.label}: a selection run follows no other run")
        _check_rows(facts)
        return
    if not facts.from_config:
        raise RunRefusedError(
            f"{facts.label}: a final or a reproduction run comes from a config file"
        )
    if not facts.commit or facts.dirty is not False:
        raise RunRefusedError(f"{facts.label}: a final or a reproduction run is at a clean commit")
    _check_rows(facts)
    if facts.purpose == RunPurpose.FINAL:
        _check_first_look(facts, owner)
        _check_selection(facts)
    else:
        _check_reproduction(facts, owner)


def _check_split(facts: RunFacts) -> None:
    try:
        check_read(facts.split, facts.purpose)
    except SplitRefusedError as exc:
        raise SplitGuardError(str(exc)) from None
    if facts.purpose != RunPurpose.SELECTION and facts.split != TEST_SPLIT:
        raise RunRefusedError(f"{facts.label}: final and reproduction runs read the test split")
    if facts.reproduced is not None and facts.purpose != RunPurpose.REPRODUCTION:
        raise RunRefusedError(f"{facts.label}: only a reproduction records whether it matched")


def _check_owner(facts: RunFacts, owner: Organization | None) -> None:
    """A project run that named a tenant's dataset, run or model would show it to every
    organization, and a tenant's run that named another's model would evaluate it as
    evidence for a promotion (ADR-0030)."""
    owner_id = None if owner is None else owner.pk
    if facts.version.dataset.org_id not in (None, owner_id):
        raise RunRefusedError(
            f"{facts.label}: a run reads the project's datasets or its own organization's"
        )
    if facts.selected_by is not None and facts.selected_by.org_id != owner_id:
        raise RunRefusedError(f"{facts.label}: a run follows a run of its own owner only")
    if facts.model_org_id not in (None, owner_id):
        raise RunRefusedError(
            f"{facts.label}: a run names the project's model versions or its own organization's"
        )


def _check_rows(facts: RunFacts) -> None:
    if facts.kind == RunKind.FUSION:
        _check_fusion_texts(facts)
        return
    items = dataset_selectors.split_items(facts.version, facts.split)
    if not facts.rows:
        raise RunRefusedError(f"{facts.label}: a run scores at least one item")
    keys = [row.id for row in facts.rows]
    if len(set(keys)) != len(keys) or sorted(
        (row.id, row.expected) for row in facts.rows
    ) != sorted((item.key, item.label) for item in items):
        raise RunRefusedError(
            f"{facts.label}: its rows are not the {facts.split} items of {facts.version}"
        )
    _check_split_hash(facts, items)


def _check_split_hash(facts: RunFacts, items: Sequence[DatasetItem]) -> None:
    if facts.split_sha256 != split_sha256((item.text_sha256, item.label) for item in items):
        raise RunRefusedError(f"{facts.label}: its split hash is not that of its items")


def _check_first_look(facts: RunFacts, owner: Organization | None) -> None:
    final = selectors.final_run(owner, data_version=facts.version, config_key=facts.keys.config)
    twin = final or selectors.final_for_items(
        owner, split_sha256=facts.split_sha256, method_key=facts.keys.method
    )
    if twin is not None:
        raise FinalRunExistsError(
            f"{facts.label}: these test items had their final run for this configuration "
            f"(run {twin.pk}); run that config again to reproduce it"
        )


def _check_selection(facts: RunFacts) -> None:
    selection = facts.selected_by
    if selection is None:
        raise SelectionMissingError(f"{facts.label}: no val run of this configuration")
    if (
        selection.split != VAL_SPLIT
        or selection.purpose != RunPurpose.SELECTION
        or selection.config_key != facts.keys.config
        or selection.data_version_id != facts.version.pk
        or not selection.config_sha256
    ):
        raise SelectionMissingError(
            f"{facts.label}: run {selection.pk} is not a val run of this configuration "
            "from a config file"
        )
    if selection.dirty is not False:
        raise SelectionMissingError(
            f"{facts.label}: its val run {selection.pk} was recorded with uncommitted changes"
        )


def _check_reproduction(facts: RunFacts, owner: Organization | None) -> None:
    final = selectors.final_run(owner, data_version=facts.version, config_key=facts.keys.config)
    if final is None:
        raise RunRefusedError(
            f"{facts.label}: a reproduction repeats a final run, and there is none"
        )
    if facts.selected_by is None or facts.selected_by.pk != final.selected_by_id:
        raise RunRefusedError(f"{facts.label}: a reproduction names its final run's selection")
    if facts.reproduced is None:
        raise RunRefusedError(f"{facts.label}: a reproduction records whether it matched")
    matched = (
        same_fusion(facts.fusion, final)
        if facts.kind == RunKind.FUSION
        else same_rows(facts.rows, final)
    )
    if facts.reproduced != matched:
        raise RunRefusedError(
            f"{facts.label}: whether it matched does not follow from its rows and final run"
        )


# ---- threshold runs (ADR-0033) ----------------------------------------------------------


THRESHOLDS_KEY = "thresholds"  # what a threshold configuration adds to the behaviour


def rows_of(run: ExperimentRun) -> list[Row]:
    """A recorded run's rows (rows written before 4.0 name no style)."""
    return [Row(**{"style": "", **row}) for row in run.rows]


def model_behaviour(behaviour: Mapping[str, object]) -> dict[str, object]:
    """A threshold configuration's behaviour without its thresholds: the model's, as an
    `eval` run of it records it."""
    return {key: value for key, value in behaviour.items() if key != THRESHOLDS_KEY}


def eval_key(
    *,
    scorer: ScorerIdentity,
    params: PolicyParams,
    version: DatasetVersion,
    behaviour: Mapping[str, object] | None,
    guards: GuardSet = V1,
) -> str:
    """This build's configuration key of an `eval` run of the model: the key a threshold
    selection's source must have."""
    return run_keys(
        kind=RunKind.EVAL,
        scorer=scorer,
        params=params,
        version=version,
        behaviour=behaviour,
        guards=guards,
    ).config


def effective_settings(config: Mapping[str, object] | None) -> dict[str, object]:
    """The `[thresholds]` a config states, or the defaults when it states none, checked
    and bounded by the config model."""
    stated = (config or {}).get(THRESHOLDS_KEY)
    return ThresholdSettings.model_validate(stated or {}).model_dump(mode="json")


def check_source(
    source: ExperimentRun,
    *,
    label: str,
    owner: Organization | None,
    version: DatasetVersion,
    scorer: ScorerIdentity,
    params: Mapping[str, object],
    model: ModelVersion | None,
    config_key: str,
) -> None:
    """The val run a threshold selection reads: refused unless it is a clean `eval` val
    run of the same model (a trained model's: of its bundle's bytes), policy and dataset
    version that a config recorded, the project's or the run owner's own, whose
    configuration key is `config_key` (what defines its scores: the model's behaviour,
    the guards, the policy). A test run is refused by the split guard: a selection never
    reads a test item, not even through another run's rows."""
    owner_id = None if owner is None else owner.pk
    if source.split == TEST_SPLIT or source.purpose != RunPurpose.SELECTION:
        raise SplitGuardError(
            f"{label}: run {source.pk} read the test split; a threshold is chosen on a val "
            "run's rows, never a test run's (ADR-0028)"
        )
    if source.org_id not in (None, owner_id):
        raise RunRefusedError(f"{label}: a run reads the project's runs or its own organization's")
    if source.kind != RunKind.EVAL or source.split != VAL_SPLIT:
        raise RunRefusedError(f"{label}: run {source.pk} is not an eval run on val")
    if not source.config_sha256 or source.dirty is not False:
        raise RunRefusedError(
            f"{label}: run {source.pk} was not recorded from a config file at a clean commit"
        )
    if source.data_version_id != version.pk:
        raise RunRefusedError(f"{label}: run {source.pk} read another dataset version")
    if (source.model_name, source.model_version, source.prompt_style) != (
        scorer.name,
        scorer.version,
        scorer.prompt_style or "",
    ) or (
        # A trained model not restored here (an import) links neither run.
        model is not None
        and source.registered_model_id is not None
        and source.registered_model_id != model.pk
    ):
        raise RunRefusedError(f"{label}: run {source.pk} scored another model or prompt style")
    scored = source.artifacts.get("bundle_sha256") if isinstance(source.artifacts, dict) else None
    if model is not None and model.artifact_sha256 and scored != model.artifact_sha256:
        raise RunRefusedError(
            f"{label}: run {source.pk} did not score {model.name} {model.version}'s bundle"
        )
    if source.params != dict(params):
        raise RunRefusedError(f"{label}: run {source.pk} labelled its rows with another policy")
    if source.config_key != config_key:
        raise RunRefusedError(
            f"{label}: run {source.pk} was scored by another configuration than this one "
            "(its guards, prompt, pinned revision or training differ): record its val run again"
        )


def _check_threshold(facts: RunFacts, owner: Organization | None) -> None:
    block = facts.threshold
    if facts.kind != RunKind.THRESHOLD:
        if block is not None or facts.source_run is not None:
            raise RunRefusedError(f"{facts.label}: only a threshold run holds thresholds")
        return
    if block is None or not facts.from_config:
        raise RunRefusedError(
            f"{facts.label}: a threshold run comes from a config file and holds its thresholds"
        )
    _check_calibration(facts, block)
    try:
        stated = effective_settings(facts.config)
        recorded = ThresholdSettings.model_validate(block.get("settings")).model_dump(mode="json")
    except ValueError:
        raise RunRefusedError(f"{facts.label}: its thresholds' settings do not validate") from None
    if recorded != stated:
        raise RunRefusedError(f"{facts.label}: its thresholds' settings are not its config's")
    if facts.purpose == RunPurpose.SELECTION:
        _check_selection_block(facts, block, owner)
    else:
        _check_frozen(facts, block)


def _check_selection_block(
    facts: RunFacts, block: Mapping[str, object], owner: Organization | None
) -> None:
    source = facts.source_run
    if facts.split != VAL_SPLIT:
        raise RunRefusedError(f"{facts.label}: a threshold is chosen on val")
    if block.get("stage") != SELECTION_STAGE or source is None or facts.scorer is None:
        raise RunRefusedError(f"{facts.label}: a threshold selection names the val run it reads")
    if block.get("source_run_id") != str(source.pk):
        raise RunRefusedError(f"{facts.label}: its block names another run than it read")
    named = block.get("source_config_key")
    if not isinstance(named, str):
        raise RunRefusedError(f"{facts.label}: its block names no source configuration")
    check_source(
        source,
        label=facts.label,
        owner=owner,
        version=facts.version,
        scorer=facts.scorer,
        params=facts.params or {},
        model=facts.registered_model,
        config_key=named,
    )
    if facts.source_key_now is not None and named != facts.source_key_now:
        raise RunRefusedError(
            f"{facts.label}: run {source.pk} was scored by another configuration than this "
            "build's (its guards, prompt, pinned revision or training differ): record its val "
            "run again"
        )
    if [asdict(row) for row in facts.rows] != [asdict(row) for row in rows_of(source)]:
        raise RunRefusedError(f"{facts.label}: its rows are not run {source.pk}'s")


def _check_frozen(facts: RunFacts, block: Mapping[str, object]) -> None:
    """A test threshold run scores with what its selection run froze, and nothing else."""
    selection = facts.selected_by
    chosen = None if selection is None else selection.metrics.get("threshold")
    if selection is None or selection.kind != RunKind.THRESHOLD or not isinstance(chosen, dict):
        raise SelectionMissingError(f"{facts.label}: a test threshold run follows a threshold run")
    if (
        facts.source_run is not None
        or block.get("source_run_id") is not None
        or block.get("source_config_key") is not None
    ):
        raise RunRefusedError(f"{facts.label}: a test threshold run reads no other run's rows")
    mine, theirs = block.get("choices"), chosen.get("choices")
    if (
        block.get("stage") != TEST_STAGE
        or not isinstance(mine, list)
        or not isinstance(theirs, list)
        or [identity(choice) for choice in mine] != [identity(choice) for choice in theirs]
        or any(
            block.get(key) != chosen.get(key) for key in ("settings", "score_kind", "calibration")
        )
    ):
        raise RunRefusedError(
            f"{facts.label}: it scores test with other values than run {selection.pk} froze"
        )


def _check_calibration(facts: RunFacts, block: Mapping[str, object]) -> None:
    """The block reads raw scores, or its model's calibration for the style. A trained
    model not restored here (an import) has nothing to check it against."""
    used = block.get("calibration")
    kind = block.get("score_kind")
    if (used is None) != (kind == RAW) or kind not in (RAW, CALIBRATED):
        raise RunRefusedError(f"{facts.label}: its score kind is not its calibration's")
    model = facts.registered_model
    if used is None or model is None:
        return
    style = None if facts.scorer is None else facts.scorer.prompt_style
    current = model_selectors.calibration_for(model, style)
    if current is None or {"method": current.method, "params": current.params} != used:
        raise RunRefusedError(
            f"{facts.label}: the calibration it read is not {model.name} {model.version}'s "
            "for the style"
        )


# ---- fusion runs (slice 4.9) -------------------------------------------------------------


FUSION_KEY = "fusion"  # what a fusion configuration adds to the behaviour
FUSION_SPLITS: dict[str, tuple[str, ...]] = {
    RunPurpose.SELECTION: ("train", VAL_SPLIT),
    RunPurpose.FINAL: (TEST_SPLIT,),
    RunPurpose.REPRODUCTION: (TEST_SPLIT,),
}


def fusion_settings(
    config: Mapping[str, object] | None, params: Mapping[str, object] | PolicyParams
) -> fusion_runs.Settings:
    """The settings a fusion config states (`[fusion]`, the defaults when it states
    none, bounded by the config model) with the band its runs decide with."""
    stated = (config or {}).get(FUSION_KEY)
    chosen = FusionSettings.model_validate(stated or {})
    band = params if isinstance(params, PolicyParams) else _band(params)
    return fusion_runs.Settings(
        cost_ratio=chosen.cost_ratio, review_cost=chosen.review_cost, params=band
    )


def _number(value: object) -> float:
    """A band's number as recorded: 0 to 1, compared before it is converted, so an int
    past float range is refused rather than raised on."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value <= 1:
        raise fusion_runs.FusionRunError("a fusion run records its band, numbers from 0 to 1")
    return float(value)


def _band(params: Mapping[str, object]) -> PolicyParams:
    return PolicyParams(
        threshold=_number(params.get("threshold")),
        review_low=_number(params.get("review_low")),
        review_high=_number(params.get("review_high")),
    )


def same_fusion(block: Mapping[str, object] | None, final: ExperimentRun) -> bool:
    """Whether a fusion reproduction's texts and rows are its final run's."""
    theirs = final.metrics.get(FUSION_KEY) if isinstance(final.metrics, dict) else None
    if block is None or not isinstance(theirs, dict):
        return False
    return all(block.get(key) == theirs.get(key) for key in ("texts", "rows"))


def fusion_block_again(
    *,
    purpose: str,
    recorded: Mapping[str, Any],
    settings: fusion_runs.Settings,
    seed: int,
    run_id: uuid.UUID | None,
    selected_by: ExperimentRun | None,
) -> dict[str, object]:
    """A fusion block computed again from its texts: a selection's from the config's
    settings and the calibration it read, its learned numbers the recorded ones once a
    refit agrees with them within `fusion_fit.IMPORT_TOLERANCE`; a test run's from what
    its selection froze. The one computation a run recorded now and an imported run both
    meet."""
    texts = recorded.get("texts")
    if not isinstance(texts, list):
        raise fusion_runs.FusionRunError("a fusion block lists its texts")
    read = [fusion_runs.text_of(text) for text in texts]
    calibration = recorded.get("calibration")
    if purpose == RunPurpose.SELECTION:
        if run_id is None:
            raise fusion_runs.FusionRunError("a selection's learned numbers name its run")
        return fusion_runs.selection_block(
            read, settings, calibration, seed=seed, run_id=str(run_id), recorded=recorded
        )
    chosen = None if selected_by is None else selected_by.metrics.get(FUSION_KEY)
    if selected_by is None or selected_by.kind != RunKind.FUSION or not isinstance(chosen, dict):
        raise fusion_runs.FusionRunError("a test fusion run follows a fusion selection run")
    return fusion_runs.frozen_block(
        read,
        settings,
        calibration,
        chosen,
        seed=seed,
        selection_run_id=str(selected_by.pk),
    )


def _check_fusion(facts: RunFacts) -> None:
    block = facts.fusion
    if facts.kind != RunKind.FUSION:
        if block is not None:
            raise RunRefusedError(f"{facts.label}: only a fusion run holds a fusion block")
        return
    if block is None or not facts.from_config:
        raise RunRefusedError(
            f"{facts.label}: a fusion run comes from a config file and holds its fusion block"
        )
    if facts.rows:
        raise RunRefusedError(f"{facts.label}: a fusion run's rows are in its block")
    _check_calibration(facts, block)
    if block.get("seed") != (facts.config or {}).get("seed"):
        raise RunRefusedError(f"{facts.label}: its fusion block's seed is not its config's")
    selection = facts.selected_by
    if facts.purpose != RunPurpose.SELECTION and (
        selection is None or selection.kind != RunKind.FUSION
    ):
        raise SelectionMissingError(f"{facts.label}: a test fusion run follows a fusion run")
    try:
        again = fusion_block_again(
            purpose=facts.purpose,
            recorded=block,
            settings=fusion_settings(facts.config, facts.params or {}),
            seed=_seed_of(block),
            run_id=facts.run_id,
            selected_by=selection,
        )
    # Every reader of the block refuses what it cannot read (`FusionRunError`, a
    # ValueError); the rest is a backstop, so a crafted export is refused, never a crash.
    except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
        raise RunRefusedError(
            f"{facts.label}: its fusion block cannot be computed again ({exc})"
        ) from None
    if again != dict(block):
        raise RunRefusedError(f"{facts.label}: its fusion block does not follow from its texts")


def _seed_of(block: Mapping[str, object]) -> int:
    seed = block.get("seed")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise fusion_runs.FusionRunError("a fusion block records its seed")
    return seed


def _check_fusion_texts(facts: RunFacts) -> None:
    """A fusion run's texts are the items of the splits it read, key for key, with their
    labels, cases, channels and orders, and its split hash is its split's."""
    block = facts.fusion or {}
    texts = block.get("texts")
    if not isinstance(texts, list) or not texts:
        raise RunRefusedError(f"{facts.label}: a fusion run scores at least one text")
    items = [
        item
        for split in FUSION_SPLITS[facts.purpose]
        for item in dataset_selectors.split_items(facts.version, split)
    ]
    read = sorted(
        (t["key"], t["split"], t["label"], t["case"], t["channel"], t["order"])
        for t in texts
        if isinstance(t, dict)
    )
    held = sorted((i.key, i.split, i.label, i.case_key, i.channel, i.order) for i in items)
    if read != held:
        raise RunRefusedError(
            f"{facts.label}: its texts are not the {'/'.join(FUSION_SPLITS[facts.purpose])} "
            f"items of {facts.version}"
        )
    labels = {i.key: getattr(i, "case_label", None) for i in items}
    if any(labels[t["key"]] not in (None, t["case_label"]) for t in texts):
        raise RunRefusedError(f"{facts.label}: its texts' case labels are not {facts.version}'s")
    _check_split_hash(facts, dataset_selectors.split_items(facts.version, facts.split))

"""Fusion runs (slice 4.9, H3): a `fusion` config's entries, run by `run_config` beside
the `eval` and `threshold` ones.

- A config names a `multichannel` dataset version (call, email and form texts only),
  one model (a built-in by its name, a trained model by its name and `version`; with
  `calibrated = true` its scores pass through its calibration for the style, which must
  exist), the band every method decides with (`[policy]`, the benchmark's by default)
  and the costs its choices are judged by (`[fusion]`: `C_FS : C_FC` 5 to 1 and a review
  cost of 0.2 by default).
- Its val entry is the selection run: it scores every train and val text once through
  the worker's pipeline (`scoring.benchmark.evaluate`; the model's verified bundle and
  its checksum, as an `eval` entry does), then applies the pure fusion functions over
  the seven patterns of each case (`scoring.fusion_runs`): `weighted`'s weights are
  chosen from the grid by the val loss, `learned` is fitted on train with its
  regularization chosen by the same loss. The test split is never read.
- Its test entry (`--final`) scores test once and applies what the selection froze;
  later runs are reproductions, which match when their texts and rows do.
- The configuration's keys add the settings and the calibration to the model's
  behaviour, so a selection and its test run share them.
- The block is computed again by the registry's rules (`rules.fusion_block_again`) when
  the run is recorded and when it is imported: one computation for both.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from intentguard.core.errors import InvalidInputError
from intentguard.domain.costs import is_stop_or_continue
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.guards import V1, GuardSet
from intentguard.domain.labels import Label
from intentguard.domain.research import RunPurpose
from intentguard.experiments.configs import RunSpec
from intentguard.experiments.models import ExperimentRun
from intentguard.experiments.services.entry_models import EntryModel
from intentguard.experiments.services.rules import (
    FUSION_KEY,
    FUSION_SPLITS,
    fusion_block_again,
)
from intentguard.experiments.services.thresholds import calibration_of
from intentguard.scoring import registry
from intentguard.scoring.benchmark import evaluate
from intentguard.scoring.dataset_files import MULTICHANNEL, FileDataset
from intentguard.scoring.fusion_runs import (
    FITTED,
    PATTERN_CHANNELS,
    Settings,
    Text,
    frozen_block,
    selection_block,
)
from intentguard.scoring.protocol import Scorer


def check_data(files: FileDataset, *, label: str) -> None:
    """Refuse, before anything is scored, a version that is not multichannel or holds a
    text on another channel than call, email and form."""
    if files.task != MULTICHANNEL:
        msg = f"{label}: a fusion config reads a multichannel dataset version"
        raise InvalidInputError(msg)
    other = sorted({item.channel for item in files.items} - set(PATTERN_CHANNELS))
    if other:
        msg = (
            f"{label}: a fusion run reads {', '.join(PATTERN_CHANNELS)} texts; the version "
            f"holds {', '.join(other)} texts too"
        )
        raise InvalidInputError(msg)


def check_judged(files: FileDataset, split: str, *, label: str) -> None:
    """Refuse, before anything is read or scored, a split with no case labelled
    INTERESTED or DISENGAGED: no loss is judged on it, and a test split read for nothing
    would still be a look. Only the items' labels are read."""
    if not any(
        item.split == split and is_stop_or_continue(Label(item.case_label))
        for item in files.items
        if item.case_label
    ):
        msg = f"{label}: the {split} split holds no case labelled INTERESTED or DISENGAGED"
        raise InvalidInputError(msg)


def calibration_for(entry: EntryModel, spec: RunSpec, *, label: str) -> dict[str, Any] | None:
    """The calibration a `calibrated` entry's scores pass through: its model's for the
    style, which must exist; None for raw scores."""
    if not spec.calibrated:
        return None
    found = calibration_of(entry.model, entry.identity.prompt_style)
    if found is None:
        msg = (
            f"{label}: {entry.identity.name} has no calibration for its prompt style; "
            "calibrate it first, or run it raw (calibrated = false)"
        )
        raise InvalidInputError(msg)
    return found


def behaviour_of(
    entry: EntryModel, settings: Settings, calibration: Mapping[str, Any] | None
) -> dict[str, object]:
    """What defines a fusion configuration's output: the model's behaviour, the settings
    and the calibration its scores pass through, as values (never row ids)."""
    identity = entry.identity
    scores = entry.behaviour or registry.behaviour(identity.name, identity.prompt_style)
    return {
        **scores,
        FUSION_KEY: {
            **settings.as_dict(),
            "calibration": None if calibration is None else dict(calibration),
        },
    }


def score_texts(
    files: FileDataset, purpose: str, scorer: Scorer, params: PolicyParams, guards: GuardSet = V1
) -> list[Text]:
    """Every text of the splits the run reads (train and val for a selection, test for
    a final run or a reproduction), scored once through the worker's pipeline, with its
    case, channel, order and labels. The reader hands the test split to a final run or a
    reproduction only."""
    texts: list[Text] = []
    for split in FUSION_SPLITS[purpose]:
        records = files.records(split, purpose=purpose, cases=True)
        rows = evaluate(records, scorer, params, guards)
        texts.extend(
            Text(
                key=row.id,
                case=record.case,
                split=split,
                channel=record.channel,
                order=record.order,
                label=record.expected,
                case_label=record.case_label,
                score=row.score,
                guard=row.guard,
            )
            for record, row in zip(records, rows, strict=True)
        )
    return texts


def block_of(
    purpose: str,
    texts: Sequence[Text],
    settings: Settings,
    calibration: Mapping[str, Any] | None,
    *,
    seed: int,
    run_id: uuid.UUID,
    selected_by: ExperimentRun | None,
) -> dict[str, object]:
    """The run's block: on val the choices, on test what its selection froze."""
    if purpose == RunPurpose.SELECTION:
        return selection_block(texts, settings, calibration, seed=seed, run_id=str(run_id))
    chosen = None if selected_by is None else selected_by.fusion
    if selected_by is None or chosen is None:
        msg = "a test fusion run follows a fusion selection run"
        raise InvalidInputError(msg)
    return frozen_block(
        texts, settings, calibration, chosen, seed=seed, selection_run_id=str(selected_by.pk)
    )


def summary_lines(block: Mapping[str, Any]) -> list[str]:
    """A fusion run's choices and, on test, its comparisons, one per line."""
    choices = block.get("choices", {})
    weighted, learned = choices.get("weighted", {}), choices.get("learned", {})
    weights = ", ".join(f"{k}={v:g}" for k, v in weighted.get("weights", {}).items())
    lines = [f"  scores: {block.get('score_kind')}", f"  weighted: {weights}"]
    if learned.get("status") == FITTED:
        lines.append(f"  learned: C={learned.get('C'):g}")
    else:
        lines.append(f"  learned: not run ({learned.get('reason')})")
    for figure in block.get("figures", []):
        if figure.get("pattern") == "all":
            lines.append(
                f"  {figure['method']} over every pattern: loss={figure['loss']} "
                f"review={figure['review']} of {figure['n']}"
            )
    for compared in block.get("comparisons", []):
        difference = compared["difference"]
        lines.append(
            f"  {compared['method']} - average: {difference['estimate']} "
            f"[{difference['low']}, {difference['high']}] {compared['verdict']}"
        )
    return lines


__all__ = [
    "behaviour_of",
    "block_of",
    "calibration_for",
    "check_data",
    "check_judged",
    "fusion_block_again",
    "score_texts",
    "summary_lines",
]

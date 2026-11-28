"""The checks of a policy version that read no row (ADR-0033, ADR-0035, slice 4.9): its
fusion and learned numbers, its readiness, and whether it holds the numbers of the run
it names. `catalog.services` calls them inside its writes and re-exports the public names.

A version names a run (`source_run_id`) the organization may read: a `threshold` or a
`fusion` run, for the model the version carries, in the prompt style the model scores
with. A threshold run must hold a choice of the version's threshold, band, costs and
score kind; the fusion fields are not part of its match. A fusion run must hold the
version's score kind, its band (threshold, review_low, review_high: what every method
decided with), `within_channel` `latest` and `review_on_conflict` true (the rules the
run decided by) and the numbers of the version's fusion, `weighted`'s weights or
`learned`'s numbers; its costs are the version's own, which the engine never reads.
Anything else is 422 `policy_run_mismatch` on the field that differs."""

from __future__ import annotations

import math
import uuid
from collections.abc import Mapping
from dataclasses import dataclass

from intentguard.catalog.models import WithinChannel
from intentguard.core.errors import FieldError, InvalidInputError
from intentguard.domain.costs import Costs, PolicyChoice, holds
from intentguard.domain.decisions import PolicyParams
from intentguard.domain.fusion import (
    DEFAULT_WEIGHT,
    FUSION_METHODS,
    LEARNED,
    WEIGHTED,
    expected_channels_problem,
    learned_from_config,
    learned_problem,
    same_learned,
    weights_problem,
)
from intentguard.domain.research import POLICY_SOURCE_KINDS, RunKind
from intentguard.domain.windows import cutoff_hours_problem, min_channels_problem
from intentguard.modelregistry.models import ModelVersion

LEARNED_FIELD = "config.learned"
TOLERANCE = 1e-9  # a number read back from JSON is the number written; this is slack
BAND_FIELDS = ("threshold", "review_low", "review_high")


@dataclass(frozen=True, slots=True)
class SourceRun:
    """What the catalogue reads of the run a policy version names (ADR-0033): plain
    values, as the experiments slice's reader hands them over."""

    id: uuid.UUID
    kind: str
    model_version_id: uuid.UUID | None
    prompt_style: str
    choices: tuple[PolicyChoice, ...]
    # A fusion run's (slice 4.9): the score its choices read, the weights `weighted`
    # chose, `learned`'s numbers when it fitted them, and the band and rules every method
    # decided with.
    score_kind: str = ""
    weights: Mapping[str, float] | None = None
    learned: Mapping[str, object] | None = None
    band: tuple[float, float, float] | None = None
    within_channel: str = ""
    review_on_conflict: bool | None = None


class PolicyRunMismatchError(InvalidInputError):
    code = "policy_run_mismatch"
    title = "The policy version's numbers are not its run's"


class LearnedConfigInvalidError(InvalidInputError):
    code = "learned_config_invalid"
    title = "The learned fusion's numbers cannot be used"


@dataclass(frozen=True, slots=True)
class FusionNumbers:
    """What a version says about fusing that a fusion run must hold (slice 4.9)."""

    fusion: str
    weights: Mapping[str, float]
    learned: object  # `config["learned"]` as given; `check_learned` has held it
    within_channel: str
    review_on_conflict: bool


def _close(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=0.0, abs_tol=TOLERANCE)


def check_source_run(
    run: SourceRun | None,
    *,
    model: ModelVersion | None,
    params: PolicyParams,
    costs: Costs,
    score_kind: str,
    fused: FusionNumbers,
) -> None:
    """Refuse (422 `policy_run_mismatch`) a version whose run the organization may not
    read (`run` None), is no threshold or fusion run, or did not choose for this model in
    the prompt style it scores with; a threshold run that holds no choice of this
    threshold, band, costs and score kind; and a fusion run the version does not follow
    (`_check_fusion_run`). One answer for a run that does not exist and another
    organization's."""
    if run is None or run.kind not in POLICY_SOURCE_KINDS:
        raise PolicyRunMismatchError(
            "Not a threshold run this organization may read",
            fields=[
                FieldError("source_run_id", "is not a threshold run this organization may read")
            ],
        )
    if model is None or run.model_version_id != model.pk:
        raise PolicyRunMismatchError(
            "The policy's model is not the run's",
            fields=[FieldError("model_version_id", "must be the model the run chose for")],
        )
    if run.prompt_style != (model.default_prompt_style or ""):
        raise PolicyRunMismatchError(
            "The run chose for another prompt style than the model scores with",
            fields=[FieldError("source_run_id", "chose for another prompt style")],
        )
    if run.kind == RunKind.FUSION:
        _check_fusion_run(run, params=params, score_kind=score_kind, fused=fused)
        return
    if not holds(run.choices, params, costs, score_kind):
        raise PolicyRunMismatchError(
            "The run holds no choice of this threshold, band, costs and score kind",
            fields=[
                FieldError(
                    "source_run_id",
                    "holds no choice of this threshold, band, costs and score kind",
                )
            ],
        )


def _check_decided_alike(run: SourceRun, *, params: PolicyParams, fused: FusionNumbers) -> None:
    """The version decides as the run's methods did: its band, `latest`, and conflicts
    sent to review."""
    mine = (params.threshold, params.review_low, params.review_high)
    differ = (
        list(BAND_FIELDS)
        if run.band is None
        else [n for n, a, b in zip(BAND_FIELDS, mine, run.band, strict=True) if not _close(a, b)]
    )
    if differ:
        raise PolicyRunMismatchError(
            "The band is not the one the run decided with",
            fields=[FieldError(name, "must be the run's band") for name in differ],
        )
    if fused.within_channel != run.within_channel:
        raise PolicyRunMismatchError(
            "The run read each channel's newest communication",
            fields=[FieldError("within_channel", "must be the run's: latest")],
        )
    if fused.review_on_conflict is not run.review_on_conflict:
        raise PolicyRunMismatchError(
            "The run sent conflicting channels to review",
            fields=[FieldError("review_on_conflict", "must be the run's: true")],
        )


def _check_fusion_run(
    run: SourceRun, *, params: PolicyParams, score_kind: str, fused: FusionNumbers
) -> None:
    """A version taken from a fusion run carries its score kind, decides as its methods
    did (`_check_decided_alike`), and carries the numbers of the fusion it names:
    `weighted`'s weights (on the run's channels; a channel the version does not name
    weighs 1) or `learned`'s numbers, as the run fitted them."""
    if score_kind != run.score_kind:
        raise PolicyRunMismatchError(
            "The run chose on other scores",
            fields=[FieldError("score_kind", "must be the score kind the run chose on")],
        )
    _check_decided_alike(run, params=params, fused=fused)
    if fused.fusion == WEIGHTED and run.weights is not None:
        if all(
            _close(float(fused.weights.get(channel, DEFAULT_WEIGHT)), float(weight))
            for channel, weight in run.weights.items()
        ):
            return
        raise PolicyRunMismatchError(
            "The weights are not the ones the run chose",
            fields=[FieldError("channel_weights", "must be the weights the run chose")],
        )
    if fused.fusion == LEARNED:
        mine, theirs = learned_from_config(fused.learned), learned_from_config(run.learned)
        if mine is not None and theirs is not None and same_learned(mine, theirs):
            return
        raise PolicyRunMismatchError(
            "The learned numbers are not the ones the run fitted",
            fields=[FieldError(LEARNED_FIELD, "must be the numbers the run fitted")],
        )
    raise PolicyRunMismatchError(
        "A fusion run chose weighted's weights and learned's numbers",
        fields=[FieldError("fusion", "weighted or learned, as the run chose")],
    )


def check_readiness(min_channels: int, cutoff_hours: int) -> None:
    """Refuse (422) a readiness outside 1 to 4 channels and 1 to 720 hours: a window
    waits for a channel that exists, and is decided within 30 days of its first
    communication."""
    if problem := min_channels_problem(min_channels):
        raise InvalidInputError(
            "The channels needed cannot be used", fields=[FieldError("min_channels", problem)]
        )
    if problem := cutoff_hours_problem(cutoff_hours):
        raise InvalidInputError(
            "The cutoff cannot be used", fields=[FieldError("cutoff_hours", problem)]
        )


def check_learned(fusion: str, config: Mapping[str, object]) -> None:
    """Refuse (422 `learned_config_invalid`) `learned` without its numbers, and numbers
    that `domain.fusion.learned_problem` does not accept under any fusion: a windowed
    campaign never meets a learned fusion it cannot apply."""
    if fusion != LEARNED and "learned" not in config:
        return
    problem = (
        learned_problem(config["learned"])
        if "learned" in config
        else "a learned fusion needs its numbers in config.learned"
    )
    if problem:
        raise LearnedConfigInvalidError(
            "The learned fusion's numbers cannot be used",
            fields=[FieldError(LEARNED_FIELD, problem)],
        )


def check_fusion(
    fusion: str, weights: dict[str, float], expected: list[str], within_channel: str
) -> None:
    """Refuse (422) a fusion the engine does not know, weights that are not each a known
    channel's finite number of 0 or more (not all 0), expected channels that are not
    known channels each named once, and a within-channel rule that is neither `latest`
    nor `mean`. `learned`'s numbers are `check_learned`'s."""
    if fusion not in FUSION_METHODS:
        raise InvalidInputError(
            "Unknown fusion", fields=[FieldError("fusion", "average, weighted or learned")]
        )
    if problem := weights_problem(weights):
        raise InvalidInputError(
            "The channel weights cannot be used", fields=[FieldError("channel_weights", problem)]
        )
    if problem := expected_channels_problem(expected):
        raise InvalidInputError(
            "The expected channels cannot be used",
            fields=[FieldError("expected_channels", problem)],
        )
    if within_channel not in WithinChannel.values:
        raise InvalidInputError(
            "Unknown within-channel rule", fields=[FieldError("within_channel", "latest or mean")]
        )

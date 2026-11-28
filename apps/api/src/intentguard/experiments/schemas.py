from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from ninja import Schema

from intentguard.catalog.schemas import CampaignBriefOut
from intentguard.modelregistry.schemas import (
    CalibrationMetricsOut,
    IntervalOut,
    LeftOutOut,
    ModelVersionBriefOut,
)


class DataVersionBriefOut(Schema):
    id: uuid.UUID
    dataset_name: str
    version: int
    content_sha256: str
    provisional: bool


class ExperimentRunOut(Schema):
    """A run's provenance and headline figures. The model and dataset labels are kept
    from Phase 1; `registered_model` and `data_version` are what they name."""

    id: uuid.UUID
    name: str
    kind: str
    purpose: str
    split: str
    is_project: bool  # the project's run, readable by every organization's researchers
    model_name: str
    model_version: str
    prompt_style: str
    registered_model: ModelVersionBriefOut | None
    dataset: str
    dataset_version: str
    data_version: DataVersionBriefOut | None
    data_sha256: str
    config_path: str
    config_sha256: str
    config_key: str
    commit: str
    dirty: bool | None
    seed: int | None
    duration_ms: int | None
    selected_by_id: uuid.UUID | None
    reproduced: bool | None
    n: int | None
    accuracy: float | None
    macro_f1: float | None
    # How many times the run's owner has read the test split of its dataset version
    # (final and reproduction runs): the looks a report counts beside a test number.
    test_looks: int
    created_at: datetime


class ExperimentRunPage(Schema):
    items: list[ExperimentRunOut]
    next_cursor: str | None


class RunRowOut(Schema):
    """One scored item: its key, labels and score. Never its text."""

    id: str
    scenario: str
    style: str = ""  # rows written before 4.0 have none
    expected: str
    predicted: str
    score: float
    guard: str | None


class CalibrationSettingsOut(Schema):
    folds: int  # the "after" figures are out of fold, from this many fits
    bins: int  # of the expected calibration error and the reliability table
    seed: int  # the folds' order and the bootstrap's


class RunCalibrationOut(Schema):
    """What a `calibrate` run fitted (ADR-0031): the numbers, the items fitted on and
    left out, and the figures before and after with the reliability tables."""

    method: str
    settings: CalibrationSettingsOut
    params: dict[str, Any]
    # What each label was fitted as: isotonic fits UNCERTAIN as 0.5; Platt leaves it out.
    targets: dict[str, float]
    n: int
    left_out: LeftOutOut
    metrics: CalibrationMetricsOut


class ThresholdSettingsOut(Schema):
    cost_ratios: list[float]  # C_FS : C_FC, with C_FC = 1
    review_costs: list[float]  # one three-way band per review cost
    objectives: list[str]  # `expected_loss`, `accuracy`


class CalibrationUsedOut(Schema):
    """The calibration a threshold run's scores passed through: its numbers."""

    method: str
    params: dict[str, Any]


class ThresholdCountsOut(Schema):
    items: int  # every item of the split
    stop_or_continue: int  # gold INTERESTED or DISENGAGED: the items the choices are judged on
    interested: int
    disengaged: int
    uncertain: int  # gold UNCERTAIN: counted in `uncertain.forced` only
    guard_decided: int  # stop-or-continue items a guard decided, the same under every policy


class ThresholdCandidatesOut(Schema):
    thresholds: int  # 0, 1 and the midpoints between neighbouring distinct model scores
    bands: int  # the (review_low, review_high) pairs of those


class CostsOut(Schema):
    false_stop: float
    false_continue: float
    review: float


class GuardDecidedOut(Schema):
    n: int
    false_stop: int
    false_continue: int
    review: int


class UncertainForcedOut(Schema):
    n: int  # gold-UNCERTAIN items of the split
    forced: int  # those the policy stopped or continued instead of sending to review
    review: int


class ThresholdFiguresOut(Schema):
    """A policy's figures over the stop-or-continue items: the normalized loss with its
    bootstrap interval, the counts, and the rates with Wilson intervals (null when no item
    has that gold label)."""

    n: int
    loss: IntervalOut
    false_stop: int
    false_continue: int
    review: int
    correct: int
    false_stop_rate: IntervalOut | None  # over the gold INTERESTED items
    false_continue_rate: IntervalOut | None  # over the gold DISENGAGED items
    review_rate: IntervalOut | None
    accuracy: IntervalOut | None
    guard_decided: GuardDecidedOut
    uncertain: UncertainForcedOut


class ThresholdChoiceOut(Schema):
    """One chosen policy: `two_way` (review_low = threshold = review_high), `three_way` (a
    band; its threshold is review_high) or `analytic` (C_FC / (C_FS + C_FC) on calibrated
    scores, a comparison only), for one cost ratio and review cost, by one objective
    (null for the analytic row). On test its values are the selection's, frozen."""

    policy: str
    cost_ratio: float
    costs: CostsOut
    objective: str | None
    threshold: float
    review_low: float
    review_high: float
    tied: int | None  # on val: candidates as good on the objective, itself included
    figures: ThresholdFiguresOut


class ThresholdComparisonOut(Schema):
    """On test: the loss of the policy `chosen_by` chose minus that of the accuracy-chosen
    policy of the same kind and costs, item by item, with a bootstrap interval, and the
    verdict (`supported`: lower and the interval excludes zero; `not_supported`: higher
    and it excludes zero; `inconclusive` otherwise)."""

    policy: str
    cost_ratio: float
    review_cost: float
    chosen_by: str  # `expected_loss` or `analytic`
    against: str  # `accuracy`
    difference: IntervalOut
    verdict: str


class RunThresholdOut(Schema):
    """A `threshold` run's block (ADR-0033): on val (`stage` `selection`) each threshold
    and band chosen by cost ratio and objective from the rows of `source_run_id`; on test
    (`stage` `test`) what those frozen choices did, and the comparisons."""

    stage: str
    settings: ThresholdSettingsOut
    seed: int
    resamples: int
    score_kind: str  # `calibrated` or `raw`: the score the choices read
    calibration: CalibrationUsedOut | None
    source_run_id: uuid.UUID | None
    # The source's configuration key as checked when the selection was recorded (this
    # build's `eval` key for the model then); null on test.
    source_config_key: str | None
    counts: ThresholdCountsOut
    candidates: ThresholdCandidatesOut | None
    choices: list[ThresholdChoiceOut]
    comparisons: list[ThresholdComparisonOut]


class FusionSettingsOut(Schema):
    cost_ratio: float  # C_FS : C_FC, with C_FC = 1
    review_cost: float
    band: dict[str, float]  # threshold, review_low, review_high: every method's band
    # The rules every method decided by, which a policy filled from the run carries.
    within_channel: str  # `latest`
    review_on_conflict: bool  # true
    channels: list[str]  # call, email, form
    patterns: list[str]  # the seven non-empty subsets, `call+email` and so on
    weight_grid: list[float]  # `weighted`'s values per channel
    regularization: list[float]  # `learned`'s C values


class FusionTextOut(Schema):
    """One text a fusion run scored: its key, case, channel, order and labels, the
    model's raw score and the guard that decided it. Never its text."""

    key: str
    case: str
    split: str
    channel: str
    order: int
    label: str  # the text's own label; blank where the version has none
    case_label: str
    score: float
    guard: str | None


class FusionRowOut(Schema):
    """What one method decided on one case under one pattern of its channels."""

    case: str
    pattern: str
    method: str  # `average`, `weighted` or `learned`
    case_label: str
    score: float | None  # the fused score the band read; null when no input counted
    aggregate: float  # the same on the raw scale (ADR-0031)
    rule: str  # `opt_out`, `no_valid_input`, `conflict`, `calibration_missing` or `band`
    outcome: str  # `stop`, `continue` or `review`
    right: bool  # the action the case's label calls for


class FusionFiguresOut(Schema):
    """A method's figures over one pattern (`all`: every pattern): the action accuracy
    with its interval, the normalized loss over the stop-or-continue rows (null when there
    is none), the counts, and the UNCERTAIN cases forced. The loss and the verdicts never
    see an UNCERTAIN case: read the accuracy and `uncertain.forced` beside them."""

    method: str
    pattern: str
    n: int  # rows: a case under a pattern each
    cases: int
    stop_or_continue: int
    loss: float | None
    # `wilson` over a pattern's cases (one row each); `case_bootstrap` over every pattern
    # (`all`): a percentile bootstrap over cases, a case's rows drawn together, whose `n`
    # is the cases.
    interval: str
    accuracy: IntervalOut | None
    false_stop: int
    false_continue: int
    review: int
    uncertain: UncertainForcedOut


class FusionWeightedOut(Schema):
    weights: dict[str, float]  # per channel, from the grid: what a policy may carry
    loss: float  # its val loss over every pattern
    tied: int  # grid points as good, itself included
    candidates: int
    selected_by: str  # `expected_loss`


class FusionCandidateOut(Schema):
    C: float
    status: str  # `fitted` or `refused`
    # Its numbers as a policy stores them, when fitted; an import accepts them within 3e-6
    # of its own refit and computes the rest from them.
    learned: dict[str, Any] | None = None
    loss: float | None = None
    reason: str = ""


class FusionLearnedOut(Schema):
    """`learned`'s choice: `fitted`, with the C chosen and its numbers as a policy stores
    them (copy `learned` into a version's `config.learned`), or `not_run` with its
    reason."""

    status: str
    C: float | None = None
    learned: dict[str, Any] | None = None
    loss: float | None = None
    # The train rows fitted on, by case label: a case under a pattern that reaches rule 4
    # (no opt-out, an input that counts, no conflict).
    fit_rows: dict[str, int]
    reason: str = ""
    candidates: list[FusionCandidateOut]
    selected_by: str = ""


class FusionChoicesOut(Schema):
    weighted: FusionWeightedOut
    learned: FusionLearnedOut


class FusionComparisonOut(Schema):
    """On test: `method`'s loss minus `average`'s, over the stop-or-continue cases'
    patterns, with a percentile bootstrap over cases, and the verdict."""

    method: str
    against: str
    cases: int
    difference: IntervalOut
    verdict: str  # `supported`, `not_supported` or `inconclusive`


class RunFusionOut(Schema):
    """A `fusion` run's block (slice 4.9): on val (`stage` `selection`) the weights and
    learned numbers chosen, with the figures and rows on val; on test (`stage` `test`)
    what those frozen choices did, and the comparisons with `average`."""

    stage: str
    settings: FusionSettingsOut
    costs: CostsOut
    seed: int
    resamples: int
    score_kind: str
    calibration: CalibrationUsedOut | None
    counts: dict[str, Any]
    texts: list[FusionTextOut]
    choices: FusionChoicesOut
    figures: list[FusionFiguresOut]
    rows: list[FusionRowOut]
    comparisons: list[FusionComparisonOut]
    selection_run_id: uuid.UUID | None


class ExperimentRunDetailOut(ExperimentRunOut):
    params: dict[str, Any]
    metrics: dict[str, Any]
    rows: list[RunRowOut]
    config: dict[str, Any]
    environment: dict[str, Any]
    artifacts: dict[str, Any]
    # A `calibrate` run's calibration, also under `metrics.calibration`; null otherwise.
    calibration: RunCalibrationOut | None
    # A `threshold` run's thresholds, also under `metrics.threshold`; null otherwise.
    threshold: RunThresholdOut | None
    # A `fusion` run's block, also under `metrics.fusion`; null otherwise (slice 4.9).
    fusion: RunFusionOut | None


# ---- the comparison of a shadowed model (ADR-0032) --------------------------------------


class RateOut(Schema):
    """`count` of `n`, with its 95% Wilson interval; null figures when `n` is 0."""

    count: int
    n: int
    estimate: float | None
    low: float | None
    high: float | None


class ConfusionCellOut(Schema):
    active: str  # the label the active model's assessment gave
    candidate: str  # the label the shadowed model gave
    count: int


class DecisionChangeOut(Schema):
    """Communications whose decision would move from `before` (what the active model's
    assessment decided) to `after` (what the shadowed model's would decide under the
    same policy): `continue`, `stop` or `review`."""

    before: str
    after: str
    count: int


class AgainstPeopleOut(Schema):
    """Each model's accuracy where a person of `source` labelled the call (`annotation`:
    two people, blind; `review` and `override`: a reviewer who saw the active model's
    score, on a call it sent to review or decided), over model-judged calls, on the same
    `n` calls, and the exact McNemar test: `b` calls the active model got right and the
    shadowed one wrong, `c` the reverse."""

    source: str
    n: int
    active: RateOut
    candidate: RateOut
    b: int
    c: int
    p_value: float


class BreakdownOut(Schema):
    key: str  # the scenario or style an annotation tagged the calls with
    guard_decided: int  # of them, those a guard decided: left out of the figures below
    agreement: RateOut
    people: AgainstPeopleOut  # the annotators' labels (`source` `annotation`)


class ActiveModelOut(Schema):
    """A model that decided some of the calls in scope, in one prompt style."""

    model: ModelVersionBriefOut
    prompt_style: str
    scored: int
    shadowed: int


class ComparisonOut(Schema):
    """The shadowed model beside the active ones over a campaign's calls decided in
    [`start`, `end`). A call the shadowed model decided itself in that style is left out
    (`self_scored`); a call a guard decided counts in `coverage` and the replay but not
    in `agreement`, the `confusion` or `against_people` (`guard_decided`). Counts per
    call; intervals from the counts."""

    model: ModelVersionBriefOut
    campaign: CampaignBriefOut
    prompt_style: str
    active_model: ModelVersionBriefOut | None  # `active_model_id`, or null: every model
    start: datetime
    end: datetime
    scored: int  # the campaign's calls decided in the period by another model or style
    self_scored: int  # those the shadowed model decided itself in that style
    active_models: list[ActiveModelOut]  # who decided the scored calls, most first
    coverage: RateOut  # those the model shadowed, of `scored`
    guard_decided: int  # shadowed calls a guard decided (they always agree)
    agreement: RateOut  # equal labels, of the model-judged shadowed calls
    confusion: list[ConfusionCellOut]  # every pair of labels, active by shadowed
    replayed: int  # shadowed calls whose one engine decision was replayed
    # The campaign decides over windows (ADR-0035): its fused decisions are never
    # replayed, so `replayed`, `unchanged` and `changes` count only its per-communication
    # decisions (those before it fused), and may be 0 while `coverage` is not.
    fused_not_replayed: bool
    unchanged: int
    changes: list[DecisionChangeOut]  # every transition, continue to stop first
    against_people: list[AgainstPeopleOut]  # annotation, review, override
    by_scenario: list[BreakdownOut]
    by_style: list[BreakdownOut]


class DisagreementOut(Schema):
    """One communication the two models labelled apart: ids, labels and scores, never
    its text. `*_score` is the raw model score; `*_score_used` the one the label (and
    the decision) read."""

    id: uuid.UUID  # the shadow assessment
    communication_id: uuid.UUID
    created_at: datetime
    active_model_version_id: uuid.UUID  # the model that decided the call
    active_label: str
    active_score: float
    active_score_used: float
    candidate_label: str
    candidate_score: float
    candidate_score_used: float
    candidate_guard: str


class DisagreementPage(Schema):
    items: list[DisagreementOut]
    next_cursor: str | None


class HypothesisRunOut(Schema):
    """A run a hypothesis' figure comes from: its page is `/experiments/runs/<id>`."""

    id: uuid.UUID
    purpose: str  # final, reproduction or selection
    model: str
    commit: str


class HypothesisResultOut(Schema):
    """One verdict as the protocol reads it, with its primary figure and 95% interval
    from `n` items (cases, for H3). `key` is the row of the thesis-number index."""

    key: str
    label: str
    verdict: str  # supported, not supported or inconclusive
    estimate: float
    low: float
    high: float
    n: int
    runs: list[HypothesisRunOut]


class HypothesisAnalysisOut(Schema):
    """The verdicts on one dataset version: the tally, and `verdict` when all agree
    (`mixed` when they do not). A provisional version's verdicts say provisional."""

    dataset: str
    dataset_version: str
    provisional: bool
    verdict: str
    supported: int
    not_supported: int
    inconclusive: int
    results: list[HypothesisResultOut]


class HypothesisOut(Schema):
    id: str
    title: str
    question: str
    metric: str  # what each result's estimate and interval are of
    protocol: str  # the protocol file under experiments/, committed before the runs
    analyses: list[HypothesisAnalysisOut]


class HypothesesOut(Schema):
    items: list[HypothesisOut]

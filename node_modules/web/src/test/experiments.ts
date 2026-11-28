import type {
  ExperimentRunDetailOut,
  ExperimentRunOut,
  FusionComparisonOut,
  FusionFiguresOut,
  HypothesisAnalysisOut,
  HypothesisOut,
  HypothesisResultOut,
  IntervalOut,
  RunCalibrationOut,
  RunFusionOut,
  RunThresholdOut,
  ThresholdChoiceOut,
  ThresholdComparisonOut,
  ThresholdFiguresOut,
} from "@intentguard/api-client";
import { calibrationMetrics, evaluationRun } from "@/test/models";

/*
 * Fixtures for the experiments screens (ADR-0028, ADR-0031): a run as the
 * list shows it, a run's page with its figures and rows, a calibrate run
 * and a train run the probe refused.
 */

export const COMMIT = "894cee9d9c4df1d500d565cbac029b62cc6a6e3c";
export const DATA_SHA =
  "21ef0959be863d37817ca202c9ca6f4fb796e1ade36e92716a23ff2f05e991be";
export const CONFIG_SHA =
  "e64c15be7b48c18b093a83b1ba0ab30f54705e7d841c2d9c3e6a31a3f2ffc7a0";

/** A project run of the parity config on the frozen benchmark's val split. */
export function listedRun(
  fields: Partial<ExperimentRunOut> = {},
): ExperimentRunOut {
  return evaluationRun({
    id: "r2",
    name: "phase1-parity",
    model_name: "baseline",
    model_version: "1.0",
    registered_model: {
      id: "m1",
      name: "baseline",
      version: "1.0",
      kind: "baseline",
    },
    data_version: {
      id: "dv1",
      dataset_name: "wts-synthetic",
      version: 1,
      content_sha256: DATA_SHA,
      provisional: false,
    },
    data_sha256: DATA_SHA,
    config_path: "experiments/benchmark/phase1-parity.toml",
    config_sha256: CONFIG_SHA,
    config_key: "0c95".repeat(16),
    commit: COMMIT,
    dirty: false,
    duration_ms: 2249,
    is_project: true,
    n: 17,
    accuracy: 0.824,
    macro_f1: 0.798,
    ...fields,
  });
}

/** The figures `scoring.benchmark.metrics` records for 3 items. */
function metricsOf(): Record<string, unknown> {
  return {
    n: 3,
    accuracy: 0.667,
    macro_f1: 0.556,
    false_stop: 0,
    false_continue: 1,
    false_stop_rate: 0,
    false_continue_rate: 0.5,
    review_rate: 0.333,
    confusion_matrix: {
      labels: ["INTERESTED", "UNCERTAIN", "DISENGAGED"],
      rows_true_cols_pred: [
        [1, 0, 0],
        [0, 0, 0],
        [1, 0, 1],
      ],
    },
    by_scenario: { clear_interest: 1, explicit_rejection: 0.5 },
    by_style: {},
    intervals: {
      accuracy: {
        estimate: 0.667,
        low: 0.208,
        high: 0.939,
        n: 3,
        method: "wilson",
        confidence: 0.95,
      },
      macro_f1: {
        estimate: 0.556,
        low: 0.2,
        high: 1,
        n: 3,
        method: "percentile_bootstrap",
        confidence: 0.95,
      },
    },
  };
}

/** The run's page: three items scored, one wrong; never a text. */
export function runDetail(
  fields: Partial<ExperimentRunDetailOut> = {},
): ExperimentRunDetailOut {
  return {
    ...listedRun({ n: 3, accuracy: 0.667, macro_f1: 0.556 }),
    params: { threshold: 0.5, review_low: 0.4, review_high: 0.6 },
    metrics: metricsOf(),
    rows: [
      {
        id: "wts-001",
        scenario: "clear_interest",
        style: "",
        expected: "INTERESTED",
        predicted: "INTERESTED",
        score: 0.91,
        guard: null,
      },
      {
        id: "wts-009",
        scenario: "explicit_rejection",
        style: "",
        expected: "DISENGAGED",
        predicted: "DISENGAGED",
        score: 0.02,
        guard: "opt_out",
      },
      {
        id: "wts-010",
        scenario: "explicit_rejection",
        style: "",
        expected: "DISENGAGED",
        predicted: "INTERESTED",
        score: 0.71,
        guard: null,
      },
    ],
    config: { name: "phase1-parity", kind: "eval" },
    environment: {
      code_fingerprint: {
        "apps/api/src/intentguard/scoring": "a319e52f",
        "apps/api/src/intentguard/domain": "2671df8c",
      },
      python: "3.14.7",
    },
    artifacts: {},
    calibration: null,
    threshold: null,
    fusion: null,
    ...fields,
  };
}

/** A calibrate run's calibration block, as `calibration_block` records it. */
export function runCalibration(
  fields: Partial<RunCalibrationOut> = {},
): RunCalibrationOut {
  return {
    method: "platt",
    settings: { folds: 5, bins: 10, seed: 0 },
    params: { a: 4.2, b: -2.1 },
    n: 9,
    left_out: { guard: 6, uncertain: 7 },
    targets: { INTERESTED: 1, DISENGAGED: 0 },
    metrics: calibrationMetrics(),
    ...fields,
  };
}

/** A train run the probe refused: no rows, its metrics the probe's alone. */
export function notRunDetail(
  fields: Partial<ExperimentRunDetailOut> = {},
): ExperimentRunDetailOut {
  return runDetail({
    id: "r-not-run",
    name: "h1-setfit-multilingual-i40",
    kind: "train",
    n: null,
    accuracy: null,
    macro_f1: null,
    registered_model: null,
    model_name: "wts-setfit-multi",
    model_version: "i40-s0",
    metrics: {
      not_run: {
        steps: 20,
        seconds_per_step: 4.1,
        planned_steps: 2400,
        predicted_seconds: 9840,
        limit_seconds: 1800,
      },
    },
    rows: [],
    artifacts: {
      training: {
        rung: "setfit",
        family: "onnx_classifier",
        seed: 0,
        items: 72,
      },
    },
    ...fields,
  });
}

/** A page of runs as `experiment_runs_list` answers it. */
export function runPage(
  items: readonly ExperimentRunOut[],
  next: string | null = null,
) {
  return { success: true, data: { items, next_cursor: next } };
}

/** An interval as `scoring.stats` records it. */
export function interval(
  estimate: number,
  low: number,
  high: number,
  method = "wilson",
  n = 8,
): IntervalOut {
  return { estimate, low, high, n, method, confidence: 0.95 };
}

/** A choice's figures over 8 stop-or-continue items (3 Interested, 5 Disengaged). */
export function thresholdFigures(
  fields: Partial<ThresholdFiguresOut> = {},
): ThresholdFiguresOut {
  return {
    n: 8,
    loss: interval(0.125, 0, 0.375, "percentile_bootstrap"),
    false_stop: 0,
    false_continue: 1,
    review: 0,
    correct: 7,
    false_stop_rate: interval(0, 0, 0.562, "wilson", 3),
    false_continue_rate: interval(0.2, 0.036, 0.624, "wilson", 5),
    review_rate: interval(0, 0, 0.324),
    accuracy: interval(0.875, 0.529, 0.978),
    guard_decided: { n: 2, false_stop: 0, false_continue: 0, review: 0 },
    uncertain: { n: 9, forced: 9, review: 0 },
    ...fields,
  };
}

/** One chosen policy: by default the two-way threshold chosen by expected loss at 1 : 1. */
export function thresholdChoice(
  fields: Partial<ThresholdChoiceOut> = {},
): ThresholdChoiceOut {
  return {
    policy: "two_way",
    cost_ratio: 1,
    costs: { false_stop: 1, false_continue: 1, review: 0 },
    objective: "expected_loss",
    threshold: 0.4245,
    review_low: 0.4245,
    review_high: 0.4245,
    tied: 1,
    figures: thresholdFigures(),
    ...fields,
  };
}

/** The choices a selection at 1 : 1 and 5 : 1, with a 0.1 review cost, records on calibrated scores. */
function selectionChoices(): ThresholdChoiceOut[] {
  return [
    thresholdChoice({ tied: 3 }),
    thresholdChoice({ objective: "accuracy", tied: 3 }),
    thresholdChoice({
      policy: "three_way",
      costs: { false_stop: 1, false_continue: 1, review: 0.1 },
      review_low: 0.35,
      review_high: 0.6,
      threshold: 0.6,
      figures: thresholdFigures({
        loss: interval(0.05, 0, 0.15, "percentile_bootstrap"),
        false_continue: 0,
        review: 4,
        review_rate: interval(0.5, 0.215, 0.785),
        uncertain: { n: 9, forced: 2, review: 7 },
      }),
    }),
    thresholdChoice({
      policy: "three_way",
      costs: { false_stop: 1, false_continue: 1, review: 0.1 },
      objective: "accuracy",
      review_low: 0.4,
      review_high: 0.6,
      threshold: 0.6,
    }),
    thresholdChoice({
      policy: "analytic",
      objective: null,
      threshold: 0.5,
      review_low: 0.5,
      review_high: 0.5,
      tied: null,
    }),
    thresholdChoice({
      cost_ratio: 5,
      costs: { false_stop: 5, false_continue: 1, review: 0 },
      threshold: 0.3,
      review_low: 0.3,
      review_high: 0.3,
      figures: thresholdFigures({
        loss: interval(0.625, 0, 1.875, "percentile_bootstrap"),
      }),
    }),
    thresholdChoice({
      cost_ratio: 5,
      costs: { false_stop: 5, false_continue: 1, review: 0 },
      objective: "accuracy",
      threshold: 0.5,
      review_low: 0.5,
      review_high: 0.5,
      figures: thresholdFigures({
        loss: interval(0.75, 0, 1.25, "percentile_bootstrap"),
        false_stop: 1,
        false_stop_rate: interval(0.333, 0.061, 0.792, "wilson", 3),
      }),
    }),
    thresholdChoice({
      policy: "analytic",
      cost_ratio: 5,
      costs: { false_stop: 5, false_continue: 1, review: 0 },
      objective: null,
      threshold: 0.166667,
      review_low: 0.166667,
      review_high: 0.166667,
      tied: null,
    }),
  ];
}

/** A selection run's block (stage `selection`): chosen on the rows of the val run `r-source`. */
export function runThreshold(
  fields: Partial<RunThresholdOut> = {},
): RunThresholdOut {
  return {
    stage: "selection",
    settings: {
      cost_ratios: [1, 5],
      review_costs: [0.1],
      objectives: ["expected_loss", "accuracy"],
    },
    seed: 3,
    resamples: 1000,
    score_kind: "calibrated",
    calibration: { method: "platt", params: { a: 4.2, b: -2.1 } },
    source_run_id: "r-source-0001",
    // The source val run's eval key as this build computes it (null on test).
    source_config_key: "k".repeat(64),
    counts: {
      items: 17,
      stop_or_continue: 8,
      interested: 3,
      disengaged: 5,
      uncertain: 9,
      guard_decided: 2,
    },
    candidates: { thresholds: 7, bands: 28 },
    choices: selectionChoices(),
    comparisons: [],
    ...fields,
  };
}

/** A test run's comparison: the loss-chosen two-way policy at 5 : 1 against the accuracy one. */
export function thresholdComparison(
  fields: Partial<ThresholdComparisonOut> = {},
): ThresholdComparisonOut {
  return {
    policy: "two_way",
    cost_ratio: 5,
    review_cost: 0,
    chosen_by: "expected_loss",
    against: "accuracy",
    difference: interval(-0.125, -0.5, 0.25, "percentile_bootstrap"),
    verdict: "inconclusive",
    ...fields,
  };
}

/** A `threshold` run of the organization's model `m3` on val: the policy form fills from it. */
export function thresholdRunDetail(
  fields: Partial<ExperimentRunDetailOut> = {},
): ExperimentRunDetailOut {
  return runDetail({
    id: "r-threshold-0001",
    name: "h2-acme",
    kind: "threshold",
    model_name: "acme-tfidf",
    model_version: "v2",
    registered_model: {
      id: "m3",
      name: "acme-tfidf",
      version: "v2",
      kind: "linear",
    },
    is_project: false,
    threshold: runThreshold(),
    ...fields,
  });
}

/**
 * A learned fusion's numbers as a fusion run fits them and a policy version
 * stores them under `config.learned` (key `schema`, never `schema_version`).
 */
export const LEARNED_BLOCK = {
  schema: 1,
  channels: ["call", "email", "form"],
  intercept: -1.25,
  score: { call: 2.5, email: 1.75, form: 0.5 },
  presence: { call: 0.1, email: -0.2, form: 0.05 },
  fitted_by: "r-fusion-0001",
} as const;

/** A copy of the learned block a test may hand to a payload. */
export function learnedBlock(): Record<string, unknown> {
  return JSON.parse(JSON.stringify(LEARNED_BLOCK));
}

/** One method's figures over one pattern: 4 cases, 3 stop-or-continue, 3 right. */
export function fusionFigures(
  fields: Partial<FusionFiguresOut> = {},
): FusionFiguresOut {
  return {
    method: "average",
    pattern: "all",
    n: 4,
    cases: 4,
    stop_or_continue: 3,
    loss: 0.3333,
    accuracy: interval(0.75, 0.301, 0.954, "wilson", 4),
    interval: "wilson",
    false_stop: 0,
    false_continue: 1,
    review: 0,
    uncertain: { n: 1, forced: 1, review: 0 },
    ...fields,
  };
}

const FUSION_PATTERNS = [
  "call",
  "email",
  "form",
  "call+email",
  "call+form",
  "email+form",
  "call+email+form",
];

/**
 * Each method's figures over every pattern (`all` first, as the run records
 * them), then pattern by pattern; `methods` names the methods decided.
 */
export function fusionFiguresOf(
  methods: readonly string[] = ["average", "weighted", "learned"],
): FusionFiguresOut[] {
  return methods.flatMap((method, m) =>
    ["all", ...FUSION_PATTERNS].map((pattern, p) =>
      fusionFigures({
        method,
        pattern,
        // Every pattern's row holds each case's seven rows; its interval is over cases.
        cases: 4,
        interval: pattern === "all" ? "case_bootstrap" : "wilson",
        loss:
          pattern === "form"
            ? null
            : Number((0.1 * (m + 1) + 0.01 * p).toFixed(4)),
        stop_or_continue: pattern === "form" ? 0 : 3,
        accuracy: interval(
          0.5 + 0.05 * m,
          0.15 + 0.01 * p,
          0.85,
          // Over every pattern a percentile bootstrap over the 4 cases.
          pattern === "all" ? "percentile_bootstrap" : "wilson",
          4,
        ),
        n: pattern === "all" ? 28 : 4,
      }),
    ),
  );
}

/** A fusion selection's block (stage `selection`): weights chosen and learned fitted on val. */
export function runFusion(fields: Partial<RunFusionOut> = {}): RunFusionOut {
  return {
    stage: "selection",
    settings: {
      cost_ratio: 5,
      review_cost: 0.2,
      band: { threshold: 0.5, review_low: 0.4, review_high: 0.6 },
      channels: ["call", "email", "form"],
      patterns: FUSION_PATTERNS,
      weight_grid: [0, 0.5, 1, 2],
      regularization: [0.01, 0.1, 1, 10, 100],
      // How every method read a window: each channel's newest, conflicts to review.
      within_channel: "latest",
      review_on_conflict: true,
    },
    costs: { false_stop: 5, false_continue: 1, review: 0.2 },
    seed: 20261123,
    resamples: 10000,
    score_kind: "calibrated",
    calibration: { method: "platt", params: { a: 4.2, b: -2.1 } },
    counts: {
      train: {
        cases: 20,
        texts: 60,
        case_label: { DISENGAGED: 7, INTERESTED: 7, UNCERTAIN: 6 },
      },
      val: {
        cases: 16,
        texts: 48,
        case_label: { DISENGAGED: 5, INTERESTED: 5, UNCERTAIN: 6 },
      },
    },
    texts: [
      {
        key: "wtsm-001-call",
        case: "wtsm-001",
        split: "val",
        channel: "call",
        order: 1,
        label: "INTERESTED",
        case_label: "INTERESTED",
        score: 0.91,
        guard: null,
      },
    ],
    choices: {
      weighted: {
        weights: { call: 2, email: 0.5, form: 1 },
        loss: 0.2143,
        tied: 3,
        candidates: 63,
        selected_by: "expected_loss",
      },
      learned: {
        status: "fitted",
        C: 1,
        learned: learnedBlock(),
        loss: 0.1875,
        // The train rows that reach rule 4, by case label.
        fit_rows: { DISENGAGED: 18, INTERESTED: 12 },
        reason: "",
        selected_by: "expected_loss",
        candidates: [
          { C: 0.01, status: "fitted", loss: 0.25, reason: "" },
          { C: 1, status: "fitted", loss: 0.1875, reason: "" },
          { C: 100, status: "refused", loss: null, reason: "no fit converged" },
        ],
      },
    },
    figures: fusionFiguresOf(),
    rows: [
      {
        case: "wtsm-001",
        pattern: "call",
        method: "average",
        case_label: "INTERESTED",
        score: 0.91,
        aggregate: 0.91,
        rule: "band",
        outcome: "continue",
        right: true,
      },
    ],
    comparisons: [],
    selection_run_id: null,
    ...fields,
  };
}

/** A test run's comparison: `method` minus average over 16 cases. */
export function fusionComparison(
  fields: Partial<FusionComparisonOut> = {},
): FusionComparisonOut {
  return {
    method: "weighted",
    against: "average",
    cases: 16,
    difference: interval(-0.0625, -0.1875, 0.0625, "percentile_bootstrap", 16),
    verdict: "inconclusive",
    ...fields,
  };
}

/** A fusion test block: the selection's choices frozen, and both comparisons. */
export function fusionTestBlock(
  fields: Partial<RunFusionOut> = {},
): RunFusionOut {
  return runFusion({
    stage: "test",
    counts: {
      test: {
        cases: 24,
        texts: 72,
        case_label: { DISENGAGED: 8, INTERESTED: 8, UNCERTAIN: 8 },
      },
    },
    comparisons: [
      fusionComparison(),
      fusionComparison({
        method: "learned",
        difference: interval(0.125, 0.0625, 0.25, "percentile_bootstrap", 16),
        verdict: "not_supported",
      }),
    ],
    selection_run_id: "r-fusion-0001",
    ...fields,
  });
}

/**
 * A `fusion` selection run of the organization's model `m3`: no item rows,
 * its metrics the block alone; the policy form fills from it.
 */
export function fusionRunDetail(
  fields: Partial<ExperimentRunDetailOut> = {},
): ExperimentRunDetailOut {
  const block = fields.fusion ?? runFusion();
  return runDetail({
    id: "r-fusion-0001",
    name: "h3-acme",
    kind: "fusion",
    n: null,
    accuracy: null,
    macro_f1: null,
    model_name: "acme-tfidf",
    model_version: "v2",
    registered_model: {
      id: "m3",
      name: "acme-tfidf",
      version: "v2",
      kind: "linear",
    },
    data_version: {
      id: "dv9",
      dataset_name: "wts-multichannel",
      version: 0,
      content_sha256: DATA_SHA,
      provisional: true,
    },
    is_project: false,
    metrics: { fusion: block },
    rows: [],
    fusion: block,
    ...fields,
  });
}

/** One verdict of a hypothesis' summary: H1's SetFit against `baseline` on a calls set. */
export function hypothesisResult(
  fields: Partial<HypothesisResultOut> = {},
): HypothesisResultOut {
  return {
    key: "h1.wts-calls.setfit_vs_baseline.macro_f1_difference",
    label: "SetFit against baseline",
    verdict: "supported",
    estimate: 0.363,
    low: 0.26,
    high: 0.475,
    n: 96,
    runs: [
      {
        id: "run-setfit",
        purpose: "final",
        model: "h1-calls-setfit",
        commit: COMMIT,
      },
      {
        id: "run-baseline",
        purpose: "final",
        model: "baseline",
        commit: COMMIT,
      },
    ],
    ...fields,
  };
}

/** The verdicts on one dataset version, with the tally its results give. */
export function hypothesisAnalysis(
  fields: Partial<HypothesisAnalysisOut> = {},
): HypothesisAnalysisOut {
  return {
    dataset: "wts-calls",
    dataset_version: "0",
    provisional: true,
    verdict: "supported",
    supported: 1,
    not_supported: 0,
    inconclusive: 0,
    results: [hypothesisResult()],
    ...fields,
  };
}

export function hypothesis(fields: Partial<HypothesisOut> = {}): HypothesisOut {
  return {
    id: "H1",
    title: "A trained model against the baseline and zero-shot",
    question:
      "Does a small encoder tuned with the SetFit method on labelled calls classify the customer's intent better than the baseline?",
    metric: "Macro F1, SetFit minus the other model (paired bootstrap)",
    protocol: "experiments/h1/README.md",
    analyses: [
      hypothesisAnalysis({
        dataset: "wts-synthetic",
        dataset_version: "1",
        provisional: false,
        verdict: "inconclusive",
        supported: 0,
        inconclusive: 1,
        results: [
          hypothesisResult({
            key: "h1.wts-synthetic.setfit_vs_baseline.macro_f1_difference",
            verdict: "inconclusive",
            estimate: 0.102,
            low: -0.192,
            high: 0.376,
            n: 23,
          }),
        ],
      }),
      hypothesisAnalysis(),
    ],
    ...fields,
  };
}

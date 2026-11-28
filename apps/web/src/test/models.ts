import type {
  CalibrationMetricsOut,
  CalibrationOut,
  CampaignOut,
  ExperimentRunOut,
  ModelPromotionOut,
  ModelVersionDetailOut,
  ModelVersionOut,
} from "@intentguard/api-client";

/*
 * Fixtures for the model registry's screens (ADR-0030): the built-in
 * default, the organization's candidate as `seed_demo --candidate`
 * registers it, the run that evaluated it, and its promotions.
 */

export const CHECKSUM =
  "be7258491c6f03a27b7404c148645372ad3119c995183a6e24b204e4a13f744a";

export function modelVersion(
  fields: Partial<ModelVersionOut> = {},
): ModelVersionOut {
  return {
    id: "m1",
    name: "baseline",
    version: "1.0",
    kind: "baseline",
    label: "Baseline (TF-IDF)",
    description: "",
    prompt_styles: [],
    default_prompt_style: "",
    status: "active",
    is_default: true,
    created_at: "2026-10-30T10:00:00Z",
    family: "baseline",
    owned: false,
    artifact_sha256: "",
    calibrated: false,
    ...fields,
  };
}

/** The organization's candidate, with its bundle, configuration and val metrics. */
export function candidate(
  fields: Partial<ModelVersionDetailOut> = {},
): ModelVersionDetailOut {
  return {
    ...modelVersion({
      id: "m9",
      name: "demo-tfidf",
      version: "wts-train-1",
      kind: "linear",
      label: "Demo TF-IDF (benchmark train split)",
      description: "A demo candidate.",
      status: "candidate",
      is_default: false,
      family: "tfidf",
      owned: true,
      artifact_sha256: CHECKSUM,
    }),
    updated_at: "2026-11-22T10:00:00Z",
    artifact_size: 6144,
    base_model: "",
    config: { dataset: "wts-synthetic", items: 22, split: "train" },
    metrics: {
      run_id: "r1",
      dataset: "wts-synthetic",
      dataset_version: "1",
      split: "val",
      n: 17,
      accuracy: 0.412,
      macro_f1: 0.333,
      intervals: { accuracy: { low: 0.216, high: 0.64 } },
    },
    created_by: {
      id: "u1",
      email: "owner@lab.test",
      display_name: "",
      is_staff: false,
    },
    calibrations: [],
    ...fields,
  };
}

/** A built-in's detail: no bundle, no configuration. */
export function builtin(
  fields: Partial<ModelVersionDetailOut> = {},
): ModelVersionDetailOut {
  return {
    ...modelVersion(),
    updated_at: "2026-10-30T10:00:00Z",
    artifact_size: null,
    base_model: "",
    config: {},
    metrics: {},
    created_by: null,
    calibrations: [],
    ...fields,
  };
}

export function evaluationRun(
  fields: Partial<ExperimentRunOut> = {},
): ExperimentRunOut {
  return {
    id: "r1",
    name: "demo-candidate",
    kind: "eval",
    split: "val",
    purpose: "selection",
    model_name: "demo-tfidf",
    model_version: "wts-train-1",
    prompt_style: "",
    registered_model: {
      id: "m9",
      name: "demo-tfidf",
      version: "wts-train-1",
      kind: "linear",
    },
    dataset: "wts-synthetic",
    dataset_version: "1",
    data_version: null,
    data_sha256: "",
    config_key: "",
    config_path: "",
    config_sha256: "",
    commit: "",
    dirty: null,
    duration_ms: null,
    created_at: "2026-11-21T20:28:01Z",
    is_project: false,
    n: 17,
    accuracy: 0.412,
    macro_f1: 0.333,
    reproduced: null,
    seed: 0,
    selected_by_id: null,
    test_looks: 0,
    ...fields,
  };
}

export function promotion(
  fields: Partial<ModelPromotionOut> = {},
): ModelPromotionOut {
  return {
    id: "pr1",
    created_at: "2026-11-22T11:00:00Z",
    action: "promote",
    from_status: "candidate",
    to_status: "active",
    actor: {
      id: "u1",
      email: "owner@lab.test",
      display_name: "",
      is_staff: false,
    },
    reason: "Beats the baseline on val",
    evidence_run_ids: ["r1"],
    ...fields,
  };
}

export function campaignUsing(fields: Partial<CampaignOut> = {}): CampaignOut {
  return {
    id: "c1",
    product_id: "p1",
    product_name: "Gold Card",
    name: "Default",
    status: "active",
    window_policy: "per_communication",
    is_default: true,
    created_at: "2026-10-30T10:00:00Z",
    model_version: {
      id: "m9",
      name: "demo-tfidf",
      version: "wts-train-1",
      kind: "linear",
    },
    ...fields,
  };
}

/** An interval as `scoring.stats` records one: a seeded bootstrap over 9 items. */
function bootstrap(estimate: number, low: number, high: number) {
  return {
    estimate,
    low,
    high,
    n: 9,
    method: "percentile_bootstrap",
    confidence: 0.95,
    seed: 0,
    resamples: 1000,
  };
}

/** A calibration's figures: Brier and ECE before and after, and two bins of ten. */
export function calibrationMetrics(
  fields: Partial<CalibrationMetricsOut> = {},
): CalibrationMetricsOut {
  const empty = (i: number) => ({
    low: i / 10,
    high: (i + 1) / 10,
    count: 0,
    predicted: null,
    observed: null,
  });
  return {
    n: 9,
    // The figures always score the stop-or-continue items, whatever the method fits.
    scored_labels: ["INTERESTED", "DISENGAGED"],
    brier: {
      before: bootstrap(0.21, 0.11, 0.33),
      after: bootstrap(0.14, 0.06, 0.25),
    },
    ece: {
      before: bootstrap(0.18, 0.08, 0.36),
      after: bootstrap(0.09, 0.03, 0.22),
    },
    reliability: {
      bins: 10,
      before: Array.from({ length: 10 }, (_, i) =>
        i === 1
          ? { low: 0.1, high: 0.2, count: 4, predicted: 0.15, observed: 0 }
          : i === 8
            ? { low: 0.8, high: 0.9, count: 5, predicted: 0.84, observed: 0.6 }
            : empty(i),
      ),
      after: Array.from({ length: 10 }, (_, i) =>
        i === 0
          ? { low: 0, high: 0.1, count: 4, predicted: 0.02, observed: 0 }
          : i === 6
            ? { low: 0.6, high: 0.7, count: 5, predicted: 0.62, observed: 0.6 }
            : empty(i),
      ),
    },
    ...fields,
  };
}

/** The baseline's isotonic calibration, fitted on the frozen benchmark's train split. */
export function calibration(
  fields: Partial<CalibrationOut> = {},
): CalibrationOut {
  return {
    id: "cal1",
    created_at: "2026-11-22T12:00:00Z",
    prompt_style: "",
    method: "isotonic",
    params: { x: [0.05, 0.4, 0.9], y: [0, 0.5, 1] },
    fit: {
      dataset: "wts-synthetic",
      version: 1,
      content_sha256: "c".repeat(64),
      split: "train",
      n: 16,
      folds: 5,
      seed: 0,
      left_out: { guard: 6, uncertain: 0 },
      targets: { INTERESTED: 1, UNCERTAIN: 0.5, DISENGAGED: 0 },
    },
    metrics: calibrationMetrics(),
    run_id: "run-cal-1",
    ...fields,
  };
}

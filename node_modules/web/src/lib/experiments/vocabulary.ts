import { labelOf } from "@/lib/format";

/*
 * A research run's vocabulary as the screens name it (ADR-0028, ADR-0031).
 * The API is the authority (`domain/research.py`); these mirror its values,
 * and a value the API adds first reads in words until it is named here.
 */

/** What a run did: scored a split, trained a model, or fitted a calibration. */
export const RUN_KINDS = [
  "eval",
  "train",
  "calibrate",
  "threshold",
  "fusion",
] as const;

const KIND_LABELS: Readonly<Record<(typeof RUN_KINDS)[number], string>> = {
  eval: "Evaluation",
  train: "Training",
  calibrate: "Calibration",
  threshold: "Threshold",
  fusion: "Fusion",
};

export function runKindLabel(kind: string): string {
  return labelOf(KIND_LABELS, kind);
}

/**
 * Why a run read its split: selection reads train and val; a final run is a
 * configuration's first look at the test split, a reproduction a repeat.
 */
export const RUN_PURPOSES = ["selection", "final", "reproduction"] as const;

const PURPOSE_LABELS: Readonly<Record<(typeof RUN_PURPOSES)[number], string>> =
  {
    selection: "Selection",
    final: "Final",
    reproduction: "Reproduction",
  };

export function runPurposeLabel(purpose: string): string {
  return labelOf(PURPOSE_LABELS, purpose);
}

/** The splits a run reads, in the order a dataset holds them. */
export const RUN_SPLITS = ["train", "val", "test"] as const;

/** How a calibration maps a raw score (ADR-0031). */
const METHOD_LABELS: Readonly<Record<string, string>> = {
  isotonic: "Isotonic",
  platt: "Platt",
};

export function calibrationMethodLabel(method: string): string {
  return labelOf(METHOD_LABELS, method);
}

/** What a calibrated score means, by method, in a sentence. */
export function calibrationMethodNote(method: string): string {
  switch (method) {
    case "isotonic":
      return "Isotonic regression on the label as a number (Interested 1, Uncertain 0.5, Disengaged 0): the calibrated score is the expected interest at that raw score.";
    case "platt":
      return "Platt scaling on the stop-or-continue items (Uncertain left out): the calibrated score is the chance of Interested among them.";
    default:
      return "";
  }
}

/** Which score a policy's band and threshold read (ADR-0031). */
export const SCORE_KINDS = ["raw", "calibrated"] as const;

export type ScoreKind = (typeof SCORE_KINDS)[number];

const SCORE_KIND_LABELS: Readonly<Record<ScoreKind, string>> = {
  raw: "Raw scores",
  calibrated: "Calibrated scores",
};

export function scoreKindLabel(kind: string): string {
  return labelOf(SCORE_KIND_LABELS, kind);
}

export function isScoreKind(value: string): value is ScoreKind {
  return SCORE_KINDS.some((kind) => kind === value);
}

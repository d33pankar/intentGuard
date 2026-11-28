import type {
  CalibrationOut,
  ModelVersionDetailOut,
  ReliabilityBinOut,
  ReliabilityOut,
} from "@intentguard/api-client";

/*
 * Calibrations as the screens read them (ADR-0031): one per model version
 * and prompt style, never replaced, with the Brier score and the expected
 * calibration error before and after and the reliability tables.
 */

/**
 * The prompt style a model scores with when a request names none: its
 * default style, or '' for a model that takes none. A policy on calibrated
 * scores needs the model's calibration for exactly this style.
 */
export function ownStyle(
  model: Pick<ModelVersionDetailOut, "default_prompt_style">,
): string {
  return model.default_prompt_style ?? "";
}

/** The model's calibration for the style it scores with, if it has one. */
export function ownCalibration(
  model: Pick<ModelVersionDetailOut, "default_prompt_style" | "calibrations">,
): CalibrationOut | undefined {
  const style = ownStyle(model);
  return model.calibrations.find((c) => c.prompt_style === style);
}

/** " for the direct prompt style", or nothing for a model that takes none (''). */
export function styleClause(style: string): string {
  return style === "" ? "" : ` for the ${style} prompt style`;
}

/** One bin of the reliability table, before and after side by side. */
export interface ReliabilityRow {
  low: number;
  high: number;
  before: ReliabilityBinOut | null;
  after: ReliabilityBinOut | null;
}

/**
 * The reliability tables as one: each equal-width bin of [0, 1] with its
 * raw (before) and calibrated, out-of-fold (after) predictions. Both tables
 * share the bins; a bin missing from one reads as empty there.
 */
export function reliabilityRows(table: ReliabilityOut): ReliabilityRow[] {
  const size = Math.max(table.before.length, table.after.length);
  return Array.from({ length: size }, (_, index) => {
    const before = table.before[index] ?? null;
    const after = table.after[index] ?? null;
    const bin = before ?? after;
    return {
      low: bin?.low ?? index / size,
      high: bin?.high ?? (index + 1) / size,
      before,
      after,
    };
  });
}

function numbers(value: unknown): number[] {
  return Array.isArray(value)
    ? value.filter(
        (n): n is number => typeof n === "number" && Number.isFinite(n),
      )
    : [];
}

const PARAM = new Intl.NumberFormat("en", { maximumFractionDigits: 4 });

/**
 * The numbers a calibration applies, in a phrase: an isotonic fit's knots
 * (how many, over which raw scores), or a Platt fit's two coefficients.
 */
export function calibrationParamsText(
  method: string,
  params: Readonly<Record<string, unknown>>,
): string {
  if (method === "isotonic") {
    const x = numbers(params.x);
    if (x.length === 0) {
      return "no knots recorded";
    }
    return `${x.length} ${x.length === 1 ? "knot" : "knots"} over raw scores ${PARAM.format(Math.min(...x))} to ${PARAM.format(Math.max(...x))}`;
  }
  if (method === "platt") {
    const { a, b } = params;
    return typeof a === "number" && typeof b === "number"
      ? `1 / (1 + exp(−(${PARAM.format(a)} × score ${b < 0 ? "−" : "+"} ${PARAM.format(Math.abs(b))})))`
      : "no coefficients recorded";
  }
  return "";
}

/** A decision input as the decision card reads it. */
export interface DecisionInputRead {
  score_used: number;
  score_kind: string;
  review_reason: string;
}

/** Whether any input read a calibrated score: then the raw aggregate differs in kind. */
export function readCalibrated(inputs: readonly DecisionInputRead[]): boolean {
  return inputs.some((input) => input.score_kind === "calibrated");
}

/** A score the band read, with its kind: "0.81 calibrated", "0.62 raw". */
export function scoreReadText(input: DecisionInputRead): string {
  const kind =
    input.score_kind === "calibrated" ? "calibrated" : input.score_kind;
  return `${input.score_used.toFixed(2)} ${kind}`;
}

/** What the assessment shows meanwhile: the model's own label, which decided nothing. */
const OWN_LABEL =
  "The assessment shows the model's own label, from its raw score; it decided nothing.";

/**
 * Why a call waits for a person when the band could not read its score
 * (ADR-0031): a decision input's, and a queue item's, `review_reason`; and
 * a version's own (`DecisionOut.review_reason`, slice 4.8).
 */
const REVIEW_REASONS: Readonly<Record<string, string>> = {
  // ADR-0035: a windowed campaign's verdict held the window, and the inputs it had
  // not read fuse to another outcome.
  verdict_contested:
    "New evidence disagrees with the reviewer's verdict for this window: a person's verdict held it, and the communications it had not read fuse to another outcome, so the decision waits for a person again.",
  // Slice 4.8: the version's own code (no input row carries it), a window cut off with
  // nothing scored in it.
  no_valid_input:
    "No channel gave a usable score before the cutoff: every communication in the window failed or was skipped, so it waits for a person with no input and the no-signal score 0.50.",
  calibration_missing: `The policy reads calibrated scores, but the model version that scored this call is not the policy's model (a call queued across a rollout, or a request that named another model) and has no calibration: the band could not read its score, so the call waits for a person. ${OWN_LABEL}`,
  calibration_missing_for_style: `The policy reads calibrated scores, and its own model scored this call, but with a prompt style the request named, which the model has no calibration for: the band could not read its score, so the call waits for a person. ${OWN_LABEL}`,
};

/** A review reason in words, or null for none (""). */
export function reviewReasonText(reason: string): string | null {
  if (!reason) {
    return null;
  }
  return Object.hasOwn(REVIEW_REASONS, reason)
    ? REVIEW_REASONS[reason]
    : `Sent to review: ${reason.replace(/_/g, " ")}.`;
}

/**
 * The review reasons a decision's inputs give, each once, in words; a
 * version's own code is read the same way (`[decision, ...decision.inputs]`).
 */
export function reviewReasons(
  inputs: readonly Pick<DecisionInputRead, "review_reason">[],
): string[] {
  return [...new Set(inputs.map((input) => input.review_reason))].flatMap(
    (reason) => {
      const text = reviewReasonText(reason);
      return text ? [text] : [];
    },
  );
}

/** The labels in the order the screens list them; any other after them. */
const LABEL_ORDER = ["INTERESTED", "UNCERTAIN", "DISENGAGED"];

function labelRank(label: string): number {
  const rank = LABEL_ORDER.indexOf(label);
  return rank === -1 ? LABEL_ORDER.length : rank;
}

/**
 * What a calibration was fitted to, each label as its number: isotonic
 * "Interested 1, Uncertain 0.5, Disengaged 0", Platt "Interested 1,
 * Disengaged 0" (Uncertain left out).
 */
export function targetsText(
  targets: Readonly<Record<string, number>>,
  name: (label: string) => string,
): string {
  return Object.entries(targets)
    .sort(([a], [b]) => labelRank(a) - labelRank(b) || a.localeCompare(b))
    .map(([label, value]) => `${name(label)} ${value}`)
    .join(", ");
}

/** The labels the figures score, as a sentence's list: "Interested and Disengaged". */
export function labelsText(
  labels: readonly string[],
  name: (label: string) => string,
): string {
  const named = [...labels]
    .sort((a, b) => labelRank(a) - labelRank(b))
    .map(name);
  return named.length <= 1
    ? (named[0] ?? "")
    : `${named.slice(0, -1).join(", ")} and ${named[named.length - 1]}`;
}

/**
 * The decimals that print every bin edge exactly: one for ten bins
 * ("0.1"), two for twenty ("0.05"), at most four.
 */
export function edgeDigits(
  rows: readonly Pick<ReliabilityRow, "low" | "high">[],
): number {
  const edges = rows.flatMap((row) => [row.low, row.high]);
  for (let digits = 1; digits < 4; digits += 1) {
    const scale = 10 ** digits;
    if (
      edges.every(
        (edge) => Math.abs(edge * scale - Math.round(edge * scale)) < 1e-6,
      )
    ) {
      return digits;
    }
  }
  return 4;
}

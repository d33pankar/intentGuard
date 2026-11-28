import type { PolicyOut, ThresholdChoiceOut } from "@intentguard/api-client";

/*
 * Where a new policy version's numbers come from (ADR-0033, slice 4.9): a
 * named `threshold` or `fusion` run, or the member's hand. The form fills
 * the threshold, the band, the costs and the score from one of a threshold
 * run's choices, or the weights (`weighted`) or the learned numbers
 * (`learned`) and the score from a fusion run, and names the run
 * (`source_run_id`); the current version's run stays named while its
 * numbers stand. Editing a number the run chose, the score or the model
 * clears the run, and the version then states its numbers by hand.
 */

/** What a run filled: a threshold run's choice, or a fusion run's weights or learned numbers. */
export type FillKind = "threshold" | "weighted" | "learned";

export type PolicySource =
  /** No run: the numbers are stated by hand. */
  | { state: "by_hand" }
  /**
   * The current version's run, its numbers unchanged in the form. Its kind
   * is known only when the version fuses by average, which no fusion run
   * fills: then it is a threshold run.
   */
  | { state: "carried"; runId: string; kind: "threshold" | null }
  /** Filled in this form from one of a run's choices. */
  | {
      state: "filled";
      runId: string;
      runName: string;
      choice: string;
      kind: FillKind;
    }
  /** A run was named until the member edited `edited`. */
  | {
      state: "cleared";
      runId: string;
      runName: string | null;
      edited: string;
    };

/** A new version starts from the current one: its run stays named while its numbers stand. */
export function initialSource(current: PolicyOut | undefined): PolicySource {
  if (!current?.source_run_id) {
    return { state: "by_hand" };
  }
  return {
    state: "carried",
    runId: current.source_run_id,
    kind: current.fusion === "average" ? "threshold" : null,
  };
}

/** The run the version names when it is saved (`source_run_id`), or null for numbers by hand. */
export function sourceRunId(source: PolicySource): string | null {
  return source.state === "carried" || source.state === "filled"
    ? source.runId
    : null;
}

/** The source once the member edits `edited` ("the threshold"): a named run is cleared. */
export function editedSource(
  source: PolicySource,
  edited: string,
): PolicySource {
  switch (source.state) {
    case "carried":
      return { state: "cleared", runId: source.runId, runName: null, edited };
    case "filled":
      return {
        state: "cleared",
        runId: source.runId,
        runName: source.runName,
        edited,
      };
    default:
      return source;
  }
}

/** What each edited field is called in the sentence that says the run was cleared. */
export const EDITED_NAMES = {
  threshold: "the threshold",
  review_low: "review low",
  review_high: "review high",
  cost_false_stop: "the cost of a false stop",
  cost_false_continue: "the cost of a false continue",
  cost_review: "the cost of a review",
  score_kind: "the score",
  model_version_id: "the model",
  fusion: "the fusion",
  channel_weights: "a weight",
  within_channel: "the rule within a channel",
  review_on_conflict: "the conflict setting",
} as const;

export type EditedField = keyof typeof EDITED_NAMES;

/** The fields whose edit clears a threshold run: the numbers it chose, its score and model. */
const THRESHOLD_FIELDS: readonly EditedField[] = [
  "threshold",
  "review_low",
  "review_high",
  "cost_false_stop",
  "cost_false_continue",
  "cost_review",
  "score_kind",
  "model_version_id",
];

/**
 * What a fusion run's fill decides as the run's methods did, so editing it
 * clears the fill: the band, the newest communication per channel and
 * conflicts sent to review, the score and the model.
 */
const DECIDED_ALIKE: readonly EditedField[] = [
  "threshold",
  "review_low",
  "review_high",
  "within_channel",
  "review_on_conflict",
  "score_kind",
  "model_version_id",
];

/** The fields whose edit clears a fusion run's fill: what it decided alike, its fusion, and `weighted`'s weights. */
const FUSION_FIELDS: Readonly<
  Record<"weighted" | "learned", readonly EditedField[]>
> = {
  weighted: [...DECIDED_ALIKE, "fusion", "channel_weights"],
  learned: [...DECIDED_ALIKE, "fusion"],
};

/**
 * Whether editing `field` clears the run the version names: a field the
 * run's fill set; for a carried run of unknown kind, a field of either kind.
 */
export function clearsSource(
  source: PolicySource,
  field: EditedField,
): boolean {
  switch (source.state) {
    case "carried":
      return source.kind === "threshold"
        ? THRESHOLD_FIELDS.includes(field)
        : THRESHOLD_FIELDS.includes(field) ||
            FUSION_FIELDS.weighted.includes(field);
    case "filled":
      return source.kind === "threshold"
        ? THRESHOLD_FIELDS.includes(field)
        : FUSION_FIELDS[source.kind].includes(field);
    default:
      return false;
  }
}

/** The band a fusion run decided every method with, as the form's fields are called. */
export const BAND = ["threshold", "review_low", "review_high"] as const;

/**
 * A fusion run's band (`settings.band`) as the form's numbers, or null when
 * it does not hold all three.
 */
export function bandNumbers(
  band: Readonly<Record<string, number>>,
): Record<(typeof BAND)[number], number> | null {
  const read = BAND.map((name) => band[name]);
  return read.every((n) => typeof n === "number" && Number.isFinite(n))
    ? { threshold: read[0], review_low: read[1], review_high: read[2] }
    : null;
}

/** The numbers a choice fills, as the form's fields are called. */
export const FILLED = [
  "threshold",
  "review_low",
  "review_high",
  "cost_false_stop",
  "cost_false_continue",
  "cost_review",
] as const;

export type FilledField = (typeof FILLED)[number];

/** A run's choice as the form's numbers: its threshold, band and the costs it was chosen for. */
export function filledNumbers(
  choice: Pick<
    ThresholdChoiceOut,
    "threshold" | "review_low" | "review_high" | "costs"
  >,
): Record<FilledField, number> {
  return {
    threshold: choice.threshold,
    review_low: choice.review_low,
    review_high: choice.review_high,
    cost_false_stop: choice.costs.false_stop,
    cost_false_continue: choice.costs.false_continue,
    cost_review: choice.costs.review,
  };
}

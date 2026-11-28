import type {
  ExperimentRunOut,
  RunThresholdOut,
  ThresholdChoiceOut,
  ThresholdComparisonOut,
} from "@intentguard/api-client";
import { labelOf } from "@/lib/format";

/*
 * A `threshold` run's block as the screens read it (ADR-0033): per cost
 * ratio `C_FS : C_FC` (`C_FC` = 1), the two-way threshold and, per review
 * cost, the three-way band each objective chose, with the analytic row on
 * calibrated scores; on test, the comparisons with their verdicts. The API
 * is the authority (`scoring/thresholds.py`); these mirror its values, and
 * a value it adds first reads in words.
 */

/** The policies a choice sets: no band, a band, or the analytic comparison. */
const POLICY_LABELS: Readonly<Record<string, string>> = {
  two_way: "Two-way",
  three_way: "Three-way",
  analytic: "Analytic",
};

export function policyLabel(policy: string): string {
  return labelOf(POLICY_LABELS, policy);
}

/** What a choice was chosen by; the analytic row is a formula, not a search. */
const OBJECTIVE_LABELS: Readonly<Record<string, string>> = {
  expected_loss: "Expected loss",
  accuracy: "Accuracy",
  analytic: "C_FC / (C_FS + C_FC)",
};

export function objectiveLabel(objective: string | null): string {
  return labelOf(OBJECTIVE_LABELS, objective ?? "analytic");
}

/** How a choice was reached, as a phrase: "by expected loss", "by accuracy", "at C_FC / (C_FS + C_FC)". */
export function chosenByText(objective: string | null): string {
  if (objective === null || objective === "analytic") {
    return `at ${objectiveLabel(null)}`;
  }
  return `by ${objectiveLabel(objective).toLowerCase()}`;
}

/** A comparison's verdict (`supported`, `not_supported`, `inconclusive`). */
const VERDICT_LABELS: Readonly<Record<string, string>> = {
  supported: "Supported",
  not_supported: "Not supported",
  inconclusive: "Inconclusive",
};

export function verdictLabel(verdict: string): string {
  return labelOf(VERDICT_LABELS, verdict);
}

const VALUE = new Intl.NumberFormat("en", { maximumFractionDigits: 6 });

/** A threshold, a band edge or a cost as recorded, without trailing zeros: "0.4245", "5". */
export function formatValue(value: number): string {
  return VALUE.format(value);
}

/** A cost ratio as the report states it: "5 : 1". */
export function formatRatio(ratio: number): string {
  return `${formatValue(ratio)} : 1`;
}

/** A choice's threshold, or its band: "0.4245", "0.3 – 0.6". */
export function choiceValuesText(
  choice: Pick<
    ThresholdChoiceOut,
    "policy" | "threshold" | "review_low" | "review_high"
  >,
): string {
  if (choice.policy === "three_way") {
    return `${formatValue(choice.review_low)} – ${formatValue(choice.review_high)}`;
  }
  return formatValue(choice.threshold);
}

/** The policy a choice sets, with its review cost when it has a band: "Three-way, review 0.1". */
export function choicePolicyText(
  choice: Pick<ThresholdChoiceOut, "policy" | "costs">,
): string {
  const policy = policyLabel(choice.policy);
  return choice.policy === "three_way"
    ? `${policy}, review ${formatValue(choice.costs.review)}`
    : policy;
}

/** Whether a policy version may carry a choice: a two-way or three-way one, never the analytic row. */
export function isFillable(
  choice: Pick<ThresholdChoiceOut, "policy">,
): boolean {
  return choice.policy === "two_way" || choice.policy === "three_way";
}

/** A choice a policy version may carry, with its place in the block (the picker's value). */
export interface FillableChoice {
  index: number;
  choice: ThresholdChoiceOut;
}

/** The block's two-way and three-way choices, in its order. */
export function fillableChoices(
  block: Pick<RunThresholdOut, "choices">,
): FillableChoice[] {
  return block.choices.flatMap((choice, index) =>
    isFillable(choice) ? [{ index, choice }] : [],
  );
}

/**
 * A choice as the picker offers it, and the form's status line names it:
 * "5 : 1 · Three-way, review 0.1 · Expected loss · band 0.3 – 0.6", with
 * "· tied with 2 more" when other candidates did as well (the tie rule chose).
 */
export function choiceOptionLabel(choice: ThresholdChoiceOut): string {
  const values =
    choice.policy === "three_way"
      ? `band ${choiceValuesText(choice)}`
      : `threshold ${choiceValuesText(choice)}`;
  const tie = tiedText(choice.tied);
  return [
    formatRatio(choice.cost_ratio),
    choicePolicyText(choice),
    objectiveLabel(choice.objective),
    values,
    ...(tie ? [tie] : []),
  ].join(" · ");
}

/** The choices of one cost ratio, in the block's order. */
export interface CostRatioGroup {
  ratio: number;
  choices: ThresholdChoiceOut[];
}

/** The block's choices by cost ratio, each ratio once, in the order the block lists them. */
export function byCostRatio(
  choices: readonly ThresholdChoiceOut[],
): CostRatioGroup[] {
  const groups = new Map<number, ThresholdChoiceOut[]>();
  for (const choice of choices) {
    groups.set(choice.cost_ratio, [
      ...(groups.get(choice.cost_ratio) ?? []),
      choice,
    ]);
  }
  return [...groups].map(([ratio, held]) => ({ ratio, choices: held }));
}

/** The comparisons of one cost ratio, as the choices are grouped. */
export function comparisonsOf(
  comparisons: readonly ThresholdComparisonOut[],
  ratio: number,
): ThresholdComparisonOut[] {
  return comparisons.filter((comparison) => comparison.cost_ratio === ratio);
}

/** How many candidates tied with a choice on its objective, itself included, when more than one did. */
export function tiedText(tied: number | null): string | null {
  return tied !== null && tied > 1 ? `tied with ${tied - 1} more` : null;
}

/**
 * The threshold runs a policy version of a model may name (ADR-0033): those
 * that chose for the prompt style the model scores with, its default ('' for
 * a model that takes none). Unknown style (the model is not in the list the
 * page read): every run, and the API judges.
 */
export function runsForStyle<T extends Pick<ExperimentRunOut, "prompt_style">>(
  runs: readonly T[],
  style: string | undefined,
): T[] {
  return style === undefined
    ? [...runs]
    : runs.filter((run) => (run.prompt_style ?? "") === style);
}

/** The API's words for a refused source (`policy_run_mismatch`), in the screen's. */
const MISMATCHES: readonly (readonly [string, string])[] = [
  [
    "is not a threshold run",
    "The run is not a threshold or fusion run this organization may read, so the version cannot name it.",
  ],
  // A fusion run's refusals (slice 4.9): its score, its weights, its learned numbers.
  [
    "chose on other scores",
    "The run chose on other scores than this version reads: fill again from it, or change the score to state the numbers by hand.",
  ],
  [
    "weights are not the ones the run chose",
    "The weights are not the ones the run chose: fill again from it, or edit a weight to state them by hand.",
  ],
  [
    "learned numbers are not the ones the run fitted",
    "The learned numbers are not the ones the run fitted: fill them again from the run.",
  ],
  [
    "weighted's weights and learned's numbers",
    "A fusion run fills weighted's weights or learned's numbers: fuse by one of them, or fill again.",
  ],
  [
    "another prompt style",
    "The run chose for another prompt style than the one the model scores with, its default, so the version cannot name it.",
  ],
  [
    "holds no choice",
    "The run holds no choice of exactly this threshold, band, costs and score: fill again from one of its choices, or edit a number to state them by hand.",
  ],
];

/**
 * Why the API refused the run a version names (422 `policy_run_mismatch`
 * on `source_run_id`), in a sentence; a message it adds later reads as given.
 */
export function sourceMismatchText(message: string): string {
  const known = MISMATCHES.find(([words]) => message.includes(words));
  return known
    ? known[1]
    : `The run does not hold this version's numbers (${message}).`;
}

/** The API refused the version's model for its run (422 `policy_run_mismatch` on `model_version_id`). */
export const SOURCE_MODEL_MISMATCH =
  "The run chose for another model than this one: choose the run's model, or edit a number so the version states its numbers by hand.";

/**
 * The largest loss bound among `choices`: a cost ratio's bars share it, so
 * they compare within the ratio (a loss is not a share: it reaches C_FS).
 */
export function lossScale(
  choices: readonly Pick<ThresholdChoiceOut, "figures">[],
): number {
  const highest = Math.max(
    0,
    ...choices.map((choice) =>
      Math.max(choice.figures.loss.high, choice.figures.loss.estimate),
    ),
  );
  return highest > 0 ? highest : 1;
}

/** A list of numbers as settings state them: "1, 2, 5 and 10". */
export function numbersText(values: readonly number[]): string {
  const shown = values.map(formatValue);
  return shown.length <= 1
    ? (shown[0] ?? "none")
    : `${shown.slice(0, -1).join(", ")} and ${shown[shown.length - 1]}`;
}

/** The stage a block records, in words. */
export function stageText(stage: string): string {
  switch (stage) {
    case "selection":
      return "Selection: chosen on these rows";
    case "test":
      return "Test: the selection's choices, frozen";
    default:
      return labelOf({}, stage);
  }
}

/** A loss or a difference in loss as recorded: four places at least ("0.0125", "-0.0004"), up to six. */
const LOSS = new Intl.NumberFormat("en", {
  minimumFractionDigits: 4,
  maximumFractionDigits: 6,
});

export function formatLoss(value: number): string {
  return LOSS.format(value);
}

/**
 * An interval's bounds in brackets, so a negative bound never reads as a
 * dash: "[-0.5000, -0.1250]". `format` prints each bound.
 */
export function formatBounds(
  interval: { low: number; high: number },
  format: (value: number) => string,
): string {
  return `[${format(interval.low)}, ${format(interval.high)}]`;
}

/** The review costs a run's bands were chosen for, or that it chose no band. */
export function reviewCostsText(reviewCosts: readonly number[]): string {
  return reviewCosts.length === 0
    ? "no three-way band"
    : `a review costs ${numbersText(reviewCosts)}`;
}

/** The tie rule, fixed before any data was seen (ADR-0033). */
export const TIE_RULE =
  "A tie goes to the threshold nearest 0.5, then the lower; between bands, to the pair nearest 0.5 in sum, then the lower edges.";

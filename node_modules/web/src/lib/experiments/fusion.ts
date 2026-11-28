import type {
  FusionFiguresOut,
  FusionLearnedOut,
  RunFusionOut,
} from "@intentguard/api-client";
import { channelName } from "@/lib/communications";
import { count, isRecord } from "@/lib/datasets/json";
import { labelOf } from "@/lib/format";

/*
 * A `fusion` run's block as the screens read it (slice 4.9, H3): each case
 * of a multichannel version decided under the seven patterns of its call,
 * email and form, by `average`, by `weighted` with the weights chosen on
 * val, and by `learned` with the numbers fitted on train; on test, each
 * method against `average`. The API is the authority
 * (`scoring/fusion_runs.py`); these mirror its values, and a value it adds
 * first reads in words.
 */

/** The methods a fusion run compares, in its order (`METHODS`). */
export const FUSION_METHODS = ["average", "weighted", "learned"] as const;

export type FusionMethod = (typeof FUSION_METHODS)[number];

const METHOD_LABELS: Readonly<Record<FusionMethod, string>> = {
  average: "Average",
  weighted: "Weighted",
  learned: "Learned",
};

export function fusionMethodLabel(method: string): string {
  return labelOf(METHOD_LABELS, method);
}

/** The seven non-empty subsets of a case's channels, in the run's order (`PATTERNS`). */
export const PATTERNS = [
  "call",
  "email",
  "form",
  "call+email",
  "call+form",
  "email+form",
  "call+email+form",
] as const;

/** The figures over every pattern at once. */
export const ALL_PATTERNS = "all";

/** The channels a learned fusion and the patterns read (`LEARNED_CHANNELS`). */
export const FUSED_CHANNELS = ["call", "email", "form"] as const;

/**
 * A pattern in words: "Call", "Call and email", "All three"; `all` is
 * "Every pattern".
 */
export function patternLabel(pattern: string): string {
  if (pattern === ALL_PATTERNS) {
    return "Every pattern";
  }
  const channels = pattern.split("+");
  if (
    channels.length === FUSED_CHANNELS.length &&
    FUSED_CHANNELS.every((channel) => channels.includes(channel))
  ) {
    return "All three";
  }
  const names = channels.map((channel, index) =>
    index === 0 ? channelName(channel) : channelName(channel).toLowerCase(),
  );
  return names.length <= 1
    ? (names[0] ?? pattern)
    : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/**
 * The table's rows: the block's own patterns in its order (the seven when
 * it names none), each once, then `all`, last.
 */
export function tablePatterns(block: Pick<RunFusionOut, "settings">): string[] {
  const named = block.settings.patterns.filter((p) => p !== ALL_PATTERNS);
  const patterns = named.length > 0 ? named : [...PATTERNS];
  return [...new Set(patterns), ALL_PATTERNS];
}

/** A method's figures over one pattern, or null when the block holds none. */
export function figuresFor(
  figures: readonly FusionFiguresOut[],
  method: string,
  pattern: string,
): FusionFiguresOut | null {
  return (
    figures.find((f) => f.method === method && f.pattern === pattern) ?? null
  );
}

/**
 * The methods the block decided with, in the run's order, any it adds after
 * them: `learned` only when it was fitted.
 */
export function methodsDecided(block: Pick<RunFusionOut, "figures">): string[] {
  const found = new Set(block.figures.map((f) => f.method));
  return [
    ...FUSION_METHODS.filter((m) => found.has(m)),
    ...[...found].filter(
      (m) => !(FUSION_METHODS as readonly string[]).includes(m),
    ),
  ];
}

/** Whether `learned` was fitted, with numbers a policy version may carry. */
export function isFitted(
  learned: Pick<FusionLearnedOut, "status" | "learned">,
): boolean {
  return learned.status === "fitted" && isRecord(learned.learned);
}

const NUMBER = new Intl.NumberFormat("en", { maximumFractionDigits: 4 });

/** A weight, a C or a coefficient as recorded, up to four places: "0.5", "-1.2346". */
export function formatNumber(value: number): string {
  return NUMBER.format(value);
}

/** Weights per channel, in the channels' order: "call 2, email 0.5, form 1". */
export function weightsText(weights: Readonly<Record<string, number>>): string {
  const known = FUSED_CHANNELS.filter((c) => Object.hasOwn(weights, c));
  const others = Object.keys(weights)
    .filter((c) => !(FUSED_CHANNELS as readonly string[]).includes(c))
    .sort();
  return [...known, ...others]
    .map((channel) => `${channel} ${formatNumber(weights[channel])}`)
    .join(", ");
}

/**
 * `learned`'s choice in a phrase: "fitted at C = 1 on 40 train rows", or
 * "not run: <reason>". The rows are those it was fitted on (`fit_rows`).
 */
export function learnedChoiceText(
  learned: Pick<FusionLearnedOut, "status" | "C" | "reason" | "fit_rows">,
): string {
  if (learned.status !== "fitted") {
    return learned.reason ? `not run: ${learned.reason}` : "not run";
  }
  const strength =
    typeof learned.C === "number" ? ` at C = ${formatNumber(learned.C)}` : "";
  const total = fitRowsOf(learned).reduce((sum, [, n]) => sum + n, 0);
  return `fitted${strength} on ${total.toLocaleString("en")} train ${total === 1 ? "row" : "rows"}`;
}

/**
 * The train rows `learned` was fitted on, by case label (`fit_rows`): a case
 * under a pattern that reaches rule 4 (no opt-out stops it, an input counts,
 * no conflict sends it to review); rules 1 to 3 decide the others.
 */
export function fitRowsOf(
  learned: Pick<FusionLearnedOut, "fit_rows">,
): [string, number][] {
  return Object.entries(learned.fit_rows);
}

/**
 * A learned fusion's numbers, as a policy version stores them under
 * `config.learned` and a fusion run records them (`schema`, `channels`,
 * `intercept`, `score`, `presence`, `fitted_by`).
 */
export interface LearnedNumbers {
  schema: number;
  channels: string[];
  intercept: number;
  score: Record<string, number>;
  presence: Record<string, number>;
  /** The fusion run that fitted them, or blank when stated by hand. */
  fittedBy: string;
}

function numbersOf(value: unknown): Record<string, number> | null {
  if (!isRecord(value)) {
    return null;
  }
  const entries = Object.entries(value);
  return entries.every(([, n]) => count(n) !== null)
    ? (Object.fromEntries(entries) as Record<string, number>)
    : null;
}

/**
 * A stored learned block read for display, or null for anything of another
 * shape. The API validates the block (`domain.fusion.learned_problem`); the
 * screens show it and post it back as it came, never rebuilt from this.
 */
export function readLearned(value: unknown): LearnedNumbers | null {
  if (!isRecord(value)) {
    return null;
  }
  const { schema, channels, intercept, score, presence, fitted_by } = value;
  const scores = numbersOf(score);
  const presences = numbersOf(presence);
  if (
    count(schema) === null ||
    count(intercept) === null ||
    !Array.isArray(channels) ||
    !channels.every((c): c is string => typeof c === "string") ||
    scores === null ||
    presences === null
  ) {
    return null;
  }
  return {
    schema: schema as number,
    channels: [...channels],
    intercept: intercept as number,
    score: scores,
    presence: presences,
    fittedBy: typeof fitted_by === "string" ? fitted_by : "",
  };
}

/** One split's cases in a fusion run: how many, their texts and their labels. */
export interface SplitCases {
  split: string;
  cases: number;
  texts: number;
  labels: [string, number][];
}

const SPLIT_ORDER = ["train", "val", "test"];

/** The block's `counts` by split (train, val, test, then others), anything malformed left out. */
export function splitCases(
  counts: Readonly<Record<string, unknown>>,
): SplitCases[] {
  return Object.entries(counts)
    .flatMap(([split, value]): SplitCases[] => {
      if (!isRecord(value)) {
        return [];
      }
      const cases = count(value.cases);
      if (cases === null) {
        return [];
      }
      const labels = isRecord(value.case_label)
        ? Object.entries(value.case_label).flatMap(
            ([label, n]): [string, number][] => {
              const counted = count(n);
              return counted === null ? [] : [[label, counted]];
            },
          )
        : [];
      return [{ split, cases, texts: count(value.texts) ?? 0, labels }];
    })
    .sort((a, b) => {
      const rank = (s: string) =>
        SPLIT_ORDER.includes(s) ? SPLIT_ORDER.indexOf(s) : SPLIT_ORDER.length;
      return rank(a.split) - rank(b.split) || a.split.localeCompare(b.split);
    });
}

/** What a fusion run can fill a policy version with: weighted's weights, or learned's numbers. */
export type FusionFillKind = "weighted" | "learned";

/** A fusion run's fills, as "Fill from a run" offers them: learned only when it was fitted. */
export function fusionFills(
  block: Pick<RunFusionOut, "choices">,
): { kind: FusionFillKind; label: string }[] {
  const { weighted, learned } = block.choices;
  return [
    {
      kind: "weighted" as const,
      label: `Weighted: ${weightsText(weighted.weights)}`,
    },
    ...(isFitted(learned)
      ? [
          {
            kind: "learned" as const,
            label: `Learned: ${learnedChoiceText(learned)}`,
          },
        ]
      : []),
  ];
}

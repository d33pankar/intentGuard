import type { RunRowOut } from "@intentguard/api-client";
import { count, isRecord } from "@/lib/datasets/json";

/*
 * Readers for a run's open metrics (`scoring.benchmark.metrics`): the
 * confusion matrix and the accuracy per scenario and per style. The schema
 * cannot type them, so each value is checked before it is shown.
 */

/** Gold labels down, predicted labels across, in the labels' order. */
export interface ConfusionMatrix {
  labels: string[];
  rows: number[][];
}

/** The run's confusion matrix, or null when it has none of this shape. */
export function confusionMatrix(
  metrics: Readonly<Record<string, unknown>>,
): ConfusionMatrix | null {
  const matrix = metrics.confusion_matrix;
  if (!isRecord(matrix) || !Array.isArray(matrix.labels)) {
    return null;
  }
  const labels = matrix.labels.filter(
    (label): label is string => typeof label === "string",
  );
  const rows = matrix.rows_true_cols_pred;
  if (
    labels.length === 0 ||
    labels.length !== matrix.labels.length ||
    !Array.isArray(rows) ||
    rows.length !== labels.length
  ) {
    return null;
  }
  const read = rows.map((row) =>
    Array.isArray(row) && row.length === labels.length
      ? row.map((cell) => count(cell))
      : null,
  );
  if (read.some((row) => row === null || row.some((cell) => cell === null))) {
    return null;
  }
  return { labels, rows: read as number[][] };
}

/** One value of a breakdown: its accuracy, and how many of the run's rows hold it. */
export interface BreakdownRow {
  value: string;
  accuracy: number;
  /** The run's rows of this value, and how many it got right; null without rows. */
  n: number | null;
  correct: number | null;
}

type BreakdownKey = "scenario" | "style";

const METRIC_KEYS: Readonly<Record<BreakdownKey, string>> = {
  scenario: "by_scenario",
  style: "by_style",
};

/**
 * The run's accuracy per scenario or per style (`by_scenario`,
 * `by_style`), each with the count of its rows. Empty when the run's data
 * names none: the frozen benchmark names no style.
 */
export function breakdown(
  metrics: Readonly<Record<string, unknown>>,
  rows: readonly RunRowOut[],
  key: BreakdownKey,
): BreakdownRow[] {
  const figures = metrics[METRIC_KEYS[key]];
  if (!isRecord(figures)) {
    return [];
  }
  return Object.entries(figures).flatMap(([value, accuracy]) => {
    const share = count(accuracy);
    if (share === null) {
      return [];
    }
    const held = rows.filter((row) => (row[key] ?? "") === value);
    return [
      {
        value,
        accuracy: share,
        n: rows.length > 0 ? held.length : null,
        correct:
          rows.length > 0
            ? held.filter((row) => row.expected === row.predicted).length
            : null,
      },
    ];
  });
}

/** The rows the model got wrong: its predicted label is not the gold one. */
export function isWrong(
  row: Pick<RunRowOut, "expected" | "predicted">,
): boolean {
  return row.expected !== row.predicted;
}

/** An interval as the API records it: an estimate, its bounds, and what it is over. */
export interface IntervalFigure {
  low: number;
  high: number;
  n: number | null;
  method: string | null;
}

/** A share a run reports, with its interval when the run computed one. */
export interface ShareFigure {
  key: string;
  label: string;
  value: number;
  interval: IntervalFigure | null;
}

/** The shares a run reports, in the order the page lists them. */
const SHARES: readonly (readonly [string, string])[] = [
  ["accuracy", "Accuracy"],
  ["macro_f1", "Macro F1"],
  ["false_stop_rate", "False stop rate"],
  ["false_continue_rate", "False continue rate"],
  ["review_rate", "Review rate"],
];

/** An interval of `intervals` (`scoring.stats`), or null when it has another shape. */
export function intervalFigure(value: unknown): IntervalFigure | null {
  if (!isRecord(value)) {
    return null;
  }
  const low = count(value.low);
  const high = count(value.high);
  if (low === null || high === null) {
    return null;
  }
  return {
    low,
    high,
    n: count(value.n),
    method: typeof value.method === "string" ? value.method : null,
  };
}

/**
 * The run's headline shares, each with its 95% interval (Wilson for the
 * accuracy and the rates, a seeded bootstrap for macro F1). A rate with no
 * item to count (null) is left out.
 */
export function shareFigures(
  metrics: Readonly<Record<string, unknown>>,
): ShareFigure[] {
  const intervals = isRecord(metrics.intervals) ? metrics.intervals : {};
  return SHARES.flatMap(([key, label]) => {
    const value = count(metrics[key]);
    return value === null
      ? []
      : [{ key, label, value, interval: intervalFigure(intervals[key]) }];
  });
}

const SHARE = new Intl.NumberFormat("en", {
  minimumFractionDigits: 3,
  maximumFractionDigits: 3,
});

/** A share or a score to three places: "0.412". */
export function formatFigure(value: number): string {
  return SHARE.format(value);
}

/** An interval's bounds: "0.216 – 0.640". */
export function formatInterval(
  interval: Pick<IntervalFigure, "low" | "high">,
): string {
  return `${formatFigure(interval.low)} – ${formatFigure(interval.high)}`;
}

/** What an interval was computed by, in words. */
export function intervalMethodLabel(method: string | null): string {
  switch (method) {
    case "wilson":
      return "Wilson";
    case "bootstrap":
    case "percentile_bootstrap":
      return "bootstrap";
    // Over cases, each case's rows drawn together (a fusion run's every-pattern row).
    case "case_bootstrap":
      return "case bootstrap";
    default:
      return method ?? "";
  }
}

import { count, isRecord, text } from "@/lib/datasets/json";

/*
 * Readers for a model version's open JSON (ADR-0030): its headline val
 * metrics, copied from the run that measured it, and its training
 * configuration. The schemas cannot type them, so each value is checked
 * before it is shown.
 */

/** The headline figures a version keeps, in the order the page lists them. */
const HEADLINE: readonly (readonly [string, string, "count" | "share"])[] = [
  ["n", "Items", "count"],
  ["accuracy", "Accuracy", "share"],
  ["macro_f1", "Macro F1", "share"],
  ["false_stop_rate", "False stop rate", "share"],
  ["false_continue_rate", "False continue rate", "share"],
  ["review_rate", "Review rate", "share"],
];

const SHARE = new Intl.NumberFormat("en", { maximumFractionDigits: 3 });

export interface Figure {
  key: string;
  label: string;
  value: string;
  /** Its 95% interval ("0.216 – 0.64"), when the run computed one. */
  interval: string | null;
}

function intervalOf(metrics: Record<string, unknown>, key: string) {
  const intervals = metrics.intervals;
  if (!isRecord(intervals) || !isRecord(intervals[key])) {
    return null;
  }
  const low = count(intervals[key].low);
  const high = count(intervals[key].high);
  return low === null || high === null
    ? null
    : `${SHARE.format(low)} – ${SHARE.format(high)}`;
}

/** The headline figures present in `metrics`, each with its interval. */
export function headlineFigures(metrics: unknown): Figure[] {
  if (!isRecord(metrics)) {
    return [];
  }
  return HEADLINE.flatMap(([key, label, kind]) => {
    const value = count(metrics[key]);
    if (value === null) {
      return [];
    }
    return [
      {
        key,
        label,
        value:
          kind === "count" ? value.toLocaleString("en") : SHARE.format(value),
        interval: intervalOf(metrics, key),
      },
    ];
  });
}

/** Where a version's figures come from: the run, and the data it scored. */
export interface MetricsSource {
  runId: string | null;
  dataset: string | null;
  datasetVersion: string | null;
  split: string | null;
}

export function metricsSource(metrics: unknown): MetricsSource {
  if (!isRecord(metrics)) {
    return { runId: null, dataset: null, datasetVersion: null, split: null };
  }
  const version = metrics.dataset_version;
  return {
    runId: text(metrics.run_id),
    dataset: text(metrics.dataset),
    datasetVersion:
      typeof version === "number" ? String(version) : text(version),
    split: text(metrics.split),
  };
}

/** One value of an open object as text: plain values as they are, the rest as JSON. */
function shown(value: unknown): string {
  if (typeof value === "string") {
    return value === "" ? "—" : value;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  if (value === null || value === undefined) {
    return "—";
  }
  return JSON.stringify(value);
}

/** An open object's entries as text, sorted by key, nested values as JSON. */
export function plainEntries(record: unknown): [string, string][] {
  if (!isRecord(record)) {
    return [];
  }
  return Object.keys(record)
    .sort()
    .map((key) => [key, shown(record[key])]);
}

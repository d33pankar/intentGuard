import { problemFields } from "@/lib/api/errors";
import { labelOf } from "@/lib/format";
import { count, isRecord, keysOf, pairsOf } from "./json";

/*
 * A dataset version's leakage report (`domain/leakage.py`,
 * `LeakageReport.as_json`): the checks a cut must pass, which name the items
 * that fail them by key (a communication's id, never a text), a finding
 * reported beside them that refuses nothing, and what they compared against.
 */

/** Every check the API runs, and the finding it reports beside them, by name. */
export const LEAKAGE_CHECK_NAMES = {
  same_text_in_two_splits: "One text in two splits",
  near_duplicates_across_splits:
    "Near-duplicates, each covering the other, in two splits",
  group_in_two_splits: "One customer in two splits",
  train_or_val_in_a_registered_test_split:
    "A train or val text in a registered test split",
  test_in_another_datasets_train_or_val:
    "A test text another of the organization's datasets trains or validates on",
  clear_corpus_in_val_or_test: "A line the baseline trained on, in val or test",
  probe_corpus_in_train_or_val: "A baseline probe line, in train or val",
  contained_texts_across_splits: "A text contained in another, in two splits",
} as const satisfies Record<string, string>;

export function leakageCheckName(check: string): string {
  return labelOf(LEAKAGE_CHECK_NAMES, check);
}

/** One failed check of a refused cut, as the API words it ("2 item(s): k1, k2"). */
export interface LeakageRefusal {
  check: string;
  detail: string;
}

const LEAKAGE_FIELD = "leakage.";

/**
 * On a 422 `dataset_leakage`: each failed check and the keys the API names,
 * item by item, or pair by pair ("k1 ~ k2") for near-duplicates.
 */
export function leakageRefusals(error: unknown): LeakageRefusal[] {
  return problemFields(error)
    .filter(({ field }) => field.startsWith(LEAKAGE_FIELD))
    .map(({ field, message }) => ({
      check: field.slice(LEAKAGE_FIELD.length),
      detail: message,
    }));
}

/** What a check or a finding names: how many items, the first keys, and pairs. */
export interface LeakageFinding {
  name: string;
  count: number;
  keys: string[];
  /** For a check of pairs: near-duplicates `[a, b]`, or containments `[part, whole]`. */
  pairs: [string, string][];
}

export interface LeakageCheck extends LeakageFinding {
  passed: boolean;
}

export interface LeakageReportView {
  passed: boolean;
  checks: LeakageCheck[];
  /** Findings that refuse nothing, for a researcher to weigh. */
  reported: LeakageFinding[];
  /** What the checks compared against. */
  registeredTestTexts: number | null;
  trainedElsewhereTexts: number | null;
  clearLines: number | null;
  probeLines: number | null;
}

function findingOf(name: string, value: unknown): LeakageFinding {
  const entry = isRecord(value) ? value : {};
  const keys = keysOf(entry.keys);
  return {
    name,
    count: count(entry.count) ?? keys.length,
    keys,
    pairs: pairsOf(entry.pairs),
  };
}

/**
 * A version's leakage report, or null when it has none: a version
 * registered from the repository brings its own checks, or none.
 */
export function leakageReport(
  report: Readonly<Record<string, unknown>>,
): LeakageReportView | null {
  if (!isRecord(report.checks)) {
    return null;
  }
  const checks = Object.entries(report.checks).map(([name, value]) => ({
    ...findingOf(name, value),
    passed: isRecord(value) && value.passed === true,
  }));
  const reported = isRecord(report.reported)
    ? Object.entries(report.reported).map(([name, value]) =>
        findingOf(name, value),
      )
    : [];
  const compared = isRecord(report.compared) ? report.compared : {};
  return {
    passed: report.passed === true,
    checks,
    reported,
    registeredTestTexts: count(compared.registered_test_texts),
    trainedElsewhereTexts: count(compared.trained_elsewhere_texts),
    clearLines: count(compared.clear_lines),
    probeLines: count(compared.probe_lines),
  };
}

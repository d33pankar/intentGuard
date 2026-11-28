import { labelOf } from "@/lib/format";
import { count, isRecord, keysOf } from "./json";

/*
 * A dataset version as its page shows it (ADR-0028, ADR-0029): where it came
 * from, its counts, and what the cut left out.
 */

const SPLIT_NAMES: Readonly<Record<string, string>> = {
  train: "Train",
  val: "Validation",
  test: "Test",
};

export function splitName(split: string): string {
  return labelOf(SPLIT_NAMES, split);
}

const VERSION_SOURCES: Readonly<Record<string, string>> = {
  files: "Registered from the repository",
  annotation: "Cut from annotations",
};

/** Where a version came from: a folder of the repository, or annotations. */
export function versionSourceLabel(source: string): string {
  return labelOf(VERSION_SOURCES, source);
}

/** Why a cut leaves an example out (`services/versions.py`, `domain/splits.py`). */
export const EXCLUSION_REASONS = {
  duplicate: "Another example of the same communication entered first",
  conflicting_labels: "Tasks labelled the same communication differently",
  no_consent:
    "Neither training consent when labelled, nor received as synthetic data",
  text_purged: "Text removed by retention",
  text_changed: "Text changed since it was labelled",
  pin_conflict:
    "Pinned to a split its group could not keep; nothing pinned changes split",
  bridge:
    "New, and a near-duplicate of items settled in different splits; left out so they stay",
  // A multichannel cut's cases (slice 4.9, `services/case_versions.py`).
  case_too_large: "The case's window holds more than 50 communications",
  case_changed:
    "The case is not what was read: its texts changed after it was annotated",
  overlapping_case: "The case shares a text with a case taken before it",
} as const satisfies Record<string, string>;

export function exclusionReasonName(reason: string): string {
  return labelOf(EXCLUSION_REASONS, reason);
}

/** The examples a cut left out for one reason: how many, and the first keys. */
export interface Exclusion {
  reason: string;
  count: number;
  keys: string[];
}

/**
 * What a cut left out and why (`provenance.excluded`: per reason, the count
 * and the first keys). Empty when nothing was left out, or the version keeps
 * no record of it.
 */
export function versionExclusions(
  provenance: Readonly<Record<string, unknown>>,
): Exclusion[] {
  const excluded = provenance.excluded;
  if (!isRecord(excluded)) {
    return [];
  }
  return Object.entries(excluded).flatMap(([reason, value]) => {
    const n = isRecord(value) ? count(value.count) : null;
    return n !== null && n > 0 && isRecord(value)
      ? [{ reason, count: n, keys: keysOf(value.keys) }]
      : [];
  });
}

/** A version's counts by one dimension, as `[value, count]` pairs. */
export type CountRows = [string, number][];

export interface VersionCounts {
  items: number | null;
  split: CountRows;
  label: CountRows;
  scenario: CountRows;
  style: CountRows;
}

/** Splits read train, val, test; any other split the API adds, after them. */
const SPLIT_ORDER = ["train", "val", "test"];

function rowsOf(value: unknown): CountRows {
  if (!isRecord(value)) {
    return [];
  }
  return Object.entries(value).flatMap(([key, n]): CountRows => {
    const counted = count(n);
    return counted === null ? [] : [[key, counted]];
  });
}

function splitRank(split: string): number {
  const rank = SPLIT_ORDER.indexOf(split);
  return rank === -1 ? SPLIT_ORDER.length : rank;
}

/**
 * A version's counts (`scoring.dataset_files.canonical_manifest`): by split,
 * label, scenario and style. Blank scenarios and styles are not counted.
 */
export function versionCounts(
  counts: Readonly<Record<string, unknown>>,
): VersionCounts {
  return {
    items: count(counts.items),
    split: rowsOf(counts.split).sort(
      ([a], [b]) => splitRank(a) - splitRank(b) || a.localeCompare(b),
    ),
    label: rowsOf(counts.label),
    scenario: rowsOf(counts.scenario),
    style: rowsOf(counts.style),
  };
}

/**
 * The items a cut leaves out because their text is in a registered test
 * split while an earlier version trained or validated on them (ADR-0029):
 * how many, their share of the items considered, and the first keys. More
 * than a quarter refuses the cut (`dataset_stranded`).
 */
export interface Stranded {
  count: number;
  share: number;
  keys: string[];
}

export function strandedOf(value: Readonly<Record<string, unknown>>): Stranded {
  return {
    count: count(value.count) ?? 0,
    share: count(value.share) ?? 0,
    keys: keysOf(value.keys),
  };
}

/** The share of a version's items stranded above which a cut is refused. */
export const MAX_STRANDED_SHARE = 0.25;

/**
 * A dry run's refusal as the problem the cut would answer with, so the
 * dialog explains both alike: its code, title, detail and fields.
 */
export function refusalProblem(refusal: {
  code: string;
  title: string;
  detail: string;
  fields: Readonly<Record<string, string>>;
}) {
  return {
    success: false,
    error: {
      code: refusal.code,
      title: refusal.title,
      detail: refusal.detail,
      fields: Object.entries(refusal.fields).map(([field, message]) => ({
        field,
        message,
      })),
    },
  };
}

/**
 * What a multichannel version (slice 4.9) holds beyond its texts: its cases
 * by split and by case label (`counts`), and where its texts' own labels
 * came from (`provenance.text_labels`): how many are labelled, by source,
 * and the first keys of those left blank, of which some were labelled
 * differently by two tasks. Null for an intent version.
 */
export interface MultichannelParts {
  cases: number;
  texts: number | null;
  caseLabel: CountRows;
  splitCases: CountRows;
  textLabels: {
    labelled: number | null;
    sources: CountRows;
    unlabelled: { count: number; keys: string[] };
    conflicting: { count: number; keys: string[] };
  } | null;
}

function keyedCount(value: unknown): { count: number; keys: string[] } {
  return isRecord(value)
    ? { count: count(value.count) ?? 0, keys: keysOf(value.keys) }
    : { count: 0, keys: [] };
}

export function multichannelParts(
  counts: Readonly<Record<string, unknown>>,
  provenance: Readonly<Record<string, unknown>>,
): MultichannelParts | null {
  const cases = count(counts.cases) ?? count(provenance.cases);
  if (cases === null) {
    return null;
  }
  const labels = provenance.text_labels;
  const texts = isRecord(provenance.texts)
    ? count(provenance.texts.count)
    : null;
  return {
    cases,
    texts,
    caseLabel: rowsOf(counts.case_label),
    splitCases: rowsOf(counts.split_cases).sort(
      ([a], [b]) => splitRank(a) - splitRank(b) || a.localeCompare(b),
    ),
    textLabels: isRecord(labels)
      ? {
          labelled: count(labels.labelled),
          sources: rowsOf(labels.sources),
          unlabelled: keyedCount(labels.unlabelled),
          conflicting: keyedCount(labels.conflicting),
        }
      : null,
  };
}

const LABEL_SOURCES: Readonly<Record<string, string>> = {
  annotation_unanimous: "Two annotators agreed",
  annotation_adjudicated: "Adjudicated",
  review: "A reviewer's decision",
  override: "A reviewer's override",
  synthetic: "Generated",
};

/** Where a multichannel text's own label came from. */
export function labelSourceName(source: string): string {
  return labelOf(LABEL_SOURCES, source);
}

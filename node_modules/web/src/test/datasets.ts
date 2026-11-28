import type {
  AdjudicationOut,
  AgreementOut,
  AnnotatedCaseOut,
  AnnotatedTextOut,
  AnnotationItemDetailOut,
  AnnotationItemOut,
  AnnotationOut,
  AnnotationTaskOut,
  DatasetOut,
  DatasetVersionDetailOut,
  DatasetVersionPreviewOut,
  TaskProgressOut,
} from "@intentguard/api-client";

/*
 * Builders for annotation and dataset screens' tests (ADR-0029): API
 * payloads as the generated types describe them, with sensible defaults.
 */

/** A task's items by state; the total is their sum. */
export function progressOf(
  counts: Partial<Omit<TaskProgressOut, "total">> = {},
): TaskProgressOut {
  const states = {
    open: 0,
    agreed: 0,
    disputed: 0,
    adjudicated: 0,
    unavailable: 0,
    ...counts,
  };
  return {
    ...states,
    total: Object.values(states).reduce((sum, n) => sum + n, 0),
  };
}

/** An open task of four items, none read yet. */
export function task(
  overrides: Partial<AnnotationTaskOut> = {},
): AnnotationTaskOut {
  return {
    id: "t1",
    name: "November calls",
    kind: "communication",
    label_rule: "wts-v1",
    instructions: "Label the customer's interest in the offer.",
    status: "open",
    selection: {
      campaign_id: null,
      event_from: null,
      event_to: null,
      channel: null,
      not_in_other_task: true,
      sample_size: 4,
      seed: 0,
      matched: 9,
      chosen: 4,
    },
    created_by_display: "owner@lab.test",
    progress: progressOf({ open: 4 }),
    raw_agreement: { value: null, n: 0 },
    created_at: "2026-11-21T09:00:00Z",
    closed_at: null,
    ...overrides,
  };
}

export function annotation(
  overrides: Partial<AnnotationOut> = {},
): AnnotationOut {
  return {
    id: "a1",
    item_id: "i1",
    label: "INTERESTED",
    scenario: "",
    style: "",
    note: "",
    annotator_display: "owner@lab.test",
    annotator_role: "owner",
    created_at: "2026-11-21T10:00:00Z",
    ...overrides,
  };
}

export function adjudication(
  overrides: Partial<AdjudicationOut> = {},
): AdjudicationOut {
  return {
    id: "j1",
    item_id: "i1",
    label: "UNCERTAIN",
    scenario: "not_now",
    style: "",
    note: "",
    adjudicator_display: "owner@lab.test",
    adjudicator_role: "owner",
    created_at: "2026-11-21T12:00:00Z",
    ...overrides,
  };
}

/** A communication's text as an annotator reads it: its channel, its day and its words. */
export function annotatedText(
  overrides: Partial<AnnotatedTextOut> = {},
): AnnotatedTextOut {
  return {
    channel: "call",
    event_time: "2026-11-20T00:00:00Z",
    text: "Agent: Shall I send the details?\nCustomer: Maybe after the festival.",
    has_text: true,
    masked: false,
    ...overrides,
  };
}

/** An item as an annotator reads it: the text, never another person's label. */
export function itemDetail(
  overrides: Partial<AnnotationItemDetailOut> = {},
): AnnotationItemDetailOut {
  return {
    id: "i1",
    task_id: "t1",
    kind: "communication",
    position: 1,
    state: "open",
    annotation_count: 0,
    // The text alone: no id that could lead to the communication (blind).
    communication: annotatedText(),
    case: null,
    added_by_you: false,
    mine: null,
    annotations: [],
    adjudication: null,
    ...overrides,
  };
}

/** An open case task (slice 4.9): created empty, labelled under the case rule. */
export function caseTask(
  overrides: Partial<AnnotationTaskOut> = {},
): AnnotationTaskOut {
  return task({
    id: "t-case",
    name: "October cases",
    kind: "case",
    label_rule: "wts-case-rule-1",
    instructions: "",
    selection: {},
    progress: progressOf({ open: 2 }),
    ...overrides,
  });
}

/**
 * A case as an annotator reads it: October's window, a call, an email and a
 * form in time order, the email purged; its channel, time and words alone.
 */
export function caseOf(
  overrides: Partial<AnnotatedCaseOut> = {},
): AnnotatedCaseOut {
  return {
    window_id: "2026-10",
    window_start: "2026-10-01T00:00:00Z",
    window_end: "2026-11-01T00:00:00Z",
    // Opaque: what the reading sends back (slice 4.9).
    texts_digest: "d".repeat(64),
    texts: [
      {
        channel: "call",
        event_time: "2026-10-03T10:00:00Z",
        text: "Agent: Shall I send the forms?\nCustomer: Yes, send them and call me Tuesday at 3.",
        has_text: true,
        masked: false,
      },
      {
        channel: "email",
        event_time: "2026-10-09T08:15:00Z",
        text: null,
        has_text: false,
        masked: false,
      },
      {
        channel: "form",
        event_time: "2026-10-20T17:45:00Z",
        text: "Agent: Anything else?\nCustomer: Please call me on [phone] after the festival.",
        has_text: true,
        masked: true,
      },
    ],
    ...overrides,
  };
}

/** A case item as an annotator reads it: the case alone, never a label, score or id. */
export function caseItemDetail(
  overrides: Partial<AnnotationItemDetailOut> = {},
): AnnotationItemDetailOut {
  return itemDetail({
    id: "ci1",
    task_id: "t-case",
    kind: "case",
    // Its rank in the task's reading order, 1 to n (slice 4.9).
    position: 1,
    communication: null,
    case: caseOf(),
    ...overrides,
  });
}

/** A case item of a task's list: its window, no customer or campaign id. */
export function caseItem(
  overrides: Partial<AnnotationItemOut> = {},
): AnnotationItemOut {
  return disputedItem({
    id: "ci1",
    task_id: "t-case",
    kind: "case",
    position: 1,
    state: "open",
    added_by_display: "owner@lab.test",
    // Annotators never see when a case was added.
    created_at: null,
    updated_at: null,
    annotation_count: 0,
    annotations: [],
    window_id: "2026-10",
    window_start: "2026-10-01T00:00:00Z",
    window_end: "2026-11-01T00:00:00Z",
    ...overrides,
  });
}

/** A disputed item of a task's list, with both readings. */
export function disputedItem(
  overrides: Partial<AnnotationItemOut> = {},
): AnnotationItemOut {
  return {
    id: "i2",
    task_id: "t1",
    kind: "communication",
    position: 2,
    state: "disputed",
    annotation_count: 2,
    annotations: [
      annotation({ id: "a2", item_id: "i2", label: "INTERESTED" }),
      annotation({
        id: "a3",
        item_id: "i2",
        label: "DISENGAGED",
        annotator_display: "reviewer@lab.test",
        annotator_role: "reviewer",
      }),
    ],
    adjudication: null,
    added_by_display: null,
    window_id: null,
    window_start: null,
    window_end: null,
    created_at: "2026-11-21T09:00:00Z",
    updated_at: "2026-11-21T11:00:00Z",
    ...overrides,
  };
}

/** Two items read twice by two annotators: one agreed, one disputed. */
export function agreementOf(
  overrides: Partial<AgreementOut> = {},
): AgreementOut {
  return {
    task_id: "t1",
    items: 2,
    annotators: 2,
    raw: { value: 0.5, n: 2 },
    kappa: [
      {
        annotator_a: "u1",
        annotator_a_display: "owner@lab.test",
        annotator_b: "u2",
        annotator_b_display: "reviewer@lab.test",
        value: 0,
        n: 2,
        observed: 0.5,
        expected: 0.5,
      },
    ],
    alpha: { value: -0.2, n: 2 },
    confusion: {
      labels: ["INTERESTED", "UNCERTAIN", "DISENGAGED"],
      matrix: [
        [1, 0, 1],
        [0, 0, 0],
        [0, 0, 0],
      ],
      n: 2,
    },
    ...overrides,
  };
}

export function dataset(overrides: Partial<DatasetOut> = {}): DatasetOut {
  return {
    id: "ds1",
    name: "intent-calls",
    task: "intent",
    label_rule: "wts-v1",
    case_label_rule: "",
    description: "",
    is_project: false,
    created_at: "2026-11-21T08:00:00Z",
    ...overrides,
  };
}

const SHA = (digit: string) => digit.repeat(64);

/** The checks a cut must pass, in `domain/leakage.py`'s order (`CHECKS`). */
export const BACKEND_CHECKS = [
  "same_text_in_two_splits",
  "near_duplicates_across_splits",
  "group_in_two_splits",
  "train_or_val_in_a_registered_test_split",
  "test_in_another_datasets_train_or_val",
  "clear_corpus_in_val_or_test",
  "probe_corpus_in_train_or_val",
] as const;

/** The finding reported beside them, which refuses nothing (`CONTAINED`). */
export const BACKEND_FINDINGS = ["contained_texts_across_splits"] as const;

/** Why a cut leaves an example out (`services/versions.py`, `domain/splits.py`). */
export const BACKEND_EXCLUSIONS = [
  "duplicate",
  "conflicting_labels",
  "no_consent",
  "text_purged",
  "text_changed",
  "pin_conflict",
  "bridge",
  // A multichannel cut's own (slice 4.9, `services/case_versions.py`); it
  // emits `duplicate`, `conflicting_labels`, `no_consent` and `text_purged` too.
  "case_too_large",
  "case_changed",
  "overlapping_case",
] as const;

/**
 * A leakage report as `LeakageReport.as_json` writes it: every check passed
 * and nothing reported, unless `checks` or `reported` say otherwise.
 */
export function leakageReportOf({
  checks = {},
  reported = {},
}: {
  checks?: Record<
    string,
    { count: number; keys: string[]; pairs?: string[][] }
  >;
  reported?: Record<
    string,
    { count: number; keys: string[]; pairs: string[][] }
  >;
} = {}): Record<string, unknown> {
  const all = Object.fromEntries(
    BACKEND_CHECKS.map((name) => {
      const failed = checks[name];
      const entry = {
        passed: !failed || failed.count === 0,
        count: failed?.count ?? 0,
        keys: failed?.keys ?? [],
        ...(name === "near_duplicates_across_splits"
          ? { pairs: failed?.pairs ?? [] }
          : {}),
      };
      return [name, entry];
    }),
  );
  return {
    passed: Object.values(all).every((check) => check.passed),
    checks: all,
    reported: Object.fromEntries(
      BACKEND_FINDINGS.map((name) => [
        name,
        reported[name] ?? { count: 0, keys: [], pairs: [] },
      ]),
    ),
    compared: {
      registered_test_texts: 120,
      trained_elsewhere_texts: 30,
      clear_lines: 22,
      probe_lines: 12,
    },
  };
}

/** A version cut from annotations: two items, every leakage check passed. */
export function versionDetail(
  overrides: Partial<DatasetVersionDetailOut> = {},
): DatasetVersionDetailOut {
  return {
    id: "v1",
    dataset_id: "ds1",
    dataset_name: "intent-calls",
    version: 1,
    source: "annotation",
    source_path: "",
    item_count: 2,
    provisional: false,
    manifest_sha256: SHA("a"),
    content_sha256: SHA("b"),
    parent_id: null,
    note: "",
    created_at: "2026-11-21T13:00:00Z",
    manifest: {},
    counts: {
      items: 2,
      split: { test: 1, train: 1 },
      label: { DISENGAGED: 1, INTERESTED: 1 },
      split_label: { test: { INTERESTED: 1 }, train: { DISENGAGED: 1 } },
      scenario: { not_now: 1 },
      style: {},
      channel: { call: 2 },
    },
    file_checksums: {},
    provenance: {},
    // As `domain/leakage.py`'s `LeakageReport.as_json` writes it.
    leakage_report: leakageReportOf(),
    ...overrides,
  };
}

/** A problem envelope as the API answers a refused write. */
export function refused(
  code: string,
  detail: string,
  fields?: { field: string; message: string }[],
) {
  return { success: false, error: { code, title: "Refused", detail, fields } };
}

/**
 * A dry run of a cut (`dataset_versions_preview`): three items, one per
 * split, one example left out for consent, nothing stranded, every leakage
 * check passed, no refusal.
 */
export function previewOf(
  overrides: Partial<DatasetVersionPreviewOut> = {},
): DatasetVersionPreviewOut {
  return {
    item_count: 3,
    counts: {
      items: 3,
      split: { train: 1, val: 1, test: 1 },
      label: { INTERESTED: 2, DISENGAGED: 1 },
      scenario: {},
      style: {},
    },
    excluded: { no_consent: { count: 1, keys: ["k9"] } },
    stranded: { count: 0, share: 0, keys: [] },
    leakage_report: leakageReportOf(),
    refusal: null,
    ...overrides,
  };
}

import type {
  BatchOut,
  BatchProgressOut,
  BatchRecordOut,
  RecordCountsOut,
  ScoringCountsOut,
} from "@intentguard/api-client";

/** Records by outcome, none unless `counts` says so. */
export function recordCounts(
  counts: Partial<RecordCountsOut> = {},
): RecordCountsOut {
  return {
    pending: 0,
    created: 0,
    duplicate: 0,
    rejected: 0,
    identity_conflict: 0,
    failed: 0,
    cancelled: 0,
    ...counts,
  };
}

/** The batch's communications by scoring status, none unless `counts` says so. */
export function scoringCounts(
  counts: Partial<ScoringCountsOut> = {},
): ScoringCountsOut {
  return { pending: 0, scored: 0, failed: 0, skipped: 0, ...counts };
}

/**
 * A batch's progress from its records' outcomes and its communications'
 * scoring: the total is every record, and every record but the pending ones
 * is settled, as the API counts them.
 */
export function progressOf(
  records: Partial<RecordCountsOut> = {},
  scoring: Partial<ScoringCountsOut> = {},
): BatchProgressOut {
  const counts = recordCounts(records);
  const total = Object.values(counts).reduce((sum, n) => sum + n, 0);
  return {
    records: counts,
    scoring: scoringCounts(scoring),
    settled: total - counts.pending,
    total,
  };
}

/**
 * A batch as the API returns it (ADR-0025): a JSONL file of four records
 * uploaded by the owner into the Gold Card's default campaign, all four
 * still pending, with nothing else recorded beyond what `fields` says.
 */
export function batch(fields: Partial<BatchOut> = {}): BatchOut {
  const progress = fields.progress ?? progressOf({ pending: 4 });
  return {
    id: "b1",
    name: "November calls",
    source: "upload",
    format: "jsonl",
    status: "processing",
    source_name: "november-calls.jsonl",
    record_count: progress.total,
    defaults: { campaign_id: "c1", model: "baseline" },
    actor_display: "owner@lab.test",
    error: "",
    created_at: "2026-11-21T10:30:00Z",
    finalized_at: "2026-11-21T10:30:01Z",
    completed_at: null,
    cancelled_at: null,
    progress,
    ...fields,
  };
}

/**
 * A record as the API lists it: the first line of a JSONL file, still
 * pending, with nothing else recorded beyond what `fields` says.
 */
export function batchRecord(
  fields: Partial<BatchRecordOut> = {},
): BatchRecordOut {
  return {
    id: `r${fields.position ?? 1}`,
    position: 1,
    line: fields.position ?? 1,
    member: "",
    outcome: "pending",
    communication_id: null,
    conflict_id: null,
    error_code: "",
    errors: [],
    error: "",
    attempts: 0,
    finished_at: null,
    ...fields,
  };
}

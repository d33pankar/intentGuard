import type {
  BatchFormat,
  BatchOut,
  BatchProgressOut,
  BatchRecordOut,
  BatchSource,
  BatchStatus,
  RecordCountsOut,
  RecordOutcome,
  ScoringCountsOut,
} from "@intentguard/api-client";
import { percentOf, titleCase } from "@/lib/format";

/**
 * Batches of communications as the screens show them (ADR-0025). The API is
 * the authority (`communications/models.py`, `domain/batch_files.py`); these
 * mirror its vocabulary, its file format and its limits, so a filter can
 * offer the values, a pill can tell a live batch from a finished one, and the
 * upload form can say what is wrong with a file before sending it.
 */

/** Where a batch stands, in the API's order. */
export const BATCH_STATUSES = [
  "open",
  "processing",
  "completed",
  "cancelled",
  "expired",
  "failed",
] as const satisfies readonly BatchStatus[];

const STATUS_LABELS: Readonly<Record<BatchStatus, string>> = {
  open: "Open",
  processing: "Processing",
  completed: "Completed",
  cancelled: "Cancelled",
  expired: "Expired",
  failed: "Failed",
};

/**
 * The statuses a batch never leaves: every record is final (or was given up)
 * and the event stream ends. A completed batch has every communication it
 * created scored, skipped or failed too.
 */
const TERMINAL_STATUSES: ReadonlySet<string> = new Set<BatchStatus>([
  "completed",
  "cancelled",
  "expired",
  "failed",
]);

/** Where a batch came from: the JSON API, a file uploaded here, or the inbox (3.3). */
export const BATCH_SOURCES = [
  "api",
  "upload",
  "discovery",
] as const satisfies readonly BatchSource[];

const SOURCE_LABELS: Readonly<Record<BatchSource, string>> = {
  api: "API",
  upload: "Upload",
  discovery: "Inbox",
};

/** How a batch's records arrived: JSON requests, or a file of one of four kinds. */
const FORMAT_LABELS: Readonly<Record<BatchFormat, string>> = {
  json: "JSON",
  jsonl: "JSONL",
  csv: "CSV",
  zip: "ZIP",
  // A read of the inbox's loose transcripts, one batch for all (ADR-0027).
  txt: "Text files",
};

/** What a record came to, in the API's order. */
export const RECORD_OUTCOMES = [
  "pending",
  "created",
  "duplicate",
  "rejected",
  "identity_conflict",
  "failed",
  "cancelled",
] as const satisfies readonly RecordOutcome[];

const OUTCOME_LABELS: Readonly<Record<RecordOutcome, string>> = {
  pending: "Pending",
  created: "Created",
  duplicate: "Duplicate",
  rejected: "Rejected",
  identity_conflict: "Identity conflict",
  failed: "Failed",
  cancelled: "Cancelled",
};

/** Where the communications a batch created stand in scoring, in the API's order. */
export const SCORING_STATUSES = [
  "pending",
  "scored",
  "failed",
  "skipped",
] as const satisfies readonly (keyof ScoringCountsOut)[];

const SCORING_LABELS: Readonly<Record<keyof ScoringCountsOut, string>> = {
  pending: "Waiting to be scored",
  scored: "Scored",
  failed: "Failed",
  skipped: "Skipped",
};

/** A value's label from `labels`, else its words: the API may add values first. */
function labelOf(
  labels: Readonly<Record<string, string>>,
  value: string,
): string {
  return Object.hasOwn(labels, value) ? labels[value] : titleCase(value);
}

export function batchStatusLabel(status: string): string {
  return labelOf(STATUS_LABELS, status);
}

export function batchSourceLabel(source: string): string {
  return labelOf(SOURCE_LABELS, source);
}

export function batchFormatLabel(format: string): string {
  return labelOf(FORMAT_LABELS, format);
}

/**
 * Who created a batch, as the screens name them: the member or key it acts
 * for, or "Inbox" for one that discovery found (ADR-0027), which acts as
 * the system.
 */
export function batchCreator(
  batch: Pick<BatchOut, "source" | "actor_display">,
): string {
  if (batch.source === "discovery") {
    return batchSourceLabel(batch.source);
  }
  return batch.actor_display || "—";
}

export function recordOutcomeLabel(outcome: string): string {
  return labelOf(OUTCOME_LABELS, outcome);
}

export function scoringStatusLabel(status: string): string {
  return labelOf(SCORING_LABELS, status);
}

/** Whether a batch has ended: completed, cancelled, expired or failed. */
export function isTerminal(status: string): boolean {
  return TERMINAL_STATUSES.has(status);
}

/**
 * Whether a batch may still change on screen: until it ends, and a cancelled
 * batch until the communications it had created are scored. The API's event
 * stream follows a batch that long, then sends `end`.
 */
export function isLive(batch: Pick<BatchOut, "status" | "progress">): boolean {
  if (!isTerminal(batch.status)) {
    return true;
  }
  return batch.status === "cancelled" && batch.progress.scoring.pending > 0;
}

/** What a retry of a batch's failures would take up again (ADR-0026). */
export interface RetryCounts {
  /** Records that failed after their retries. */
  failed: number;
  /** Records refused as identity conflicts: resolved in the review queue first. */
  conflicts: number;
  /** Communications the batch created whose scoring failed. */
  scoring: number;
}

export function retryCounts(progress: BatchProgressOut): RetryCounts {
  return {
    failed: progress.records.failed,
    conflicts: progress.records.identity_conflict,
    scoring: progress.scoring.failed,
  };
}

/**
 * Whether a batch's failures can be retried: a processing or completed
 * batch with a failed record, a record refused as an identity conflict, or
 * a communication whose scoring failed. (Records whose text retention
 * removed are counted too; the API takes up only those that kept it.)
 */
export function canRetry(
  batch: Pick<BatchOut, "status" | "progress">,
): boolean {
  if (batch.status !== "processing" && batch.status !== "completed") {
    return false;
  }
  const { failed, conflicts, scoring } = retryCounts(batch.progress);
  return failed + conflicts + scoring > 0;
}

/**
 * What a retry would take up, in one sentence: "1 record failed; 2 records
 * are identity conflicts; 1 communication was not scored."
 */
export function retrySummary(counts: RetryCounts): string {
  const parts = [
    counts.failed > 0
      ? counted(counts.failed, "record failed", "records failed")
      : null,
    counts.conflicts > 0
      ? counted(
          counts.conflicts,
          "record is an identity conflict",
          "records are identity conflicts",
        )
      : null,
    counts.scoring > 0
      ? counted(
          counts.scoring,
          "communication was not scored",
          "communications were not scored",
        )
      : null,
  ].filter((part) => part !== null);
  return parts.length > 0 ? `${parts.join("; ")}.` : "Nothing failed.";
}

/** Whether a batch can still be stopped: while it takes records or while they are ingested. */
export function isCancellable(status: string): boolean {
  return status === "open" || status === "processing";
}

/** When a batch was created, as its fallback name reads it: "Nov 21, 2026, 10:30 AM". */
function createdOn(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime())
    ? iso
    : date.toLocaleString(undefined, {
        dateStyle: "medium",
        timeStyle: "short",
      });
}

/**
 * A batch as people tell it apart: the name its creator gave, else when it
 * was created ("Batch of Nov 21, 2026, 10:30 AM"). A file's name is never a
 * batch's name: it is shown beside it, and may be masked or purged.
 */
export function batchName(
  batch: Pick<BatchOut, "name" | "created_at">,
): string {
  const name = batch.name.trim();
  return name || `Batch of ${createdOn(batch.created_at)}`;
}

/** The API's largest page (`core/pagination.py`): the batch screens read 200 at a time. */
export const BATCH_PAGE_SIZE = 200;

/**
 * How many loaded pages a list reads again while a batch works. Reading an
 * infinite list again reads every page it holds, one after another, and a
 * member's reads are metered (300 a minute); a list holding more waits for
 * the batch to settle, when it is read again whole.
 */
export const LIVE_REFRESH_PAGES = 2;

/**
 * How often a list that follows batches at work (the batches list, a
 * batch's communications) is read again while one of them is live.
 */
export const LIVE_LIST_POLL_MS = 5000;

/** Whether a cached infinite list is small enough to read again while a batch works. */
export function refreshesLive(
  data: { pages?: readonly unknown[] } | undefined,
): boolean {
  return (data?.pages?.length ?? 0) <= LIVE_REFRESH_PAGES;
}

/**
 * A batch as a sentence mentions it: "batch November calls", or, without a
 * name, "a batch of Nov 21, 2026, 10:30 AM".
 */
export function batchMention(
  batch: Pick<BatchOut, "name" | "created_at">,
): string {
  const name = batch.name.trim();
  return name ? `batch ${name}` : `a batch of ${createdOn(batch.created_at)}`;
}

/** A batch's page. */
export function batchHref(batchId: string): string {
  return `/batches/${encodeURIComponent(batchId)}`;
}

/** The communications list narrowed to the ones a batch created. */
export function batchCommunicationsHref(batchId: string): string {
  return `/communications?batch=${encodeURIComponent(batchId)}`;
}

/**
 * How many of a batch's records are settled, as a whole percentage of the
 * records staged: 100 only once every record is, and 0 for a batch without
 * records.
 */
export function settledPercent(
  progress: Pick<BatchProgressOut, "settled" | "total">,
): number {
  return percentOf(progress.settled, progress.total);
}

/** A batch's settled records out of those staged, as the list reads them: "3 / 4". */
export function settledText(
  progress: Pick<BatchProgressOut, "settled" | "total">,
): string {
  return `${progress.settled.toLocaleString("en")} / ${progress.total.toLocaleString("en")}`;
}

/** A count with the word for one or for more: "1 record", "1,200 records". */
export function counted(count: number, one: string, more: string): string {
  return `${count.toLocaleString("en")} ${count === 1 ? one : more}`;
}

/**
 * The batch a link to the communications list names (`?batch=<id>`): its
 * first value, trimmed, or null. The API checks the id itself.
 */
export function batchParam(
  value: string | string[] | undefined,
): string | null {
  const first = (Array.isArray(value) ? value[0] : value)?.trim() ?? "";
  return first === "" ? null : first;
}

/** The record counts the batches list shows, with the words for one and for more. */
export const LISTED_COUNTS = [
  { key: "created", one: "created", more: "created" },
  { key: "duplicate", one: "duplicate", more: "duplicates" },
  { key: "rejected", one: "rejected", more: "rejected" },
  { key: "identity_conflict", one: "conflict", more: "conflicts" },
  { key: "failed", one: "failed", more: "failed" },
] as const satisfies readonly {
  key: keyof RecordCountsOut;
  one: string;
  more: string;
}[];

/** The counts a batch's outcome is told with: the listed ones, and records cancelled. */
const SUMMARY_COUNTS = [
  ...LISTED_COUNTS,
  { key: "cancelled", one: "cancelled", more: "cancelled" },
] as const;

/**
 * What a batch came to, in one sentence, its counts of nothing left out:
 * "Completed: 2 created, 1 duplicate, 1 rejected."
 */
export function outcomeSummary(
  batch: Pick<BatchOut, "status" | "progress">,
): string {
  const records = batch.progress.records;
  const parts = SUMMARY_COUNTS.filter(({ key }) => records[key] > 0).map(
    ({ key, one, more }) => counted(records[key], one, more),
  );
  return `${batchStatusLabel(batch.status)}: ${parts.length > 0 ? parts.join(", ") : "no records"}.`;
}

/**
 * Where a record started in its file: the zip member it was read from, or
 * its line in a CSV or JSONL file (a CSV's header is line 1). Records sent as
 * JSON have neither, and a purged member name is empty.
 */
export function recordOrigin(
  record: Pick<BatchRecordOut, "line" | "member">,
): string {
  if (record.member) {
    return record.member;
  }
  return record.line === null ? "—" : `Line ${record.line}`;
}

/**
 * Communication import format v1: the columns of a `.csv` or `.jsonl` batch
 * file, in the order the template lists them. A mirror of `COLUMNS` in the
 * API's `domain/batch_files.py`, which is the authority; `text` is the only
 * one required.
 */
export const BATCH_COLUMNS = [
  "text",
  "channel",
  "product_code",
  "product_id",
  "campaign_id",
  "event_time",
  "date_of_call",
  "mid",
  "phone",
  "email",
  "full_name",
  "address",
  "interaction_ref",
  "idempotency_key",
  "model",
  "prompt_style",
] as const;

/** The files the API reads (`domain/batch_files.py`): their types, size and records. */
export const BATCH_FILE_TYPES = [".jsonl", ".csv", ".zip"] as const;
export const BATCH_MAX_MIB = 50;
export const BATCH_MAX_BYTES = BATCH_MAX_MIB * 1024 * 1024;
export const BATCH_MAX_RECORDS = 10_000;
/** The longest name a batch takes. */
export const BATCH_NAME_MAX_CHARS = 200;

/** What the template downloads as. */
export const BATCH_TEMPLATE_FILENAME = "communications-template.csv";

/**
 * The CSV template, the format's header alone, as a data URL: the link
 * builds the file in the browser, so it always matches `BATCH_COLUMNS`.
 */
export const BATCH_TEMPLATE_HREF = `data:text/csv;charset=utf-8,${encodeURIComponent(
  `${BATCH_COLUMNS.join(",")}\n`,
)}`;

/**
 * What keeps a file from being uploaded, as far as its name and size tell,
 * or null. The API reads the header, the members and the records; only it
 * can say whether those are right.
 */
export function batchFileProblem(
  file: Pick<File, "name" | "size">,
): string | null {
  const name = file.name.toLowerCase();
  if (!BATCH_FILE_TYPES.some((suffix) => name.endsWith(suffix))) {
    return "Choose a .jsonl, .csv or .zip file";
  }
  if (file.size > BATCH_MAX_BYTES) {
    return `The file exceeds ${BATCH_MAX_MIB} MiB`;
  }
  return null;
}

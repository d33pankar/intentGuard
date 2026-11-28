import type {
  CampaignContactMetricsOut,
  ContactImportOut,
  RowProblemOut,
} from "@intentguard/api-client";
import { titleCase } from "@/lib/format";

/**
 * Contact attempts as the screens show them (ADR-0020). The API is the
 * authority (`domain/contacts.py`, `contacts/services.py`); these mirror its
 * vocabulary, its import format and the one outcome that counts as contact,
 * so a filter can offer the values, a badge can tell contact from a try, and
 * the import form can say what is wrong with a file before sending it.
 */

/** How an attempt reached out to the customer, in the API's order. */
export const CONTACT_CHANNELS = [
  "call",
  "email",
  "sms",
  "chat",
  "visit",
] as const;

export type ContactChannel = (typeof CONTACT_CHANNELS)[number];

/**
 * What an attempt came to, in the API's order. Only `connected`, a two-way
 * exchange, counts as contact; every other outcome is a failed attempt.
 */
export const CONTACT_OUTCOMES = [
  "connected",
  "no_answer",
  "busy",
  "declined",
  "voicemail",
  "unreachable",
  "wrong_number",
] as const;

export type ContactOutcome = (typeof CONTACT_OUTCOMES)[number];

const CHANNEL_LABELS: Readonly<Record<ContactChannel, string>> = {
  call: "Call",
  email: "Email",
  sms: "SMS",
  chat: "Chat",
  visit: "Visit",
};

const OUTCOME_LABELS: Readonly<Record<ContactOutcome, string>> = {
  connected: "Connected",
  no_answer: "No answer",
  busy: "Busy",
  declined: "Declined",
  voicemail: "Voicemail",
  unreachable: "Unreachable",
  wrong_number: "Wrong number",
};

/** Where an attempt came from: the JSON endpoint or a file import. */
const SOURCE_LABELS: Readonly<Record<string, string>> = {
  api: "API",
  import: "Import",
};

/** A value's label from `labels`, else its words: the API may add values first. */
function labelOf(
  labels: Readonly<Record<string, string>>,
  value: string,
): string {
  return Object.hasOwn(labels, value) ? labels[value] : titleCase(value);
}

export function channelLabel(channel: string): string {
  return labelOf(CHANNEL_LABELS, channel);
}

export function outcomeLabel(outcome: string): string {
  return labelOf(OUTCOME_LABELS, outcome);
}

export function attemptSourceLabel(source: string): string {
  return labelOf(SOURCE_LABELS, source);
}

/** Whether an outcome counts as contact: only a connected attempt does. */
export function isContact(outcome: string | null | undefined): boolean {
  return outcome === "connected";
}

const SECONDS_PER_MINUTE = 60;
const SECONDS_PER_HOUR = 3600;

function twoDigits(value: number): string {
  return String(value).padStart(2, "0");
}

/**
 * How long an attempt lasted, as a call timer reads it: "02:05" under an
 * hour, "1:02:05" from an hour on, and "—" when the source gave no duration.
 */
export function formatAttemptDuration(
  seconds: number | null | undefined,
): string {
  if (
    seconds === null ||
    seconds === undefined ||
    !Number.isFinite(seconds) ||
    seconds < 0
  ) {
    return "—";
  }
  const whole = Math.floor(seconds);
  const hours = Math.floor(whole / SECONDS_PER_HOUR);
  const minutes = Math.floor((whole % SECONDS_PER_HOUR) / SECONDS_PER_MINUTE);
  const rest = twoDigits(whole % SECONDS_PER_MINUTE);
  return hours === 0
    ? `${twoDigits(minutes)}:${rest}`
    : `${hours}:${twoDigits(minutes)}:${rest}`;
}

/**
 * A campaign's attempts split into those that reached the customer and the
 * failed ones: "1 successful · 3 failed".
 */
export function attemptsBreakdown(
  metrics: Pick<
    CampaignContactMetricsOut,
    "attempts_successful" | "attempts_failed"
  >,
): string {
  return `${metrics.attempts_successful} successful · ${metrics.attempts_failed} failed`;
}

/** Import format v1: the columns of a `.csv` or `.jsonl` file, in this order. */
export const IMPORT_COLUMNS = [
  "event_id",
  "occurred_at",
  "channel",
  "outcome",
  "mid",
  "phone",
  "email",
  "full_name",
  "product_code",
  "campaign_id",
  "duration_seconds",
  "agent_ref",
] as const;

/** The CSV template served from `public/`: the header and one example row. */
export const IMPORT_TEMPLATE_PATH = "/contact-attempts-template.csv";

/** The files the API reads (`core/tabular.py`): their types, size and rows. */
export const IMPORT_FILE_TYPES = [".csv", ".jsonl"] as const;
export const IMPORT_MAX_MIB = 10;
export const IMPORT_MAX_BYTES = IMPORT_MAX_MIB * 1024 * 1024;
export const IMPORT_MAX_ROWS = 10_000;

/**
 * What keeps a file from being imported, as far as its name and size tell,
 * or null. The API reads the header and counts the rows; only it can say
 * whether those are right.
 */
export function importFileProblem(
  file: Pick<File, "name" | "size">,
): string | null {
  const name = file.name.toLowerCase();
  if (!IMPORT_FILE_TYPES.some((suffix) => name.endsWith(suffix))) {
    return "Choose a .csv or .jsonl file";
  }
  if (file.size > IMPORT_MAX_BYTES) {
    return `The file exceeds ${IMPORT_MAX_MIB} MiB`;
  }
  return null;
}

/** What a record of an import came to, in the report's order. */
export const ROW_STATUSES = [
  "created",
  "duplicate",
  "event_conflict",
  "identity_conflict",
  "rejected",
] as const;

export type RowStatus = (typeof ROW_STATUSES)[number];

const ROW_STATUS_LABELS: Readonly<Record<RowStatus, string>> = {
  created: "Created",
  duplicate: "Duplicate",
  event_conflict: "Event conflict",
  identity_conflict: "Identity conflict",
  rejected: "Rejected",
};

export function rowStatusLabel(status: string): string {
  return labelOf(ROW_STATUS_LABELS, status);
}

/** One of a record's problems as a line of the report: "field: message". */
export function problemLine(problem: RowProblemOut): string {
  return `${problem.field}: ${problem.message}`;
}

/** The counts of a report besides those created, with the words for one and for more. */
const OTHER_COUNTS = [
  ["duplicates", "duplicate", "duplicates"],
  ["event_conflicts", "event conflict", "event conflicts"],
  ["identity_conflicts", "identity conflict", "identity conflicts"],
  ["rejected", "rejected", "rejected"],
] as const;

function counted(count: number, one: string, more: string): string {
  return `${count.toLocaleString("en")} ${count === 1 ? one : more}`;
}

/**
 * What an import came to, in one sentence for the status line beside the
 * button: how many rows were read, how many created, and every other count
 * that is not zero. "4 rows: 0 created, 4 duplicates."
 */
export function importSummary(
  report: Pick<
    ContactImportOut,
    | "total"
    | "created"
    | "duplicates"
    | "event_conflicts"
    | "identity_conflicts"
    | "rejected"
  >,
): string {
  if (report.total === 0) {
    return "The file holds no rows.";
  }
  const others = OTHER_COUNTS.filter(([key]) => report[key] > 0).map(
    ([key, one, more]) => counted(report[key], one, more),
  );
  const parts = [`${report.created.toLocaleString("en")} created`, ...others];
  return `${counted(report.total, "row", "rows")}: ${parts.join(", ")}.`;
}

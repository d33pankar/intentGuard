import {
  type ExportsContactAttemptsData,
  type ExportsCustomerStatusData,
  type ExportsDecisionsData,
  exportsContactAttempts,
  exportsCustomerStatus,
  exportsDecisions,
} from "@intentguard/api-client";
import { configureBrowserClient } from "@/lib/api/client";
import { problemCode, problemMessage } from "@/lib/api/errors";
import { filenameFrom, saveBlob } from "@/lib/download";

/**
 * Exports (ADR-0023): decisions, customer-campaign status rows and contact
 * attempts as a file. The API builds and names the file and records each
 * download in the audit trail; a screen sends the filters it shows. Owners,
 * admins and analysts export (`data.export`).
 */

/** CSV for a spreadsheet; JSON Lines, the lossless form. */
export const EXPORT_FORMATS = ["csv", "jsonl"] as const;

export type ExportFormat = (typeof EXPORT_FORMATS)[number];

const FORMAT_LABELS: Readonly<Record<ExportFormat, string>> = {
  csv: "CSV",
  jsonl: "JSONL",
};

export function formatLabel(format: ExportFormat): string {
  return FORMAT_LABELS[format];
}

/** What each kind of export can be narrowed to: its endpoint's query, the format aside. */
export interface ExportFilters {
  decisions: Omit<NonNullable<ExportsDecisionsData["query"]>, "format">;
  "customer-status": Omit<
    NonNullable<ExportsCustomerStatusData["query"]>,
    "format"
  >;
  "contact-attempts": Omit<
    NonNullable<ExportsContactAttemptsData["query"]>,
    "format"
  >;
}

export type ExportKind = keyof ExportFilters;

type ExportQuery<Kind extends ExportKind> = ExportFilters[Kind] & {
  format: ExportFormat;
};

/** What the SDK resolves a download to: the file or the API's problem, and the response. */
interface ExportResult {
  data?: Blob;
  error?: unknown;
  response?: Response;
}

/**
 * Each kind's generated SDK function, on the shared browser client. The body
 * is the file itself, never the JSON envelope, so it is read as a blob.
 */
const DOWNLOADS: {
  readonly [Kind in ExportKind]: (
    query: ExportQuery<Kind>,
  ) => Promise<ExportResult>;
} = {
  decisions: (query) =>
    exportsDecisions({
      client: configureBrowserClient(),
      query,
      parseAs: "blob",
    }),
  "customer-status": (query) =>
    exportsCustomerStatus({
      client: configureBrowserClient(),
      query,
      parseAs: "blob",
    }),
  "contact-attempts": (query) =>
    exportsContactAttempts({
      client: configureBrowserClient(),
      query,
      parseAs: "blob",
    }),
};

/**
 * Downloads an export in `format` and saves it under the name the API gave
 * it (`intentguard-<kind>-<org>-<time>.<format>`), or `intentguard-<kind>.<format>`
 * when the response names none. A refused download throws an Error whose
 * message says what to do about it (`exportProblem`).
 */
export async function downloadExport<Kind extends ExportKind>(
  kind: Kind,
  filters: ExportFilters[Kind],
  format: ExportFormat,
): Promise<void> {
  const { data, error, response } = await DOWNLOADS[kind]({
    ...filters,
    format,
  });
  if (data === undefined) {
    throw new Error(exportProblem(error, response));
  }
  saveBlob(data, filenameFrom(response, `intentguard-${kind}.${format}`));
}

const SECONDS_PER_MINUTE = 60;

/** Whole minutes until the API takes another export: `Retry-After` in seconds, else null. */
function minutesToWait(response: Response | undefined): number | null {
  const header = response?.headers.get("Retry-After")?.trim() ?? "";
  if (!/^\d+$/.test(header)) {
    return null;
  }
  return Math.max(1, Math.ceil(Number(header) / SECONDS_PER_MINUTE));
}

function retryWhen(minutes: number | null): string {
  if (minutes === null) {
    return "later";
  }
  return minutes === 1 ? "in a minute" : `in ${minutes} minutes`;
}

/**
 * What to tell a member whose export failed. Over the export rate (429
 * `rate_limited`, with the seconds to wait in `Retry-After`), when to come
 * back; otherwise the API's own problem, such as an export too large for one
 * file (422 `export_too_large`), whose detail asks for narrower filters.
 */
export function exportProblem(
  error: unknown,
  response: Response | undefined,
): string {
  if (problemCode(error) === "rate_limited" || response?.status === 429) {
    return `Too many exports for now. Try again ${retryWhen(minutesToWait(response))}.`;
  }
  return problemMessage(error, "The export could not be downloaded.");
}

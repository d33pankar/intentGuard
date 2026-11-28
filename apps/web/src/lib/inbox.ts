import type { IngestedFileStatus } from "@intentguard/api-client";
import { formatDuration, titleCase } from "@/lib/format";

/**
 * The organization's inbox as the settings screen shows it (ADR-0027). The
 * API is the authority (`communications/services/discovery.py`); these
 * mirror its vocabulary, so the list of files can name what became of each.
 */

/** What became of a version of a file a scan found, in the API's order. */
export const INBOX_FILE_STATUSES = [
  "ingested",
  "failed",
  "skipped",
] as const satisfies readonly IngestedFileStatus[];

const STATUS_LABELS: Readonly<Record<IngestedFileStatus, string>> = {
  ingested: "Ingested",
  failed: "Failed",
  skipped: "Skipped",
};

export function inboxFileStatusLabel(status: string): string {
  return Object.hasOwn(STATUS_LABELS, status)
    ? STATUS_LABELS[status as IngestedFileStatus]
    : titleCase(status);
}

/** How many files a page of the inbox's list holds; "Load more" reads the next. */
export const INBOX_FILES_PAGE_SIZE = 20;

/**
 * After a scan is asked for in this tab, the files and the last scan are
 * read again every `SCAN_POLL_MS` for `SCAN_WATCH_MS`: the scan runs in the
 * worker, and an inbox scanned on a schedule changes rarely otherwise.
 */
export const SCAN_POLL_MS = 10_000;
export const SCAN_WATCH_MS = 2 * 60_000;

/** How long "Copied." stays after the prefix was copied. */
export const COPIED_NOTICE_MS = 3_000;

const UNITS = ["KiB", "MiB", "GiB"] as const;

/**
 * A file's size as a listing reads it: "512 B", "1.5 KiB", "12.0 MiB". A
 * size that rounds to 1024 of a unit reads as 1 of the next: "1.0 MiB".
 */
export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) {
    return "—";
  }
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  let value = bytes / 1024;
  let unit = 0;
  while (Number(value.toFixed(1)) >= 1024 && unit < UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(1)} ${UNITS[unit]}`;
}

/** How long ago the inbox was scanned: "5 min ago". */
export function readAgo(iso: string, now: number): string {
  const at = Date.parse(iso);
  return Number.isNaN(at) ? "—" : `${formatDuration(now - at)} ago`;
}

/**
 * The later of two times the inbox was scanned, whichever read brought each
 * (the page's, or one made after a scan was asked for): a scan time only
 * moves forward, so the later one is current.
 */
export function latestScan(
  a: string | null | undefined,
  b: string | null | undefined,
): string | null {
  const known = [a, b].filter(
    (t): t is string => typeof t === "string" && !Number.isNaN(Date.parse(t)),
  );
  if (known.length === 0) {
    return a || b || null;
  }
  return known.reduce((latest, t) =>
    Date.parse(t) > Date.parse(latest) ? t : latest,
  );
}

/** A scan asked for in this tab: whether it queued one, and the last scan then. */
export interface ScanRequest {
  /** False when a scan already waited: it covers the same files. */
  queued: boolean;
  /** The last scan known when the scan was asked for, or null. */
  baseline: string | null;
}

/** Whether a scan finished after `baseline`: the last scan moved on. */
export function scannedSince(
  scannedAt: string | null,
  baseline: string | null,
): boolean {
  if (scannedAt === null) {
    return false;
  }
  return baseline === null || Date.parse(scannedAt) > Date.parse(baseline);
}

export const SCAN_NOTICES = {
  queued: "Scan queued: it runs in a moment.",
  waiting: "A scan is already waiting; it covers the same files.",
  finished: "Scan finished.",
  stillWaiting:
    "Still waiting for the worker; the list updates on its next scan.",
} as const;

/**
 * What a scan asked for here has come to: queued (or one already waited)
 * while the card watches for it, finished once the last scan moves on, and
 * still waiting when the watch ends first.
 */
export function scanNotice(
  request: ScanRequest,
  scannedAt: string | null,
  watching: boolean,
): string {
  if (scannedSince(scannedAt, request.baseline)) {
    return SCAN_NOTICES.finished;
  }
  if (!watching) {
    return SCAN_NOTICES.stillWaiting;
  }
  return request.queued ? SCAN_NOTICES.queued : SCAN_NOTICES.waiting;
}

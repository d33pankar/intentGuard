import type { IngestedFileStatus } from "@intentguard/api-client";
import { describe, expect, expectTypeOf, it } from "vitest";
import {
  formatFileSize,
  INBOX_FILE_STATUSES,
  inboxFileStatusLabel,
  latestScan,
  readAgo,
  SCAN_NOTICES,
  scanNotice,
  scannedSince,
} from "./inbox";

describe("inboxFileStatusLabel", () => {
  it("names every status the generated client knows", () => {
    expectTypeOf<
      Exclude<IngestedFileStatus, (typeof INBOX_FILE_STATUSES)[number]>
    >().toBeNever();
    expect(INBOX_FILE_STATUSES.map(inboxFileStatusLabel)).toEqual([
      "Ingested",
      "Failed",
      "Skipped",
    ]);
  });

  it("names a status the API added first by its words", () => {
    expect(inboxFileStatusLabel("held_back")).toBe("Held Back");
  });
});

describe("formatFileSize", () => {
  it.each([
    [0, "0 B"],
    [512, "512 B"],
    [1023, "1023 B"],
    [1024, "1.0 KiB"],
    [1536, "1.5 KiB"],
    [12 * 1024 * 1024, "12.0 MiB"],
    [3 * 1024 * 1024 * 1024, "3.0 GiB"],
    [-1, "—"],
    [Number.NaN, "—"],
  ])("writes %d bytes as %s", (bytes, text) => {
    expect(formatFileSize(bytes)).toBe(text);
  });

  it.each([
    [1024 * 1024 - 1, "1.0 MiB"],
    [1024 * 1024 * 1024 - 1, "1.0 GiB"],
  ])("writes %d bytes, which round to 1024 of a unit, as 1 of the next: %s", (bytes, text) => {
    expect(formatFileSize(bytes)).toBe(text);
  });

  it("keeps the largest unit for what is larger still", () => {
    expect(formatFileSize(2048 * 1024 * 1024 * 1024)).toBe("2048.0 GiB");
  });
});

describe("readAgo", () => {
  it("says how long ago the inbox was scanned", () => {
    const now = Date.parse("2026-11-21T10:30:00Z");
    expect(readAgo("2026-11-21T10:25:00Z", now)).toBe("5 min ago");
    expect(readAgo("2026-11-21T07:30:00Z", now)).toBe("3 h ago");
    expect(readAgo("not a time", now)).toBe("—");
  });
});

describe("latestScan", () => {
  const earlier = "2026-11-21T09:00:00Z";
  const later = "2026-11-21T10:00:00Z";

  it("keeps the later of two scan times, whichever read brought it", () => {
    expect(latestScan(later, earlier)).toBe(later);
    expect(latestScan(earlier, later)).toBe(later);
    expect(latestScan(undefined, earlier)).toBe(earlier);
    expect(latestScan(later, null)).toBe(later);
  });

  it("compares the instants, not the text", () => {
    // 09:30 UTC, written in another offset: earlier than 09:45 UTC.
    expect(
      latestScan("2026-11-21T11:30:00+02:00", "2026-11-21T09:45:00Z"),
    ).toBe("2026-11-21T09:45:00Z");
  });

  it("says there was no scan when neither knows one", () => {
    expect(latestScan(undefined, null)).toBeNull();
    expect(latestScan(null, null)).toBeNull();
  });
});

describe("scannedSince", () => {
  it("says whether the last scan moved on from the one known before", () => {
    expect(scannedSince("2026-11-21T10:01:00Z", "2026-11-21T10:00:00Z")).toBe(
      true,
    );
    expect(scannedSince("2026-11-21T10:00:00Z", "2026-11-21T10:00:00Z")).toBe(
      false,
    );
    expect(scannedSince("2026-11-21T10:00:00Z", null)).toBe(true);
    expect(scannedSince(null, null)).toBe(false);
  });
});

describe("scanNotice", () => {
  const baseline = "2026-11-21T10:00:00Z";
  const queued = { queued: true, baseline };
  const waiting = { queued: false, baseline };

  it("says whether the scan was queued or one already waits, while the card watches", () => {
    expect(scanNotice(queued, baseline, true)).toBe(SCAN_NOTICES.queued);
    expect(scanNotice(waiting, baseline, true)).toBe(SCAN_NOTICES.waiting);
    expect(SCAN_NOTICES.queued).toBe("Scan queued: it runs in a moment.");
    expect(SCAN_NOTICES.waiting).toBe(
      "A scan is already waiting; it covers the same files.",
    );
  });

  it("says the scan finished once the last scan moves on, watching or not", () => {
    const after = "2026-11-21T10:01:00Z";
    expect(scanNotice(queued, after, true)).toBe("Scan finished.");
    expect(scanNotice(waiting, after, false)).toBe("Scan finished.");
    expect(scanNotice({ queued: true, baseline: null }, after, true)).toBe(
      "Scan finished.",
    );
  });

  it("says the worker has not got to it when the watch ends first", () => {
    expect(scanNotice(queued, baseline, false)).toBe(
      "Still waiting for the worker; the list updates on its next scan.",
    );
    expect(scanNotice({ queued: true, baseline: null }, null, false)).toBe(
      SCAN_NOTICES.stillWaiting,
    );
  });
});

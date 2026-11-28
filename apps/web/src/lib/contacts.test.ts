import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import {
  attemptSourceLabel,
  attemptsBreakdown,
  CONTACT_CHANNELS,
  CONTACT_OUTCOMES,
  channelLabel,
  formatAttemptDuration,
  IMPORT_COLUMNS,
  IMPORT_MAX_BYTES,
  IMPORT_TEMPLATE_PATH,
  importFileProblem,
  importSummary,
  isContact,
  outcomeLabel,
  problemLine,
  ROW_STATUSES,
  rowStatusLabel,
} from "./contacts";

/** The web app's root, two levels above this file. */
const WEB_ROOT = join(dirname(fileURLToPath(import.meta.url)), "..", "..");

/** The rows of the CSV template the import page links to, as `public/` serves it. */
function templateRows(): string[][] {
  return readFileSync(join(WEB_ROOT, "public", IMPORT_TEMPLATE_PATH), "utf-8")
    .split("\n")
    .filter((line) => line !== "")
    .map((line) => line.split(","));
}

describe("vocabulary", () => {
  it("names every channel and outcome the API accepts", () => {
    expect(CONTACT_CHANNELS.map(channelLabel)).toEqual([
      "Call",
      "Email",
      "SMS",
      "Chat",
      "Visit",
    ]);
    expect(CONTACT_OUTCOMES.map(outcomeLabel)).toEqual([
      "Connected",
      "No answer",
      "Busy",
      "Declined",
      "Voicemail",
      "Unreachable",
      "Wrong number",
    ]);
  });

  it("reads a value it does not know by its words", () => {
    expect(channelLabel("whatsapp")).toBe("Whatsapp");
    expect(outcomeLabel("left_message")).toBe("Left Message");
    // Not a label: a name every plain object inherits.
    expect(outcomeLabel("constructor")).toBe("Constructor");
  });

  it("names where an attempt came from", () => {
    expect(attemptSourceLabel("api")).toBe("API");
    expect(attemptSourceLabel("import")).toBe("Import");
    expect(attemptSourceLabel("seed")).toBe("Seed");
  });
});

describe("isContact", () => {
  it("counts only a connected attempt as contact", () => {
    expect(isContact("connected")).toBe(true);
    for (const outcome of CONTACT_OUTCOMES.filter((o) => o !== "connected")) {
      expect(isContact(outcome)).toBe(false);
    }
    expect(isContact(null)).toBe(false);
    expect(isContact(undefined)).toBe(false);
  });
});

describe("formatAttemptDuration", () => {
  it.each<[number, string]>([
    [0, "00:00"],
    [59, "00:59"],
    [120, "02:00"],
    [125.9, "02:05"],
    [3599, "59:59"],
    [3600, "1:00:00"],
    [3725, "1:02:05"],
    [86_400, "24:00:00"],
  ])("reads %d seconds as %s", (seconds, text) => {
    expect(formatAttemptDuration(seconds)).toBe(text);
  });

  it("shows a dash when the source gave no duration, or one that is not a length", () => {
    expect(formatAttemptDuration(null)).toBe("—");
    expect(formatAttemptDuration(undefined)).toBe("—");
    expect(formatAttemptDuration(-1)).toBe("—");
    expect(formatAttemptDuration(Number.NaN)).toBe("—");
  });
});

describe("attemptsBreakdown", () => {
  it("splits a campaign's attempts into those that reached the customer and the failed ones", () => {
    expect(
      attemptsBreakdown({ attempts_successful: 1, attempts_failed: 3 }),
    ).toBe("1 successful · 3 failed");
    expect(
      attemptsBreakdown({ attempts_successful: 0, attempts_failed: 0 }),
    ).toBe("0 successful · 0 failed");
  });
});

describe("IMPORT_COLUMNS", () => {
  it("lists format v1's columns in the API's order", () => {
    expect(IMPORT_COLUMNS.join(",")).toBe(
      "event_id,occurred_at,channel,outcome,mid,phone,email,full_name,product_code,campaign_id,duration_seconds,agent_ref",
    );
  });

  it("heads the CSV template, whose one example row fills the same columns", () => {
    const [header, ...rows] = templateRows();
    expect(header).toEqual([...IMPORT_COLUMNS]);
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveLength(IMPORT_COLUMNS.length);
    const example = Object.fromEntries(
      IMPORT_COLUMNS.map((column, i) => [column, rows[0][i]]),
    );
    expect(CONTACT_CHANNELS).toContain(example.channel);
    expect(CONTACT_OUTCOMES).toContain(example.outcome);
    // RFC 3339 with a UTC offset: the importer refuses a time without one.
    expect(example.occurred_at).toMatch(/[+-]\d{2}:\d{2}$/);
    expect(example.phone || example.email || example.mid).not.toBe("");
    expect(example.product_code || example.campaign_id).not.toBe("");
  });
});

describe("importFileProblem", () => {
  it("takes a .csv or .jsonl file, whatever the case of its name", () => {
    for (const name of ["attempts.csv", "ATTEMPTS.CSV", "dialer.jsonl"]) {
      expect(importFileProblem({ name, size: 120 })).toBeNull();
    }
  });

  it("refuses any other type before it is sent", () => {
    for (const name of ["attempts.xlsx", "attempts.json", "csv", "notes.txt"]) {
      expect(importFileProblem({ name, size: 120 })).toBe(
        "Choose a .csv or .jsonl file",
      );
    }
  });

  it("refuses a file over the API's 10 MiB, and takes one at the limit", () => {
    expect(
      importFileProblem({ name: "a.csv", size: IMPORT_MAX_BYTES }),
    ).toBeNull();
    expect(
      importFileProblem({ name: "a.csv", size: IMPORT_MAX_BYTES + 1 }),
    ).toBe("The file exceeds 10 MiB");
  });
});

describe("report rows", () => {
  it("names each status a record can come to", () => {
    expect(ROW_STATUSES.map(rowStatusLabel)).toEqual([
      "Created",
      "Duplicate",
      "Event conflict",
      "Identity conflict",
      "Rejected",
    ]);
  });

  it("writes a record's problem as its field and message", () => {
    expect(
      problemLine({ field: "occurred_at", message: "is in the future" }),
    ).toBe("occurred_at: is in the future");
  });
});

describe("importSummary", () => {
  const NONE = {
    total: 0,
    created: 0,
    duplicates: 0,
    event_conflicts: 0,
    identity_conflicts: 0,
    rejected: 0,
  };

  it("says how many rows were read and created, and every other count that is not zero", () => {
    expect(importSummary({ ...NONE, total: 4, created: 4 })).toBe(
      "4 rows: 4 created.",
    );
    expect(importSummary({ ...NONE, total: 4, duplicates: 4 })).toBe(
      "4 rows: 0 created, 4 duplicates.",
    );
    expect(
      importSummary({
        total: 6,
        created: 1,
        duplicates: 1,
        event_conflicts: 1,
        identity_conflicts: 1,
        rejected: 2,
      }),
    ).toBe(
      "6 rows: 1 created, 1 duplicate, 1 event conflict, 1 identity conflict, 2 rejected.",
    );
  });

  it("counts in thousands as people read them, and names a file without rows", () => {
    expect(importSummary({ ...NONE, total: 10_000, created: 10_000 })).toBe(
      "10,000 rows: 10,000 created.",
    );
    expect(importSummary({ ...NONE, total: 1, rejected: 1 })).toBe(
      "1 row: 0 created, 1 rejected.",
    );
    expect(importSummary(NONE)).toBe("The file holds no rows.");
  });
});

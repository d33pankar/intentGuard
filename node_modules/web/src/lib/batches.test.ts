import type {
  BatchSource,
  BatchStatus,
  RecordCountsOut,
  RecordOutcome,
  ScoringCountsOut,
} from "@intentguard/api-client";
import { describe, expect, expectTypeOf, it } from "vitest";
import { batch, progressOf } from "@/test/batches";
import {
  BATCH_COLUMNS,
  BATCH_MAX_BYTES,
  BATCH_SOURCES,
  BATCH_STATUSES,
  BATCH_TEMPLATE_HREF,
  batchCommunicationsHref,
  batchCreator,
  batchFileProblem,
  batchFormatLabel,
  batchHref,
  batchMention,
  batchName,
  batchParam,
  batchSourceLabel,
  batchStatusLabel,
  canRetry,
  counted,
  isCancellable,
  isLive,
  isTerminal,
  outcomeSummary,
  RECORD_OUTCOMES,
  recordOrigin,
  recordOutcomeLabel,
  refreshesLive,
  retryCounts,
  retrySummary,
  SCORING_STATUSES,
  scoringStatusLabel,
  settledPercent,
  settledText,
} from "./batches";

describe("the vocabularies", () => {
  it("list every value the generated client knows, once", () => {
    // Checked by tsc: a value the client knows and a list misses fails the build.
    expectTypeOf<
      Exclude<BatchStatus, (typeof BATCH_STATUSES)[number]>
    >().toBeNever();
    expectTypeOf<
      Exclude<BatchSource, (typeof BATCH_SOURCES)[number]>
    >().toBeNever();
    expectTypeOf<
      Exclude<RecordOutcome, (typeof RECORD_OUTCOMES)[number]>
    >().toBeNever();
    expectTypeOf<
      Exclude<keyof ScoringCountsOut, (typeof SCORING_STATUSES)[number]>
    >().toBeNever();
    // Every outcome is counted in a batch's progress.
    expectTypeOf<
      Exclude<keyof RecordCountsOut, (typeof RECORD_OUTCOMES)[number]>
    >().toBeNever();
    for (const values of [
      BATCH_STATUSES,
      BATCH_SOURCES,
      RECORD_OUTCOMES,
      SCORING_STATUSES,
    ]) {
      expect(new Set(values).size).toBe(values.length);
    }
  });

  it("names each status, source, format, outcome and scoring status", () => {
    expect(BATCH_STATUSES.map(batchStatusLabel)).toEqual([
      "Open",
      "Processing",
      "Completed",
      "Cancelled",
      "Expired",
      "Failed",
    ]);
    // Discovery (3.3) reads files from the organization's inbox.
    expect(BATCH_SOURCES.map(batchSourceLabel)).toEqual([
      "API",
      "Upload",
      "Inbox",
    ]);
    expect(
      ["json", "jsonl", "csv", "zip", "txt"].map(batchFormatLabel),
    ).toEqual(["JSON", "JSONL", "CSV", "ZIP", "Text files"]);
    expect(RECORD_OUTCOMES.map(recordOutcomeLabel)).toEqual([
      "Pending",
      "Created",
      "Duplicate",
      "Rejected",
      "Identity conflict",
      "Failed",
      "Cancelled",
    ]);
    expect(SCORING_STATUSES.map(scoringStatusLabel)).toEqual([
      "Waiting to be scored",
      "Scored",
      "Failed",
      "Skipped",
    ]);
  });

  it("names a value the API added first by its words", () => {
    expect(batchStatusLabel("paused_for_review")).toBe("Paused For Review");
    expect(batchSourceLabel("sftp")).toBe("Sftp");
    expect(recordOutcomeLabel("held_back")).toBe("Held Back");
  });
});

describe("batchCreator", () => {
  it("names the member or key a batch acts for, and the inbox for one discovery found", () => {
    expect(
      batchCreator({ source: "upload", actor_display: "owner@lab.test" }),
    ).toBe("owner@lab.test");
    expect(batchCreator({ source: "api", actor_display: "Dialer key" })).toBe(
      "Dialer key",
    );
    expect(
      batchCreator({ source: "discovery", actor_display: "discovery" }),
    ).toBe("Inbox");
    expect(batchCreator({ source: "upload", actor_display: "" })).toBe("—");
  });
});

describe("isTerminal and isCancellable", () => {
  it.each<[BatchStatus, boolean, boolean]>([
    ["open", false, true],
    ["processing", false, true],
    ["completed", true, false],
    ["cancelled", true, false],
    ["expired", true, false],
    ["failed", true, false],
  ])("%s: ended %s, can be cancelled %s", (status, ended, cancellable) => {
    expect(isTerminal(status)).toBe(ended);
    expect(isCancellable(status)).toBe(cancellable);
  });
});

describe("canRetry, retryCounts and retrySummary", () => {
  it("offers a retry for a processing or completed batch with something that failed", () => {
    for (const progress of [
      progressOf({ created: 3, failed: 1 }),
      progressOf({ created: 3, identity_conflict: 1 }),
      progressOf({ created: 3 }, { scored: 2, failed: 1 }),
    ]) {
      expect(canRetry(batch({ status: "processing", progress }))).toBe(true);
      expect(canRetry(batch({ status: "completed", progress }))).toBe(true);
    }
  });

  it("offers none when nothing failed, or for a batch the API will not retry", () => {
    const clean = progressOf({ created: 3, rejected: 1, duplicate: 1 });
    expect(canRetry(batch({ status: "completed", progress: clean }))).toBe(
      false,
    );
    const failed = progressOf({ created: 3, failed: 1 });
    for (const status of ["open", "cancelled", "expired", "failed"] as const) {
      expect(canRetry(batch({ status, progress: failed }))).toBe(false);
    }
  });

  it("counts and tells what a retry would take up", () => {
    const counts = retryCounts(
      progressOf(
        { created: 4, failed: 1, identity_conflict: 2 },
        { scored: 3, failed: 1 },
      ),
    );
    expect(counts).toEqual({ failed: 1, conflicts: 2, scoring: 1 });
    expect(retrySummary(counts)).toBe(
      "1 record failed; 2 records are identity conflicts; 1 communication was not scored.",
    );
    expect(retrySummary({ failed: 2, conflicts: 0, scoring: 0 })).toBe(
      "2 records failed.",
    );
    expect(retrySummary({ failed: 0, conflicts: 0, scoring: 3 })).toBe(
      "3 communications were not scored.",
    );
  });
});

describe("isLive", () => {
  it("follows a batch until it ends", () => {
    for (const status of ["open", "processing"] as const) {
      expect(isLive(batch({ status }))).toBe(true);
    }
    for (const status of ["completed", "expired", "failed"] as const) {
      expect(
        isLive(batch({ status, progress: progressOf({ created: 4 }) })),
      ).toBe(false);
    }
  });

  it("follows a cancelled batch until the communications it created are scored", () => {
    const scoring = batch({
      status: "cancelled",
      progress: progressOf(
        { created: 2, cancelled: 2 },
        { pending: 1, scored: 1 },
      ),
    });
    expect(isLive(scoring)).toBe(true);
    expect(
      isLive({
        ...scoring,
        progress: progressOf({ created: 2, cancelled: 2 }, { scored: 2 }),
      }),
    ).toBe(false);
  });
});

describe("batchName", () => {
  const created = "2026-11-21T10:30:00Z";

  it("is the name its creator gave", () => {
    expect(batchName({ name: "  November calls ", created_at: created })).toBe(
      "November calls",
    );
  });

  it("falls back to when the batch was created", () => {
    const shown = new Date(created).toLocaleString(undefined, {
      dateStyle: "medium",
      timeStyle: "short",
    });
    expect(batchName({ name: "", created_at: created })).toBe(
      `Batch of ${shown}`,
    );
    expect(batchName({ name: "   ", created_at: created })).toBe(
      `Batch of ${shown}`,
    );
  });
});

describe("batchMention", () => {
  it("mentions a batch by its name, or by when it was created", () => {
    const created = "2026-11-21T10:30:00Z";
    expect(
      batchMention({ name: " November calls ", created_at: created }),
    ).toBe("batch November calls");
    const shown = new Date(created).toLocaleString(undefined, {
      dateStyle: "medium",
      timeStyle: "short",
    });
    expect(batchMention({ name: "", created_at: created })).toBe(
      `a batch of ${shown}`,
    );
  });
});

describe("links", () => {
  it("open a batch, and the communications it created", () => {
    expect(batchHref("b1")).toBe("/batches/b1");
    expect(batchCommunicationsHref("b1")).toBe("/communications?batch=b1");
    // An id stays inside its path segment or its query value.
    expect(batchHref("a/b?c")).toBe("/batches/a%2Fb%3Fc");
    expect(batchCommunicationsHref("a&b")).toBe("/communications?batch=a%26b");
  });
});

describe("settledPercent", () => {
  it.each([
    [0, 4, 0],
    [1, 4, 25],
    [3, 4, 75],
    [4, 4, 100],
    // Rounded down: 100 only once every record is settled.
    [9_999, 10_000, 99],
    // A batch with no records staged yet has nothing settled.
    [0, 0, 0],
  ])("%i of %i settled is %i%%", (settled, total, percent) => {
    expect(settledPercent({ settled, total })).toBe(percent);
  });
});

describe("outcomeSummary", () => {
  it("tells what a batch came to, leaving out the counts of nothing", () => {
    expect(
      outcomeSummary(
        batch({
          status: "completed",
          progress: progressOf({ created: 2, duplicate: 1, rejected: 1 }),
        }),
      ),
    ).toBe("Completed: 2 created, 1 duplicate, 1 rejected.");
    expect(
      outcomeSummary(
        batch({
          status: "cancelled",
          progress: progressOf({ created: 1, cancelled: 3 }),
        }),
      ),
    ).toBe("Cancelled: 1 created, 3 cancelled.");
    expect(
      outcomeSummary(batch({ status: "failed", progress: progressOf() })),
    ).toBe("Failed: no records.");
  });
});

describe("refreshesLive", () => {
  it("reads a list of one or two pages again while a batch works, and no longer one", () => {
    expect(refreshesLive(undefined)).toBe(true);
    expect(refreshesLive({ pages: [] })).toBe(true);
    expect(refreshesLive({ pages: [{}, {}] })).toBe(true);
    expect(refreshesLive({ pages: [{}, {}, {}] })).toBe(false);
  });
});

describe("settledText and counted", () => {
  it("write the settled records out of those staged, and a count with its word", () => {
    expect(settledText({ settled: 3, total: 4 })).toBe("3 / 4");
    expect(settledText({ settled: 1200, total: 10_000 })).toBe(
      "1,200 / 10,000",
    );
    expect(counted(1, "record", "records")).toBe("1 record");
    expect(counted(0, "record", "records")).toBe("0 records");
    expect(counted(1200, "record", "records")).toBe("1,200 records");
  });
});

describe("batchParam", () => {
  it("reads the batch a link to the communications names", () => {
    expect(batchParam("b1")).toBe("b1");
    expect(batchParam(" b1 ")).toBe("b1");
    expect(batchParam(["b1", "b2"])).toBe("b1");
  });

  it("is null without one", () => {
    expect(batchParam(undefined)).toBeNull();
    expect(batchParam("")).toBeNull();
    expect(batchParam("  ")).toBeNull();
    expect(batchParam([])).toBeNull();
  });
});

describe("recordOrigin", () => {
  it("names the zip member a record was read from, else its line", () => {
    expect(recordOrigin({ member: "calls/0001.txt", line: null })).toBe(
      "calls/0001.txt",
    );
    expect(recordOrigin({ member: "", line: 3 })).toBe("Line 3");
  });

  it("has nothing to name for a record sent as JSON, or a purged member name", () => {
    expect(recordOrigin({ member: "", line: null })).toBe("—");
  });
});

describe("the batch file format", () => {
  it("lists the API's columns of format v1, text first", () => {
    expect(BATCH_COLUMNS[0]).toBe("text");
    expect(BATCH_COLUMNS.join(",")).toBe(
      "text,channel,product_code,product_id,campaign_id,event_time,date_of_call,mid,phone,email,full_name,address,interaction_ref,idempotency_key,model,prompt_style",
    );
  });

  it("builds the CSV template from the header alone", () => {
    const [scheme, body] = BATCH_TEMPLATE_HREF.split(",", 2);
    expect(scheme).toBe("data:text/csv;charset=utf-8");
    expect(decodeURIComponent(body)).toBe(`${BATCH_COLUMNS.join(",")}\n`);
  });
});

describe("batchFileProblem", () => {
  it.each([
    "calls.jsonl",
    "calls.csv",
    "transcripts.zip",
    "CALLS.CSV",
  ])("takes %s", (name) => {
    expect(batchFileProblem({ name, size: 1024 })).toBeNull();
  });

  it.each([
    "calls.txt",
    "calls.json",
    "calls.xlsx",
    "calls",
  ])("refuses %s, which the API does not read", (name) => {
    expect(batchFileProblem({ name, size: 1024 })).toBe(
      "Choose a .jsonl, .csv or .zip file",
    );
  });

  it("refuses a file over 50 MiB, and takes one of exactly 50 MiB", () => {
    expect(
      batchFileProblem({ name: "calls.zip", size: BATCH_MAX_BYTES + 1 }),
    ).toBe("The file exceeds 50 MiB");
    expect(
      batchFileProblem({ name: "calls.zip", size: BATCH_MAX_BYTES }),
    ).toBeNull();
  });
});

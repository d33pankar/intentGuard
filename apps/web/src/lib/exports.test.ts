import { describe, expect, it } from "vitest";
import { EXPORT_FORMATS, exportProblem, formatLabel } from "./exports";

/** The API's error envelope, as its exception handlers render it. */
function problem(code: string, title: string, detail: string | null = null) {
  return {
    success: false,
    data: null,
    error: { code, title, detail, fields: [] },
    meta: { request_id: "req-1" },
  };
}

function answered(status: number, headers: Record<string, string> = {}) {
  return new Response(null, { status, headers });
}

const THROTTLED = problem("rate_limited", "Too many requests");

describe("exportProblem", () => {
  it.each([
    ["700", "Try again in 12 minutes."],
    ["61", "Try again in 2 minutes."],
    ["60", "Try again in a minute."],
    ["5", "Try again in a minute."],
  ])("asks a member over the export rate to come back once Retry-After (%s s) has passed", (seconds, when) => {
    expect(
      exportProblem(THROTTLED, answered(429, { "Retry-After": seconds })),
    ).toBe(`Too many exports for now. ${when}`);
  });

  it("asks them to come back later when the API does not say when", () => {
    for (const response of [
      answered(429),
      answered(429, { "Retry-After": "Sun, 01 Nov 2026 12:00:00 GMT" }),
      undefined,
    ]) {
      expect(exportProblem(THROTTLED, response)).toBe(
        "Too many exports for now. Try again later.",
      );
    }
    // A 429 whose body is not the envelope reads the same.
    expect(exportProblem({}, answered(429))).toBe(
      "Too many exports for now. Try again later.",
    );
  });

  it("passes on the API's detail for an export too large for one file", () => {
    const tooLarge = problem(
      "export_too_large",
      "Export too large",
      "The decisions export has more than 50,000 rows; narrow the filters",
    );
    expect(exportProblem(tooLarge, answered(422))).toBe(
      "The decisions export has more than 50,000 rows; narrow the filters",
    );
  });

  it("passes on any other problem as the API words it", () => {
    expect(
      exportProblem(problem("forbidden", "Forbidden"), answered(403)),
    ).toBe("Forbidden");
    expect(exportProblem(new TypeError("Failed to fetch"), undefined)).toBe(
      "Failed to fetch",
    );
    expect(exportProblem({}, answered(500))).toBe(
      "The export could not be downloaded.",
    );
  });
});

describe("EXPORT_FORMATS", () => {
  it("offers CSV, then JSONL, the lossless form", () => {
    expect(EXPORT_FORMATS.map(formatLabel)).toEqual(["CSV", "JSONL"]);
  });
});

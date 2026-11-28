import { describe, expect, it } from "vitest";
import {
  BACKEND_CHECKS,
  BACKEND_FINDINGS,
  leakageReportOf,
  refused,
} from "@/test/datasets";
import {
  LEAKAGE_CHECK_NAMES,
  leakageCheckName,
  leakageRefusals,
  leakageReport,
} from "./leakage";

describe("LEAKAGE_CHECK_NAMES", () => {
  it("names every check and finding `domain/leakage.py` emits, and nothing else", () => {
    expect(Object.keys(LEAKAGE_CHECK_NAMES).sort()).toEqual(
      [...BACKEND_CHECKS, ...BACKEND_FINDINGS].sort(),
    );
    for (const check of [...BACKEND_CHECKS, ...BACKEND_FINDINGS]) {
      expect(leakageCheckName(check)).toBe(LEAKAGE_CHECK_NAMES[check]);
    }
  });

  it("renders a check the API adds first in words", () => {
    expect(leakageCheckName("new_check")).toBe("New Check");
  });
});

describe("leakageReport", () => {
  it("reads every check of a clean report, and what they compared against", () => {
    const report = leakageReport(leakageReportOf());

    expect(report?.passed).toBe(true);
    expect(report?.checks.map((check) => check.name)).toEqual([
      ...BACKEND_CHECKS,
    ]);
    expect(report?.checks.every((check) => check.passed)).toBe(true);
    expect(report).toEqual(
      expect.objectContaining({
        registeredTestTexts: 120,
        clearLines: 22,
        probeLines: 12,
      }),
    );
  });

  it("reads a failed check's keys, and near-duplicates' pairs", () => {
    const report = leakageReport(
      leakageReportOf({
        checks: {
          near_duplicates_across_splits: {
            count: 2,
            keys: ["k1", "k2"],
            pairs: [["k1", "k2"]],
          },
          clear_corpus_in_val_or_test: { count: 51, keys: ["k3"] },
        },
      }),
    );

    expect(report?.passed).toBe(false);
    const near = report?.checks.find(
      (check) => check.name === "near_duplicates_across_splits",
    );
    expect(near).toEqual({
      name: "near_duplicates_across_splits",
      passed: false,
      count: 2,
      keys: ["k1", "k2"],
      pairs: [["k1", "k2"]],
    });
    const clear = report?.checks.find(
      (check) => check.name === "clear_corpus_in_val_or_test",
    );
    expect(clear).toEqual(
      expect.objectContaining({ passed: false, count: 51, keys: ["k3"] }),
    );
  });

  it("reads a reported containment, which refuses nothing", () => {
    const report = leakageReport(
      leakageReportOf({
        reported: {
          contained_texts_across_splits: {
            count: 2,
            keys: ["k4", "k5"],
            pairs: [["k4", "k5"]],
          },
        },
      }),
    );

    expect(report?.passed).toBe(true);
    expect(report?.reported).toEqual([
      {
        name: "contained_texts_across_splits",
        count: 2,
        keys: ["k4", "k5"],
        pairs: [["k4", "k5"]],
      },
    ]);
  });

  it("is null for a version registered from the repository, which has none", () => {
    expect(leakageReport({})).toBeNull();
    expect(leakageReport({ checks: [] })).toBeNull();
  });
});

describe("leakageRefusals", () => {
  it("lists each failed check of a refused cut as the API words it", () => {
    const error = refused(
      "dataset_leakage",
      "The version fails these leakage checks: near_duplicates_across_splits",
      [
        {
          field: "leakage.near_duplicates_across_splits",
          message: "1 pair(s): k1 ~ k2",
        },
        { field: "task_ids", message: "unrelated" },
      ],
    );
    expect(leakageRefusals(error)).toEqual([
      { check: "near_duplicates_across_splits", detail: "1 pair(s): k1 ~ k2" },
    ]);
    expect(leakageRefusals(new Error("boom"))).toEqual([]);
  });
});

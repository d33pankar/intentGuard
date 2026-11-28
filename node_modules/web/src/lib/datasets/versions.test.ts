import { describe, expect, it } from "vitest";
import { problemCode, problemFields, problemMessage } from "@/lib/api/errors";
import { BACKEND_EXCLUSIONS, versionDetail } from "@/test/datasets";
import {
  EXCLUSION_REASONS,
  exclusionReasonName,
  refusalProblem,
  splitName,
  strandedOf,
  versionCounts,
  versionExclusions,
  versionSourceLabel,
} from "./versions";

describe("names", () => {
  it("names every reason a cut leaves an example out for, and nothing else", () => {
    expect(Object.keys(EXCLUSION_REASONS).sort()).toEqual(
      [...BACKEND_EXCLUSIONS].sort(),
    );
    expect(exclusionReasonName("text_purged")).toBe(
      "Text removed by retention",
    );
    expect(exclusionReasonName("over_quota")).toBe("Over Quota");
  });

  it("names splits and sources, and what the API adds first", () => {
    expect(splitName("val")).toBe("Validation");
    expect(splitName("holdout")).toBe("Holdout");
    expect(versionSourceLabel("annotation")).toBe("Cut from annotations");
    expect(versionSourceLabel("constructor")).toBe("Constructor");
  });
});

describe("versionExclusions", () => {
  it("reads what the cut left out: per reason, the count and the first keys", () => {
    expect(
      versionExclusions({
        excluded: {
          conflicting_labels: { count: 1, keys: ["k1"] },
          no_consent: { count: 3, keys: ["k2", "k3"] },
          text_purged: { count: 0, keys: [] },
        },
      }),
    ).toEqual([
      { reason: "conflicting_labels", count: 1, keys: ["k1"] },
      { reason: "no_consent", count: 3, keys: ["k2", "k3"] },
    ]);
  });

  it("reads only the API's shape: a reason without a count is not listed", () => {
    expect(
      versionExclusions({
        excluded: {
          duplicate: 2,
          no_consent: ["k1", "k2"],
          text_changed: { keys: ["k3"] },
        },
      }),
    ).toEqual([]);
    expect(
      versionExclusions({ excluded: [{ key: "k1", reason: "x" }] }),
    ).toEqual([]);
    expect(versionExclusions({})).toEqual([]);
  });
});

describe("versionCounts", () => {
  it("reads the counts by split (train, val, test first), label, scenario and style", () => {
    const counts = versionCounts({
      items: 10,
      split: { test: 4, holdout: 1, train: 3, val: 2 },
      label: { DISENGAGED: 4, INTERESTED: 6 },
      scenario: { not_now: 2, bogus: "x" },
    });
    expect(counts).toEqual({
      items: 10,
      split: [
        ["train", 3],
        ["val", 2],
        ["test", 4],
        ["holdout", 1],
      ],
      label: [
        ["DISENGAGED", 4],
        ["INTERESTED", 6],
      ],
      scenario: [["not_now", 2]],
      style: [],
    });
    expect(versionCounts(versionDetail().counts).items).toBe(2);
  });
});

describe("a dry run's refusal and stranded items", () => {
  it("reads the refusal as the problem the cut would answer with", () => {
    const problem = refusalProblem({
      code: "dataset_split_empty",
      title: "A version holds items in each of its three splits",
      detail: "The version would hold no item in test",
      fields: { "splits.test": "holds no item" },
    });

    expect(problemCode(problem)).toBe("dataset_split_empty");
    expect(problemMessage(problem)).toBe(
      "The version would hold no item in test",
    );
    expect(problemFields(problem)).toEqual([
      { field: "splits.test", message: "holds no item" },
    ]);
  });

  it("reads the stranded items, nothing of another shape", () => {
    expect(strandedOf({ count: 2, share: 0.4, keys: ["k1", 3, "k2"] })).toEqual(
      { count: 2, share: 0.4, keys: ["k1", "k2"] },
    );
    expect(strandedOf({})).toEqual({ count: 0, share: 0, keys: [] });
  });
});

import { describe, expect, it } from "vitest";
import { headlineFigures, metricsSource, plainEntries } from "./model-metrics";

/** A version's metrics as `seed_demo --candidate` copies them from its val run. */
const METRICS = {
  run_id: "01a1ffcb-638e-7062-8ef5-b4f59fd8587b",
  dataset: "wts-synthetic",
  dataset_version: "1",
  split: "val",
  n: 17,
  accuracy: 0.412,
  macro_f1: 0.333,
  false_stop_rate: 0,
  review_rate: 0.647,
  intervals: {
    accuracy: { estimate: 0.412, low: 0.216, high: 0.64, method: "wilson" },
    macro_f1: { estimate: 0.333, low: "?", high: 0.507 },
  },
};

describe("headlineFigures", () => {
  it("lists the figures present, in order, each with its interval", () => {
    expect(headlineFigures(METRICS)).toEqual([
      { key: "n", label: "Items", value: "17", interval: null },
      {
        key: "accuracy",
        label: "Accuracy",
        value: "0.412",
        interval: "0.216 – 0.64",
      },
      // An interval of another shape reads as missing.
      { key: "macro_f1", label: "Macro F1", value: "0.333", interval: null },
      {
        key: "false_stop_rate",
        label: "False stop rate",
        value: "0",
        interval: null,
      },
      {
        key: "review_rate",
        label: "Review rate",
        value: "0.647",
        interval: null,
      },
    ]);
  });

  it("reads nothing out of a value of another shape", () => {
    expect(headlineFigures(null)).toEqual([]);
    expect(headlineFigures({ accuracy: "high" })).toEqual([]);
  });
});

describe("metricsSource", () => {
  it("says which run and data the figures come from", () => {
    expect(metricsSource(METRICS)).toEqual({
      runId: "01a1ffcb-638e-7062-8ef5-b4f59fd8587b",
      dataset: "wts-synthetic",
      datasetVersion: "1",
      split: "val",
    });
    expect(metricsSource({ dataset_version: 2 }).datasetVersion).toBe("2");
    expect(metricsSource([])).toEqual({
      runId: null,
      dataset: null,
      datasetVersion: null,
      split: null,
    });
  });
});

describe("plainEntries", () => {
  it("sorts the keys and shows nested values as JSON", () => {
    expect(
      plainEntries({
        split: "train",
        items: 22,
        vectorizer: { ngram_range: [1, 1] },
        base: "",
        lowercase: true,
      }),
    ).toEqual([
      ["base", "—"],
      ["items", "22"],
      ["lowercase", "true"],
      ["split", "train"],
      ["vectorizer", '{"ngram_range":[1,1]}'],
    ]);
    expect(plainEntries("x")).toEqual([]);
  });
});

import { describe, expect, it } from "vitest";
import { listedRun, notRunDetail, runDetail } from "@/test/experiments";
import {
  codeFingerprint,
  formatSeconds,
  groupByExperiment,
  isNotRun,
  notRunProbe,
  notRunText,
  runDataLabel,
  runFiguresText,
  runModelLabel,
  shortCommit,
  trainingBlock,
  treeText,
} from "./runs";

describe("groupByExperiment", () => {
  it("groups runs by name, each group where its newest run falls, runs in order", () => {
    const runs = [
      listedRun({ id: "a1", name: "h1" }),
      listedRun({ id: "b1", name: "parity" }),
      listedRun({ id: "a2", name: "h1" }),
    ];

    expect(
      groupByExperiment(runs).map((g) => [g.name, g.runs.map((r) => r.id)]),
    ).toEqual([
      ["h1", ["a1", "a2"]],
      ["parity", ["b1"]],
    ]);
  });
});

describe("a run that never ran", () => {
  it("is a train run with no item count on the list", () => {
    expect(isNotRun({ kind: "train", n: null })).toBe(true);
    expect(isNotRun({ kind: "train", n: 17 })).toBe(false);
    expect(isNotRun({ kind: "eval", n: null })).toBe(false);
  });

  it("reads the probe's figures from metrics that hold only them", () => {
    expect(notRunProbe(notRunDetail())).toEqual({
      steps: 20,
      secondsPerStep: 4.1,
      plannedSteps: 2400,
      predictedSeconds: 9840,
      limitSeconds: 1800,
    });
    expect(notRunProbe(runDetail({ kind: "train" }))).toBeNull();
    expect(
      notRunProbe(runDetail({ kind: "eval", metrics: { not_run: {} } })),
    ).toBeNull();
  });

  it("says what the probe predicted against its limit", () => {
    expect(notRunText(notRunProbe(notRunDetail()))).toBe(
      "predicted 2.7 h, over the 30 min limit",
    );
    expect(notRunText(null)).toBe("refused by the probe");
  });
});

describe("formatSeconds", () => {
  it.each([
    [42, "42 s"],
    [156, "3 min"],
    [1800, "30 min"],
    [9840, "2.7 h"],
  ])("%s s reads %s", (seconds, text) => {
    expect(formatSeconds(seconds)).toBe(text);
  });
});

describe("labels", () => {
  it("names the dataset version the run read, else its Phase 1 label", () => {
    expect(runDataLabel(listedRun())).toBe("wts-synthetic v1");
    expect(
      runDataLabel(
        listedRun({
          data_version: null,
          dataset: "synthetic",
          dataset_version: "v1",
        }),
      ),
    ).toBe("synthetic v1");
  });

  it("names the model with its prompt style", () => {
    expect(
      runModelLabel({
        model_name: "zeroshot",
        model_version: "1.0",
        prompt_style: "direct",
      }),
    ).toBe("zeroshot 1.0 · direct");
  });

  it("shortens a commit, and says when none was recorded", () => {
    expect(shortCommit("894cee9d9c4df1d500d565cbac029b62cc6a6e3c")).toBe(
      "894cee9d9c4d",
    );
    expect(shortCommit("")).toBe("Not recorded");
    expect(treeText(true)).toMatch(/dirty/);
    expect(treeText(false)).toBe("clean tree");
    expect(treeText(null)).toBe("tree state not recorded");
  });

  it("lists the code fingerprint by path, and the headline figures", () => {
    expect(codeFingerprint(runDetail().environment)).toEqual([
      ["apps/api/src/intentguard/domain", "2671df8c"],
      ["apps/api/src/intentguard/scoring", "a319e52f"],
    ]);
    expect(codeFingerprint({ code_fingerprint: "x" })).toEqual([]);
    expect(runFiguresText(listedRun())).toBe(
      "n=17 · accuracy 0.824 · macro F1 0.798",
    );
    expect(runFiguresText({ n: null, accuracy: null, macro_f1: null })).toBe(
      "—",
    );
  });

  it("reads a train run's training block", () => {
    expect(trainingBlock(notRunDetail())).toMatchObject({ rung: "setfit" });
    expect(trainingBlock(runDetail())).toBeNull();
  });
});

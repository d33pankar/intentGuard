import type { PolicyOut } from "@intentguard/api-client";
import { describe, expect, it } from "vitest";
import { thresholdChoice } from "@/test/experiments";
import {
  bandNumbers,
  clearsSource,
  editedSource,
  filledNumbers,
  initialSource,
  sourceRunId,
} from "./policy-source";

const CURRENT = { source_run_id: "r1" } as PolicyOut;

describe("the policy version's source", () => {
  it("starts from the current version's run, or by hand", () => {
    expect(initialSource(CURRENT)).toEqual({
      state: "carried",
      runId: "r1",
      kind: null,
    });
    // No fusion run fills an average version: its run is a threshold run.
    expect(initialSource({ ...CURRENT, fusion: "average" })).toEqual({
      state: "carried",
      runId: "r1",
      kind: "threshold",
    });
    expect(initialSource({ ...CURRENT, source_run_id: null })).toEqual({
      state: "by_hand",
    });
    expect(initialSource(undefined)).toEqual({ state: "by_hand" });
  });

  it("names the run while it is carried or filled, and none once cleared", () => {
    const filled = {
      state: "filled",
      runId: "r2",
      runName: "h2",
      choice: "1 : 1 · Two-way",
      kind: "threshold",
    } as const;
    expect(sourceRunId(initialSource(CURRENT))).toBe("r1");
    expect(sourceRunId(filled)).toBe("r2");

    const cleared = editedSource(filled, "the threshold");
    expect(cleared).toEqual({
      state: "cleared",
      runId: "r2",
      runName: "h2",
      edited: "the threshold",
    });
    expect(sourceRunId(cleared)).toBeNull();
    expect(editedSource(initialSource(CURRENT), "the model")).toMatchObject({
      state: "cleared",
      runName: null,
    });
  });

  it("leaves numbers stated by hand as they are when edited", () => {
    const byHand = { state: "by_hand" } as const;
    expect(editedSource(byHand, "the threshold")).toBe(byHand);
  });

  it("fills a choice's threshold, band and costs", () => {
    expect(
      filledNumbers(
        thresholdChoice({
          policy: "three_way",
          threshold: 0.6,
          review_low: 0.35,
          review_high: 0.6,
          costs: { false_stop: 5, false_continue: 1, review: 0.1 },
        }),
      ),
    ).toEqual({
      threshold: 0.6,
      review_low: 0.35,
      review_high: 0.6,
      cost_false_stop: 5,
      cost_false_continue: 1,
      cost_review: 0.1,
    });
  });

  it("clears a threshold run on its numbers, score and model, never on the fusion", () => {
    const filled = {
      state: "filled",
      runId: "r2",
      runName: "h2",
      choice: "1 : 1 · Two-way",
      kind: "threshold",
    } as const;
    expect(clearsSource(filled, "threshold")).toBe(true);
    expect(clearsSource(filled, "cost_review")).toBe(true);
    expect(clearsSource(filled, "model_version_id")).toBe(true);
    expect(clearsSource(filled, "fusion")).toBe(false);
    expect(clearsSource(filled, "channel_weights")).toBe(false);
  });

  it("clears a fusion run's fill on what it decided alike, its fusion and weights, never on a cost", () => {
    const weighted = {
      state: "filled",
      runId: "r3",
      runName: "h3",
      choice: "Weighted: call 2, email 0.5, form 1",
      kind: "weighted",
    } as const;
    const learned = { ...weighted, kind: "learned" } as const;
    for (const field of [
      "fusion",
      "channel_weights",
      "score_kind",
      "threshold",
      "review_low",
      "review_high",
      "within_channel",
      "review_on_conflict",
    ] as const) {
      expect(clearsSource(weighted, field)).toBe(true);
    }
    expect(clearsSource(weighted, "cost_false_stop")).toBe(false);
    expect(clearsSource(weighted, "cost_review")).toBe(false);
    expect(clearsSource(learned, "fusion")).toBe(true);
    expect(clearsSource(learned, "review_low")).toBe(true);
    expect(clearsSource(learned, "within_channel")).toBe(true);
    expect(clearsSource(learned, "model_version_id")).toBe(true);
    expect(clearsSource(learned, "cost_false_continue")).toBe(false);
  });

  it("reads a fusion run's band, or nothing when it lacks a number", () => {
    expect(
      bandNumbers({ threshold: 0.55, review_low: 0.35, review_high: 0.7 }),
    ).toEqual({ threshold: 0.55, review_low: 0.35, review_high: 0.7 });
    expect(bandNumbers({ threshold: 0.5, review_low: 0.4 })).toBeNull();
  });

  it("clears a carried run of unknown kind on either kind's fields, and nothing stated by hand", () => {
    const carried = { state: "carried", runId: "r1", kind: null } as const;
    expect(clearsSource(carried, "threshold")).toBe(true);
    expect(clearsSource(carried, "channel_weights")).toBe(true);
    expect(clearsSource(carried, "within_channel")).toBe(true);
    expect(clearsSource(carried, "review_on_conflict")).toBe(true);
    expect(
      clearsSource({ ...carried, kind: "threshold" }, "channel_weights"),
    ).toBe(false);
    expect(clearsSource({ state: "by_hand" }, "threshold")).toBe(false);
  });
});

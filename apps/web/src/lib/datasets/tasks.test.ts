import { describe, expect, it } from "vitest";
import { refused } from "@/test/datasets";
import { closeRefusal, moveOnAfter, nextItemOf, taskSelection } from "./tasks";

describe("taskSelection", () => {
  it("reads what chose a task's items, and leaves out what is not there", () => {
    expect(
      taskSelection({
        campaign_id: "c1",
        event_from: "2026-11-01T00:00:00+00:00",
        event_to: null,
        channel: "call",
        not_in_other_task: true,
        sample_size: 50,
        seed: 7,
        matched: 120,
        chosen: 50,
      }),
    ).toEqual({
      campaignId: "c1",
      eventFrom: "2026-11-01T00:00:00+00:00",
      eventTo: null,
      channel: "call",
      notInOtherTask: true,
      sampleSize: 50,
      seed: 7,
      matched: 120,
      chosen: 50,
    });
    expect(taskSelection({ sample_size: "50", not_in_other_task: 1 })).toEqual(
      expect.objectContaining({
        campaignId: null,
        notInOtherTask: false,
        sampleSize: null,
      }),
    );
  });
});

describe("nextItemOf", () => {
  it("reads the item of a 200, and nothing from a 204's empty body", () => {
    const item = { id: "i1" };
    expect(nextItemOf({ success: true, data: item })).toBe(item);
    expect(nextItemOf({})).toBeNull();
    expect(nextItemOf(undefined)).toBeNull();
  });
});

describe("moveOnAfter", () => {
  it.each([
    ["already_annotated", "annotationRecorded"],
    ["item_complete", "annotationRecorded"],
    ["item_unavailable", "annotationRecorded"],
    // The tasks list must stop offering the closed task to annotate.
    ["task_closed", "annotationTaskClosed"],
    // A case (slice 4.9): its texts moved, or the reader added it.
    ["case_changed", "annotationRecorded"],
    ["adder_not_blind", "annotationRecorded"],
  ])("moves the annotator on after %s, and reads again what %s leaves stale", (code, stale) => {
    expect(moveOnAfter(refused(code, "Refused"))).toEqual({
      notice: expect.any(String),
      stale,
    });
  });

  it("leaves any other problem to the form", () => {
    expect(moveOnAfter(refused("validation_error", "Bad"))).toBeNull();
    expect(moveOnAfter(new Error("network"))).toBeNull();
  });
});

describe("closeRefusal", () => {
  const disputes = refused("task_has_disputes", "Disputed items wait");

  it("says how many disputes wait and where to settle them", () => {
    expect(closeRefusal(disputes, 2)).toBe(
      "2 disputed items wait for an adjudication. Settle each one from the disputed items on this page, then close the task.",
    );
    expect(closeRefusal(disputes, 1)).toMatch(/^A disputed item waits /);
    // The page read the task before the dispute: it cannot say how many.
    expect(closeRefusal(disputes, 0)).toMatch(/^Disputed items wait /);
  });

  it("says a closed task is closed, and anything else as the API words it", () => {
    expect(closeRefusal(refused("task_closed", "x"), 0)).toBe(
      "The task is closed already.",
    );
    expect(closeRefusal(refused("not_found", "Task not found"), 0)).toBe(
      "Task not found",
    );
  });
});

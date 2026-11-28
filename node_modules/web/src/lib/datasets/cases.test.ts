import { describe, expect, it } from "vitest";
import { refused } from "@/test/datasets";
import {
  caseOfDecision,
  caseRefusal,
  itemWindowText,
  openCaseTasks,
} from "./cases";

const CUSTOMER = {
  id: "cust-1",
  mid: "MID-000001",
  full_name: "Asha",
  merged_into_mid: null,
};

describe("caseOfDecision", () => {
  it("names a monthly decision's case by its month alone", () => {
    expect(
      caseOfDecision({
        customer: CUSTOMER,
        campaign_id: "camp-m",
        window_id: "2026-10",
        window_end: "2026-11-01T00:00:00Z",
      }),
    ).toEqual({
      kind: "case",
      customer_id: "cust-1",
      campaign_id: "camp-m",
      window_id: "2026-10",
      window_end: null,
    });
  });

  it("names a rolling decision's case by the decision's end", () => {
    expect(
      caseOfDecision({
        customer: CUSTOMER,
        campaign_id: "camp-r",
        window_id: "rolling_30d",
        window_end: "2026-11-15T09:00:00Z",
      }),
    ).toEqual({
      kind: "case",
      customer_id: "cust-1",
      campaign_id: "camp-r",
      window_id: "rolling_30d",
      window_end: "2026-11-15T09:00:00Z",
    });
  });

  it("offers no case for a per-communication decision", () => {
    expect(
      caseOfDecision({
        customer: CUSTOMER,
        campaign_id: "camp-d",
        window_id: "default",
        window_end: null,
      }),
    ).toBeNull();
  });
});

describe("openCaseTasks", () => {
  it("keeps the open case tasks only", () => {
    const tasks = [
      { id: "a", kind: "case", status: "open" },
      { id: "b", kind: "communication", status: "open" },
      { id: "c", kind: "case", status: "closed" },
    ];
    expect(openCaseTasks(tasks).map((t) => t.id)).toEqual(["a"]);
  });
});

describe("itemWindowText", () => {
  it("names a case item's window, and none for a communication's", () => {
    expect(
      itemWindowText({
        window_id: "2026-10",
        window_start: "2026-10-01T00:00:00Z",
        window_end: "2026-11-01T00:00:00Z",
      }),
    ).toBe("October 2026");
    expect(
      itemWindowText({ window_id: null, window_start: null, window_end: null }),
    ).toBeNull();
  });
});

describe("caseRefusal", () => {
  it("words a known refusal and says what to read again", () => {
    expect(caseRefusal(refused("task_closed", "Closed"))).toEqual({
      message: expect.stringContaining("was closed"),
      stale: "annotationTaskClosed",
    });
    expect(caseRefusal(refused("case_in_task", "Held")).stale).toBeNull();
  });

  it("gives the API's own words for anything else", () => {
    expect(caseRefusal(refused("not_found", "No such customer")).message).toBe(
      "No such customer",
    );
  });
});

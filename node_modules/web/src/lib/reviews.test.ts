import { describe, expect, it } from "vitest";
import {
  CONFLICTS_TAB_HREF,
  conflictHref,
  conflictSourceLabel,
  conflictVerdictLabel,
  guardName,
  idFromSearchParam,
  isConflictVerdict,
  isVerdict,
  labelForVerdict,
  mergeStanding,
  overrideVerdict,
  queueItemHref,
  queueTab,
  REASON_RULE,
  slaStanding,
  submittedText,
  verdictOf,
  waitingTime,
} from "./reviews";

const HOUR = 3_600_000;
const NOW = Date.parse("2026-11-01T12:00:00Z");

const IN_REVIEW = {
  status: "REQUIRES_REVIEW",
  engine_resolution: null,
  to_stop: null,
};
const CONTINUE = {
  status: "DECIDED",
  engine_resolution: "Interested",
  to_stop: false,
};
const STOP = {
  status: "DECIDED",
  engine_resolution: "Not interested",
  to_stop: true,
};

describe("verdicts", () => {
  it("knows the two verdicts and nothing else", () => {
    expect(isVerdict("interested")).toBe(true);
    expect(isVerdict("not_interested")).toBe(true);
    expect(isVerdict("not_contacted")).toBe(false);
    expect(isVerdict(undefined)).toBe(false);
  });

  it("suggests the label a verdict implies", () => {
    expect(labelForVerdict("interested")).toBe("INTERESTED");
    expect(labelForVerdict("not_interested")).toBe("DISENGAGED");
  });

  it("reads the verdict a decided decision carries, none while it waits", () => {
    expect(verdictOf(CONTINUE)).toBe("interested");
    expect(verdictOf(STOP)).toBe("not_interested");
    expect(verdictOf(IN_REVIEW)).toBeNull();
  });

  it("starts an override from the other verdict, since keeping it changes nothing", () => {
    expect(overrideVerdict(CONTINUE)).toBe("not_interested");
    expect(overrideVerdict(STOP)).toBe("interested");
    expect(overrideVerdict(IN_REVIEW)).toBeNull();
  });

  it("states the reason rule with the API's bounds", () => {
    expect(REASON_RULE).toBe("Give a reason of 10 to 1,000 characters");
  });
});

describe("slaStanding", () => {
  it("is none without an SLA", () => {
    expect(slaStanding({ due_at: null, overdue: false }, NOW)).toEqual({
      state: "none",
    });
  });

  it("says how long is left before the due time", () => {
    const due_at = new Date(NOW + 45 * HOUR + 30 * 60_000).toISOString();
    expect(slaStanding({ due_at, overdue: false }, NOW)).toEqual({
      state: "due",
      text: "Due in 45 h",
    });
  });

  it("is overdue when the API says so or the due time has passed since", () => {
    const past = new Date(NOW - HOUR).toISOString();
    const future = new Date(NOW + HOUR).toISOString();
    expect(slaStanding({ due_at: past, overdue: false }, NOW).state).toBe(
      "overdue",
    );
    expect(slaStanding({ due_at: future, overdue: true }, NOW)).toEqual({
      state: "overdue",
      text: "Overdue",
    });
  });
});

describe("waitingTime", () => {
  it("reads the time since the item entered the queue", () => {
    expect(
      waitingTime(new Date(NOW - 3 * HOUR - 20 * 60_000).toISOString(), NOW),
    ).toBe("3 h");
    expect(waitingTime("not a date", NOW)).toBe("—");
  });
});

describe("guardName", () => {
  it("names the guards a queue row shows, and nothing when none fired", () => {
    expect(guardName("bare_reply")).toBe("bare reply");
    expect(guardName("opt_out")).toBe("opt-out");
    expect(guardName("")).toBe("");
    expect(guardName("new_rule")).toBe("new rule");
  });
});

describe("queueItemHref", () => {
  it("names the decision in the path and the communication in the query", () => {
    expect(queueItemHref("d1", "k1")).toBe(
      "/review/decisions/d1?communication=k1",
    );
    expect(queueItemHref("d1", null)).toBe("/review/decisions/d1");
  });
});

describe("idFromSearchParam", () => {
  const ID = "0193a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";

  it("takes a UUID, the first when the parameter repeats", () => {
    expect(idFromSearchParam(ID)).toBe(ID);
    expect(idFromSearchParam([ID, "other"])).toBe(ID);
  });

  it("refuses anything else", () => {
    expect(idFromSearchParam(undefined)).toBeNull();
    expect(idFromSearchParam("")).toBeNull();
    expect(idFromSearchParam("../../etc")).toBeNull();
    expect(idFromSearchParam(["nope", ID])).toBeNull();
  });
});

describe("queueTab", () => {
  it("opens the tab a link names, else the decisions", () => {
    expect(queueTab("conflicts")).toBe("conflicts");
    expect(queueTab(["conflicts", "decisions"])).toBe("conflicts");
    expect(queueTab("decisions")).toBe("decisions");
    expect(queueTab(undefined)).toBe("decisions");
    expect(queueTab("everything")).toBe("decisions");
    expect(CONFLICTS_TAB_HREF).toBe("/review?tab=conflicts");
  });
});

describe("conflictHref", () => {
  it("addresses a conflict's page by id, kept inside its path segment", () => {
    expect(conflictHref("f1")).toBe("/review/conflicts/f1");
    expect(conflictHref("a/b?c")).toBe("/review/conflicts/a%2Fb%3Fc");
  });
});

describe("conflict verdicts", () => {
  it("knows the three verdicts and how each reads", () => {
    expect(isConflictVerdict("same_customer")).toBe(true);
    expect(isConflictVerdict("interested")).toBe(false);
    expect(isConflictVerdict(undefined)).toBe(false);
    expect(conflictVerdictLabel("same_customer")).toBe("Same customer");
    expect(conflictVerdictLabel("different_customers")).toBe(
      "Different customers",
    );
    expect(conflictVerdictLabel("not_actionable")).toBe("Not actionable");
    // The API may add a verdict first: shown in words.
    expect(conflictVerdictLabel("split_later")).toBe("Split Later");
  });

  it("says where a conflict was first seen", () => {
    expect(conflictSourceLabel("communication")).toBe("a call upload");
    expect(conflictSourceLabel("contact_attempt")).toBe(
      "a contact attempt import",
    );
    expect(conflictSourceLabel("customer_form")).toBe("the customers page");
    expect(conflictSourceLabel("bulk_sync")).toBe("bulk sync");
  });
});

describe("submittedText", () => {
  it("reads a submitted value as text, and nothing else", () => {
    const submitted = { phone: " +91 98765 43210 ", email: null, n: 7 };
    expect(submittedText(submitted, "phone")).toBe("+91 98765 43210");
    expect(submittedText(submitted, "email")).toBe("");
    expect(submittedText(submitted, "n")).toBe("");
    expect(submittedText(submitted, "full_name")).toBe("");
  });
});

describe("mergeStanding", () => {
  const survivor = { mid: "MID-000001", merged_into_mid: null };

  it("offers the merge while both customers stand apart", () => {
    expect(
      mergeStanding({ mid: "MID-000002", merged_into_mid: null }, survivor),
    ).toEqual({ state: "pending" });
  });

  it("says the merge is done once the other resolves to the survivor", () => {
    expect(
      mergeStanding(
        { mid: "MID-000002", merged_into_mid: "MID-000001" },
        survivor,
      ),
    ).toEqual({ state: "merged" });
  });

  it("names where the other went when it was merged elsewhere", () => {
    expect(
      mergeStanding(
        { mid: "MID-000002", merged_into_mid: "MID-000009" },
        survivor,
      ),
    ).toEqual({ state: "elsewhere", into: "MID-000009" });
  });

  it("holds the merge back when the survivor was merged since: merges stay one hop deep", () => {
    expect(
      mergeStanding(
        { mid: "MID-000002", merged_into_mid: null },
        { mid: "MID-000001", merged_into_mid: "MID-000009" },
      ),
    ).toEqual({ state: "blocked", into: "MID-000009" });
  });
});

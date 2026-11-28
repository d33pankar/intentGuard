import { describe, expect, it } from "vitest";
import {
  attemptsRatio,
  attemptsSentence,
  currentDecisionLabel,
  PAIR_STATUSES,
  statusLabel,
  statusTone,
} from "./status";

describe("vocabulary", () => {
  it("names every status the API derives, in its order of precedence", () => {
    expect(PAIR_STATUSES.map((s) => [s, statusLabel(s)])).toEqual([
      ["needs_review", "Needs review"],
      ["interested", "Interested"],
      ["not_interested", "Not interested"],
      ["awaiting_decision", "Awaiting decision"],
      ["contacted", "Contacted"],
      ["not_contacted", "Not contacted"],
    ]);
  });

  it("reads a status it does not know by its words", () => {
    expect(statusLabel("on_hold")).toBe("On Hold");
    // Not a label: a name every plain object inherits.
    expect(statusLabel("constructor")).toBe("Constructor");
  });
});

describe("statusTone", () => {
  it("gives the three statuses a decision gives the decision pill's tones", () => {
    expect(statusTone("interested")).toBe("continue");
    expect(statusTone("not_interested")).toBe("stop");
    expect(statusTone("needs_review")).toBe("review");
  });

  it("draws the statuses no decision gives in neutral tones, and one it does not know as a customer only tried", () => {
    const neutral = ["awaiting_decision", "contacted", "not_contacted"].map(
      statusTone,
    );
    expect(neutral).toEqual(["owed", "reached", "tried"]);
    expect(statusTone("on_hold")).toBe("tried");
    expect(statusTone("toString")).toBe("tried");
  });
});

describe("attemptsRatio", () => {
  it("reads the attempts that reached the customer over the failed ones", () => {
    expect(attemptsRatio({ attempts_successful: 1, attempts_failed: 3 })).toBe(
      "1 / 3",
    );
    expect(attemptsRatio({ attempts_successful: 0, attempts_failed: 0 })).toBe(
      "0 / 0",
    );
    expect(
      attemptsRatio({ attempts_successful: 1_200, attempts_failed: 10_000 }),
    ).toBe("1,200 / 10,000");
  });
});

describe("attemptsSentence", () => {
  it("counts the attempts and how many connected", () => {
    expect(
      attemptsSentence({ attempts_total: 4, attempts_successful: 1 }),
    ).toBe("4 attempts, 1 connected");
    expect(
      attemptsSentence({ attempts_total: 1, attempts_successful: 0 }),
    ).toBe("1 attempt, 0 connected");
    expect(
      attemptsSentence({ attempts_total: 10_000, attempts_successful: 2_500 }),
    ).toBe("10,000 attempts, 2,500 connected");
  });

  it("says so when the pair is known only from its communications", () => {
    expect(
      attemptsSentence({ attempts_total: 0, attempts_successful: 0 }),
    ).toBe("No attempts");
  });
});

describe("currentDecisionLabel", () => {
  it("reads a decided version by its resolution", () => {
    expect(
      currentDecisionLabel({
        decision_status: "DECIDED",
        engine_resolution: "Interested",
      }),
    ).toBe("Interested");
    expect(
      currentDecisionLabel({
        decision_status: "DECIDED",
        engine_resolution: "Not interested",
      }),
    ).toBe("Not interested");
  });

  it("reads a version without a resolution as waiting for review", () => {
    expect(
      currentDecisionLabel({
        decision_status: "REQUIRES_REVIEW",
        engine_resolution: null,
      }),
    ).toBe("Needs review");
    expect(
      currentDecisionLabel({
        decision_status: "DECIDED",
        engine_resolution: null,
      }),
    ).toBe("Needs review");
  });
});

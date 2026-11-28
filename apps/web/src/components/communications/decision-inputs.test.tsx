import type { DecisionInputOut } from "@intentguard/api-client";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { DecisionInputs, fusedScoreNote, windowFacts } from "./decision-inputs";

/*
 * A fused version's inputs and score in words (ADR-0035). Under a learned
 * fusion (slice 4.9) the score is the learned fusion of the inputs, not a
 * weighted sum: an input's `weight_used` is average's share, which does not
 * weigh it, so no input shows one.
 */

function input(fields: Partial<DecisionInputOut> = {}): DecisionInputOut {
  return {
    assessment_id: "a1",
    communication_id: "k1",
    availability: "present",
    channel: "call",
    score_kind: "raw",
    score_used: 0.62,
    review_reason: "",
    weight_used: 0.5,
    ...fields,
  };
}

const INPUTS = [
  input(),
  input({
    assessment_id: "a2",
    communication_id: "k2",
    channel: "email",
    score_used: 0.81,
  }),
];

describe("DecisionInputs", () => {
  it("shows each input's share of a weighted or average fusion", () => {
    render(<DecisionInputs inputs={INPUTS} fusion="weighted" />);

    expect(screen.getAllByTestId("decision-input")[0]).toHaveTextContent(
      "Call0.62 rawshare 0.50 · counted",
    );
  });

  it("shows no share under a learned fusion: no input's share weighs its score", () => {
    render(<DecisionInputs inputs={INPUTS} fusion="learned" />);
    const lines = screen.getAllByTestId("decision-input");

    expect(lines).toHaveLength(2);
    for (const line of lines) {
      expect(line).not.toHaveTextContent("share");
    }
    expect(lines[1]).toHaveTextContent("Email0.81 rawcounted");
  });
});

describe("fusedScoreNote", () => {
  it("says a learned version's score is the learned fusion of its inputs, never a weighted sum", () => {
    expect(fusedScoreNote(INPUTS, "learned")).toBe(
      "the learned fusion of the counted inputs' raw scores, not a weighted sum",
    );
    expect(fusedScoreNote(INPUTS, "weighted")).toBe(
      "the counted inputs' raw scores, weighted by their shares",
    );
    expect(fusedScoreNote(INPUTS)).toBe(
      "the counted inputs' raw scores, weighted by their shares",
    );
    expect(
      fusedScoreNote([input({ availability: "unusable" })], "learned"),
    ).toBe("no input counted; 0.50 is the no-signal score");
  });

  it("names a learned version's fusion in its window line", () => {
    expect(
      windowFacts({
        window_id: "2026-10",
        window_start: "2026-10-01T00:00:00Z",
        window_end: "2026-11-01T00:00:00Z",
        fusion: "learned",
        missing_channels: [],
      }),
    ).toBe("October 2026 · fused by learned");
  });
});

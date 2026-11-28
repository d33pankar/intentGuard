import type { DecisionInputOut, DecisionOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@intentguard/api-client", () => ({
  // The inputs' texts never arrive: these tests read the decision's own lines.
  communicationsGetOptions: (options: {
    path: { communication_id: string };
  }) => ({
    queryKey: [{ _id: "communicationsGet", path: options.path }],
    queryFn: () => new Promise(() => {}),
  }),
}));

import { FusedDecisionCard, FusedInputs } from "./fused-inputs";

function input(fields: Partial<DecisionInputOut> = {}): DecisionInputOut {
  return {
    assessment_id: "a1",
    communication_id: "k1",
    availability: "present",
    channel: "call",
    score_kind: "calibrated",
    score_used: 0.62,
    review_reason: "",
    weight_used: 0.5,
    ...fields,
  };
}

/** October's decision fused by learned numbers: a call and an email. */
const LEARNED = {
  id: "d2",
  version: 2,
  window_id: "2026-10",
  window_start: "2026-10-01T00:00:00Z",
  window_end: "2026-11-01T00:00:00Z",
  aggregate_score: 0.87,
  fusion: "learned",
  missing_channels: [],
  inputs: [
    input(),
    input({ assessment_id: "a2", communication_id: "k2", channel: "email" }),
  ],
} as unknown as DecisionOut;

function wrap(children: ReactNode) {
  return (
    <QueryClientProvider client={new QueryClient()}>
      {children}
    </QueryClientProvider>
  );
}

describe("a decision fused by learned numbers, under review (slice 4.9)", () => {
  it("says its score is the learned fusion of its inputs", () => {
    render(<FusedDecisionCard decision={LEARNED} />);

    expect(screen.getByTestId("fused-decision")).toHaveTextContent(
      "Its raw score is 0.87: the learned fusion of the counted inputs' raw scores, not a weighted sum.",
    );
    expect(screen.getByTestId("fused-decision-window")).toHaveTextContent(
      "fused by learned",
    );
  });

  it("shows no input's share, which does not weigh the score", () => {
    render(wrap(<FusedInputs decision={LEARNED} />));

    const readings = screen.getAllByTestId("fused-input-reading");
    expect(readings).toHaveLength(2);
    for (const reading of readings) {
      expect(reading).toHaveTextContent("0.62 calibrated · counted");
      expect(reading).not.toHaveTextContent("share");
    }
  });

  it("keeps the shares of a weighted decision", () => {
    render(wrap(<FusedInputs decision={{ ...LEARNED, fusion: "weighted" }} />));

    expect(screen.getAllByTestId("fused-input-reading")[0]).toHaveTextContent(
      "0.62 calibrated · share 0.50 · counted",
    );
  });
});

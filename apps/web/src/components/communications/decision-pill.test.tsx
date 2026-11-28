import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { DecisionPill, decisionLabel, decisionTone } from "./decision-pill";

describe("decision pill", () => {
  it("maps the decision to a tone and a label", () => {
    expect(decisionTone(null)).toBe("pending");
    expect(
      decisionTone({
        status: "DECIDED",
        engine_resolution: "Interested",
        to_stop: false,
      }),
    ).toBe("continue");
    expect(
      decisionTone({
        status: "DECIDED",
        engine_resolution: "Not interested",
        to_stop: true,
      }),
    ).toBe("stop");
    expect(
      decisionTone({
        status: "REQUIRES_REVIEW",
        engine_resolution: null,
        to_stop: null,
      }),
    ).toBe("review");
    expect(decisionLabel(null)).toMatch(/scoring/i);
  });

  it("never shows the contact-history state", () => {
    render(
      <DecisionPill
        decision={{
          status: "REQUIRES_REVIEW",
          engine_resolution: null,
          to_stop: null,
        }}
      />,
    );
    const pill = screen.getByTestId("decision-pill");
    expect(pill).toHaveTextContent("Needs review");
    expect(pill).toHaveAttribute("data-tone", "review");
    expect(pill.textContent).not.toMatch(/not contacted/i);
  });
});

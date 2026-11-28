import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { DecisionAuthorBadge } from "./decision-author-badge";

describe("DecisionAuthorBadge", () => {
  it("names the person behind a review or an override", () => {
    const { rerender } = render(
      <DecisionAuthorBadge
        decision={{ source: "review", author_display: "a@lab.test" }}
      />,
    );
    expect(screen.getByTestId("decision-author")).toHaveTextContent(
      "Reviewed by a@lab.test",
    );

    rerender(
      <DecisionAuthorBadge
        decision={{ source: "override", author_display: "a@lab.test" }}
      />,
    );
    expect(screen.getByTestId("decision-author")).toHaveTextContent(
      "Overridden by a@lab.test",
    );
  });

  it("says only how a version came to be when it has no author", () => {
    render(
      <DecisionAuthorBadge
        decision={{ source: "review", author_display: "" }}
      />,
    );

    expect(screen.getByTestId("decision-author")).toHaveTextContent(
      /^Reviewed$/,
    );
  });

  it("draws nothing for the engine's versions or without a decision", () => {
    const { container, rerender } = render(
      <DecisionAuthorBadge
        decision={{ source: "engine", author_display: "Engine" }}
      />,
    );
    expect(container).toBeEmptyDOMElement();

    rerender(<DecisionAuthorBadge decision={null} />);
    expect(container).toBeEmptyDOMElement();
  });
});

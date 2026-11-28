import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ItemStatePill, TaskStatusPill } from "./dataset-pills";

describe("TaskStatusPill", () => {
  it.each([
    ["open", "Open"],
    ["closed", "Closed"],
    ["archived", "Archived"],
  ])("names the %s status", (status, label) => {
    render(<TaskStatusPill status={status} />);

    const pill = screen.getByTestId("task-status");
    expect(pill).toHaveTextContent(label);
    expect(pill).toHaveAttribute("data-status", status);
  });
});

describe("ItemStatePill", () => {
  it("draws a dispute apart, in navy: it waits for a person", () => {
    render(<ItemStatePill state="disputed" />);

    const pill = screen.getByTestId("item-state");
    expect(pill).toHaveTextContent("Disputed");
    expect(pill.className).toContain("bg-brand-navy");
  });

  it("never draws a state in the decision pills' colours", () => {
    for (const state of [
      "open",
      "agreed",
      "disputed",
      "adjudicated",
      "unavailable",
      "new",
    ]) {
      const { unmount } = render(<ItemStatePill state={state} />);
      expect(screen.getByTestId("item-state").className).not.toMatch(
        /emerald|red|amber/,
      );
      unmount();
    }
  });
});

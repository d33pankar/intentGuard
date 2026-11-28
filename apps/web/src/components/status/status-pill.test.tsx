import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { TONE_CLASSES } from "@/components/communications/decision-pill";
import { PAIR_STATUSES, statusLabel } from "@/lib/status";
import { StatusPill } from "./status-pill";

/** The colours reserved for decision pills. */
const DECISION_COLOURS = /emerald|red-|amber/;

/** One pill per status, in the order given. */
function pills(statuses: readonly string[]): HTMLElement[] {
  render(
    <div>
      {statuses.map((status) => (
        <StatusPill key={status} status={status} />
      ))}
    </div>,
  );
  return screen.getAllByTestId("status-pill");
}

describe("StatusPill", () => {
  it("names each status and says which one it is", () => {
    const drawn = pills(PAIR_STATUSES);

    expect(drawn.map((pill) => pill.textContent)).toEqual(
      PAIR_STATUSES.map(statusLabel),
    );
    expect(drawn.map((pill) => pill.getAttribute("data-status"))).toEqual([
      ...PAIR_STATUSES,
    ]);
  });

  it.each([
    ["interested", "continue"],
    ["not_interested", "stop"],
    ["needs_review", "review"],
  ] as const)("draws %s in the decision pill's %s colours", (status, tone) => {
    const [pill] = pills([status]);

    expect(pill).toHaveAttribute("data-tone", tone);
    expect(pill.className).toContain(TONE_CLASSES[tone]);
  });

  it("keeps the decision colours off the statuses no decision gives, each in a tone of its own", () => {
    const neutral = pills(["awaiting_decision", "contacted", "not_contacted"]);

    for (const pill of neutral) {
      expect(pill.className).not.toMatch(DECISION_COLOURS);
    }
    expect(neutral.map((pill) => pill.getAttribute("data-tone"))).toEqual([
      "owed",
      "reached",
      "tried",
    ]);
    expect(new Set(neutral.map((pill) => pill.className)).size).toBe(3);
  });

  it("draws a status it does not know neutrally, by its words", () => {
    const [pill] = pills(["on_hold"]);

    expect(pill).toHaveTextContent("On Hold");
    expect(pill).toHaveAttribute("data-status", "on_hold");
    expect(pill.className).not.toMatch(DECISION_COLOURS);
  });
});

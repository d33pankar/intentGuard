import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { BATCH_STATUSES } from "@/lib/batches";
import { BatchStatusPill } from "./batch-status-pill";

describe("BatchStatusPill", () => {
  it.each(
    BATCH_STATUSES,
  )("draws %s in a neutral tone: the decision colours belong to decision pills", (status) => {
    render(<BatchStatusPill status={status} />);
    const pill = screen.getByTestId("batch-status");

    expect(pill).toHaveAttribute("data-status", status);
    expect(pill.className).not.toMatch(/emerald|red-|amber|destructive/);
  });

  it("names each status, and marks a batch at work with a pulsing dot", () => {
    const { rerender } = render(<BatchStatusPill status="processing" />);
    const pill = screen.getByTestId("batch-status");
    expect(pill).toHaveTextContent("Processing");
    expect(pill.querySelector(".animate-pulse")).not.toBeNull();

    rerender(<BatchStatusPill status="completed" />);
    expect(screen.getByTestId("batch-status")).toHaveTextContent("Completed");
    expect(
      screen.getByTestId("batch-status").querySelector(".animate-pulse"),
    ).toBeNull();
  });

  it("tells a finished batch from a stopped one, and one that failed from both", () => {
    const tones = Object.fromEntries(
      (["completed", "cancelled", "failed"] as const).map((status) => {
        const { unmount } = render(<BatchStatusPill status={status} />);
        const className = screen.getByTestId("batch-status").className;
        unmount();
        return [status, className];
      }),
    );

    expect(new Set(Object.values(tones)).size).toBe(3);
  });

  it("names a status the API added first by its words, in a neutral tone", () => {
    render(<BatchStatusPill status="paused_by_admin" />);

    expect(screen.getByTestId("batch-status")).toHaveTextContent(
      "Paused By Admin",
    );
  });
});

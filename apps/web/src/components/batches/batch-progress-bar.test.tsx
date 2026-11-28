import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { BatchProgressBar } from "./batch-progress-bar";

describe("BatchProgressBar", () => {
  it.each([
    [0, 4, "0"],
    [3, 4, "75"],
    [4, 4, "100"],
    // Nothing staged yet: an empty bar.
    [0, 0, "0"],
  ])("shows %i of %i records settled as %s%%", (settled, total, percent) => {
    render(<BatchProgressBar progress={{ settled, total }} />);
    const bar = screen.getByRole("progressbar", { name: "Records settled" });

    expect(bar).toHaveAttribute("value", percent);
    expect(bar).toHaveAttribute("max", "100");
  });
});

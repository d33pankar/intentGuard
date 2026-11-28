import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { progressOf } from "@/test/datasets";
import { TaskProgressCard } from "./task-progress-card";

describe("TaskProgressCard", () => {
  it("counts the items by state, and how many were read twice", () => {
    render(
      <TaskProgressCard
        progress={progressOf({
          open: 5,
          agreed: 3,
          disputed: 1,
          adjudicated: 1,
          unavailable: 0,
        })}
      />,
    );

    expect(screen.getByTestId("progress-open")).toHaveTextContent("5");
    expect(screen.getByTestId("progress-agreed")).toHaveTextContent("3");
    expect(screen.getByTestId("progress-disputed")).toHaveTextContent("1");
    expect(screen.getByTestId("progress-adjudicated")).toHaveTextContent("1");
    expect(screen.getByTestId("progress-unavailable")).toHaveTextContent("0");
    expect(screen.getByTestId("read-progress-text")).toHaveTextContent(
      "5 of 10 read twice",
    );
    const bar = screen.getByRole("progressbar", { name: "Items read twice" });
    expect(bar).toHaveAttribute("value", "50");
  });
});

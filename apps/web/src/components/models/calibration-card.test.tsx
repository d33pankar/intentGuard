import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { builtin, calibration } from "@/test/models";
import { CalibrationCard } from "./calibration-card";

describe("CalibrationCard", () => {
  it("shows the calibration's method, fit, figures before and after, and its run", () => {
    render(
      <CalibrationCard
        model={builtin({ calibrations: [calibration()] })}
        canReadRuns
      />,
    );
    const entry = screen.getByTestId("calibration-entry");

    expect(within(entry).getByTestId("calibration-method")).toHaveTextContent(
      /^Isotonic/,
    );
    expect(within(entry).getByTestId("calibration-fit")).toHaveTextContent(
      "wts-synthetic v1, train split: 16 items, 5 folds, seed 0Left out: 6 guard items",
    );
    expect(entry).toHaveTextContent("c".repeat(64));
    expect(entry).toHaveTextContent(
      "None (the model takes no prompt) · the style it scores with, so a policy may read it",
    );
    expect(within(entry).getByTestId("calibration-brier")).toHaveTextContent(
      "Brier scoren = 90.2100.110 – 0.3300.1400.060 – 0.250",
    );
    expect(within(entry).getByTestId("calibration-ece")).toHaveTextContent(
      "Expected calibration errorn = 90.1800.080 – 0.3600.0900.030 – 0.220",
    );
    expect(within(entry).getByTestId("calibration-targets")).toHaveTextContent(
      "Interested 1, Uncertain 0.5, Disengaged 0",
    );
    expect(within(entry).getByTestId("calibration-scored")).toHaveTextContent(
      "Before and after score the Interested and Disengaged items the model judged only (9 of them)",
    );
    expect(within(entry).getByTestId("calibration-run-link")).toHaveAttribute(
      "href",
      "/experiments/runs/run-cal-1",
    );
    expect(within(entry).getAllByTestId("reliability-bin")).toHaveLength(10);
  });

  it("names the run by id alone for a member who does not read runs", () => {
    render(
      <CalibrationCard
        model={builtin({ calibrations: [calibration()] })}
        canReadRuns={false}
      />,
    );

    expect(screen.queryByTestId("calibration-run-link")).toBeNull();
    expect(screen.getByTestId("calibration-entry")).toHaveTextContent(
      "run run-cal-",
    );
  });

  it("lists the style the model scores with first", () => {
    render(
      <CalibrationCard
        model={builtin({
          default_prompt_style: "direct",
          calibrations: [
            calibration({ id: "c1", prompt_style: "literal" }),
            calibration({ id: "c2", prompt_style: "direct", method: "platt" }),
          ],
        })}
        canReadRuns
      />,
    );

    expect(
      screen
        .getAllByTestId("calibration-entry")
        .map((e) => e.getAttribute("data-style")),
    ).toEqual(["direct", "literal"]);
    expect(screen.getAllByTestId("calibration-method")[0]).toHaveTextContent(
      /^Platt/,
    );
  });

  it("says an uncalibrated model's scores are raw, and how one is fitted", () => {
    render(
      <CalibrationCard
        model={builtin({ default_prompt_style: "direct", calibrations: [] })}
        canReadRuns
      />,
    );

    expect(screen.getByTestId("calibration-none")).toHaveTextContent(
      "Not calibrated: its scores are raw, so a policy version on calibrated scores cannot name it. A calibration is fitted from the command line by a calibrate config (run_experiment) for the direct prompt style.",
    );
  });
});

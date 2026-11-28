import { describe, expect, it } from "vitest";
import { runDetail } from "@/test/experiments";
import {
  breakdown,
  confusionMatrix,
  formatInterval,
  intervalFigure,
  isWrong,
  shareFigures,
} from "./metrics";

describe("confusionMatrix", () => {
  it("reads the labels and the rows, gold down and predicted across", () => {
    expect(confusionMatrix(runDetail().metrics)).toEqual({
      labels: ["INTERESTED", "UNCERTAIN", "DISENGAGED"],
      rows: [
        [1, 0, 0],
        [0, 0, 0],
        [1, 0, 1],
      ],
    });
  });

  it("reads nothing of another shape", () => {
    expect(confusionMatrix({})).toBeNull();
    expect(
      confusionMatrix({
        confusion_matrix: { labels: ["A", "B"], rows_true_cols_pred: [[1]] },
      }),
    ).toBeNull();
    expect(
      confusionMatrix({
        confusion_matrix: { labels: ["A"], rows_true_cols_pred: [["1"]] },
      }),
    ).toBeNull();
  });
});

describe("breakdown", () => {
  it("gives each scenario's accuracy with the run's rows of it", () => {
    const run = runDetail();
    expect(breakdown(run.metrics, run.rows, "scenario")).toEqual([
      { value: "clear_interest", accuracy: 1, n: 1, correct: 1 },
      { value: "explicit_rejection", accuracy: 0.5, n: 2, correct: 1 },
    ]);
    expect(breakdown(run.metrics, run.rows, "style")).toEqual([]);
    expect(breakdown(run.metrics, [], "scenario")[0]).toMatchObject({
      n: null,
      correct: null,
    });
  });
});

describe("shareFigures", () => {
  it("lists the shares present, in order, each with its interval or none", () => {
    const figures = shareFigures(runDetail().metrics);
    expect(figures.map((f) => f.key)).toEqual([
      "accuracy",
      "macro_f1",
      "false_stop_rate",
      "false_continue_rate",
      "review_rate",
    ]);
    expect(figures[0].interval).toEqual({
      low: 0.208,
      high: 0.939,
      n: 3,
      method: "wilson",
    });
    expect(figures[2].interval).toBeNull();
  });

  it("leaves out a rate with nothing to count", () => {
    expect(
      shareFigures({ accuracy: 0.5, false_stop_rate: null }).map((f) => f.key),
    ).toEqual(["accuracy"]);
  });

  it("formats an interval to three places, and reads none of another shape", () => {
    expect(formatInterval({ low: 0.2, high: 1 })).toBe("0.200 – 1.000");
    expect(intervalFigure({ low: "0.2", high: 1 })).toBeNull();
  });
});

describe("isWrong", () => {
  it("is a row whose predicted label is not its gold one", () => {
    expect(isWrong({ expected: "INTERESTED", predicted: "UNCERTAIN" })).toBe(
      true,
    );
    expect(isWrong({ expected: "INTERESTED", predicted: "INTERESTED" })).toBe(
      false,
    );
  });
});

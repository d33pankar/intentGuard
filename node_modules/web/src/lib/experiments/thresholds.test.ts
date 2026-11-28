import { describe, expect, it } from "vitest";
import {
  interval,
  runThreshold,
  thresholdChoice,
  thresholdFigures,
} from "@/test/experiments";
import {
  byCostRatio,
  choiceOptionLabel,
  choicePolicyText,
  choiceValuesText,
  chosenByText,
  fillableChoices,
  formatBounds,
  formatLoss,
  formatRatio,
  lossScale,
  numbersText,
  objectiveLabel,
  policyLabel,
  reviewCostsText,
  runsForStyle,
  sourceMismatchText,
  tiedText,
  verdictLabel,
} from "./thresholds";

describe("the threshold vocabulary", () => {
  it("names policies, objectives and verdicts, and reads a new value in words", () => {
    expect(policyLabel("three_way")).toBe("Three-way");
    expect(policyLabel("four_way")).toBe("Four Way");
    expect(objectiveLabel("expected_loss")).toBe("Expected loss");
    expect(objectiveLabel(null)).toBe("C_FC / (C_FS + C_FC)");
    expect(chosenByText("expected_loss")).toBe("by expected loss");
    expect(chosenByText(null)).toBe("at C_FC / (C_FS + C_FC)");
    expect(verdictLabel("not_supported")).toBe("Not supported");
  });

  it("states ratios, values and lists without trailing zeros", () => {
    expect(formatRatio(5)).toBe("5 : 1");
    expect(formatRatio(2.5)).toBe("2.5 : 1");
    expect(numbersText([1, 2, 5, 10])).toBe("1, 2, 5 and 10");
    expect(numbersText([0.1])).toBe("0.1");
    expect(numbersText([])).toBe("none");
  });
});

describe("a choice", () => {
  it("reads as its threshold, or its band", () => {
    expect(choiceValuesText(thresholdChoice())).toBe("0.4245");
    const band = thresholdChoice({
      policy: "three_way",
      review_low: 0.35,
      review_high: 0.6,
      threshold: 0.6,
      costs: { false_stop: 5, false_continue: 1, review: 0.2 },
    });
    expect(choiceValuesText(band)).toBe("0.35 – 0.6");
    expect(choicePolicyText(band)).toBe("Three-way, review 0.2");
    expect(choiceOptionLabel({ ...band, cost_ratio: 5 })).toBe(
      "5 : 1 · Three-way, review 0.2 · Expected loss · band 0.35 – 0.6",
    );
    expect(choiceOptionLabel(thresholdChoice({ objective: "accuracy" }))).toBe(
      "1 : 1 · Two-way · Accuracy · threshold 0.4245",
    );
  });

  it("marks a tie only when another candidate did as well", () => {
    expect(tiedText(1)).toBeNull();
    expect(tiedText(null)).toBeNull();
    expect(tiedText(4)).toBe("tied with 3 more");
  });
});

describe("fillableChoices", () => {
  it("offers the two-way and three-way choices with their place, never the analytic row", () => {
    const block = runThreshold();
    const offered = fillableChoices(block);

    expect(offered.map(({ choice }) => choice.policy)).not.toContain(
      "analytic",
    );
    expect(offered).toHaveLength(6);
    for (const { index, choice } of offered) {
      expect(block.choices[index]).toBe(choice);
    }
  });
});

describe("byCostRatio", () => {
  it("groups the choices by ratio in the block's order", () => {
    const groups = byCostRatio(runThreshold().choices);

    expect(groups.map((g) => g.ratio)).toEqual([1, 5]);
    expect(groups[0].choices.map((c) => c.policy)).toEqual([
      "two_way",
      "two_way",
      "three_way",
      "three_way",
      "analytic",
    ]);
  });
});

describe("lossScale", () => {
  it("is the largest loss bound of the ratio, so a loss above 1 still fits", () => {
    const choices = [
      thresholdChoice({
        figures: thresholdFigures({ loss: interval(0.6, 0, 1.875) }),
      }),
      thresholdChoice(),
    ];
    expect(lossScale(choices)).toBe(1.875);
    expect(
      lossScale([
        thresholdChoice({
          figures: thresholdFigures({ loss: interval(0, 0, 0) }),
        }),
      ]),
    ).toBe(1);
  });
});

describe("runsForStyle", () => {
  const runs = [
    { id: "a", prompt_style: "" },
    { id: "b", prompt_style: "direct" },
  ];

  it("keeps the runs that chose for the model's own style", () => {
    expect(runsForStyle(runs, "direct").map((r) => r.id)).toEqual(["b"]);
    expect(runsForStyle(runs, "").map((r) => r.id)).toEqual(["a"]);
  });

  it("keeps every run when the model's style is unknown: the API judges", () => {
    expect(runsForStyle(runs, undefined)).toHaveLength(2);
  });
});

describe("sourceMismatchText", () => {
  it.each([
    [
      "is not a threshold run this organization may read",
      "not a threshold or fusion run this organization may read",
    ],
    // A fusion run's refusals (slice 4.9), by their detail.
    ["The run chose on other scores", "change the score"],
    [
      "The weights are not the ones the run chose",
      "edit a weight to state them by hand",
    ],
    [
      "The learned numbers are not the ones the run fitted",
      "fill them again from the run",
    ],
    [
      "A fusion run chose weighted's weights and learned's numbers",
      "fuse by one of them",
    ],
    ["chose for another prompt style", "another prompt style"],
    [
      "holds no choice of this threshold, band, costs and score kind",
      "fill again from one of its choices, or edit a number",
    ],
    ["something new", "(something new)"],
  ])("explains %s", (message, explained) => {
    expect(sourceMismatchText(message)).toContain(explained);
  });
});

describe("loss figures", () => {
  it("print at the recorded four places, up to six, bounds in brackets", () => {
    expect(formatLoss(0.0125)).toBe("0.0125");
    expect(formatLoss(0.5)).toBe("0.5000");
    expect(formatLoss(0.123456)).toBe("0.123456");
    expect(formatBounds({ low: -0.0042, high: -0.0004 }, formatLoss)).toBe(
      "[-0.0042, -0.0004]",
    );
  });

  it("say a run with no review cost chose no band", () => {
    expect(reviewCostsText([])).toBe("no three-way band");
    expect(reviewCostsText([0.1, 0.2])).toBe("a review costs 0.1 and 0.2");
  });

  it("name a tie in the choice the picker offers", () => {
    expect(choiceOptionLabel(thresholdChoice({ tied: 3 }))).toBe(
      "1 : 1 · Two-way · Expected loss · threshold 0.4245 · tied with 2 more",
    );
  });
});

import { describe, expect, it } from "vitest";
import { builtin, calibration, calibrationMetrics } from "@/test/models";
import {
  calibrationParamsText,
  type DecisionInputRead,
  edgeDigits,
  labelsText,
  ownCalibration,
  ownStyle,
  readCalibrated,
  reliabilityRows,
  reviewReasons,
  reviewReasonText,
  scoreReadText,
  styleClause,
  targetsText,
} from "./calibration";

describe("ownCalibration", () => {
  it("is the calibration for the style the model scores with when none is named", () => {
    const zeroshot = builtin({
      default_prompt_style: "direct",
      calibrations: [
        calibration({ id: "c-literal", prompt_style: "literal" }),
        calibration({ id: "c-direct", prompt_style: "direct" }),
      ],
    });
    expect(ownStyle(zeroshot)).toBe("direct");
    expect(ownCalibration(zeroshot)?.id).toBe("c-direct");
    expect(
      ownCalibration(
        builtin({
          default_prompt_style: "direct",
          calibrations: [calibration({ prompt_style: "literal" })],
        }),
      ),
    ).toBeUndefined();
  });

  it("is the one without a style for a model that takes none", () => {
    expect(ownCalibration(builtin({ calibrations: [calibration()] }))?.id).toBe(
      "cal1",
    );
    expect(styleClause("")).toBe("");
    expect(styleClause("role")).toBe(" for the role prompt style");
  });
});

describe("reliabilityRows", () => {
  it("puts each bin's before and after side by side", () => {
    const rows = reliabilityRows(calibrationMetrics().reliability);
    expect(rows).toHaveLength(10);
    expect(rows[1]).toMatchObject({
      low: 0.1,
      high: 0.2,
      before: { count: 4, observed: 0 },
      after: { count: 0 },
    });
  });

  it("reads a bin missing from one table as empty there", () => {
    const rows = reliabilityRows({
      bins: 2,
      before: [{ low: 0, high: 0.5, count: 1, predicted: 0.2, observed: 0 }],
      after: [],
    });
    expect(rows).toEqual([
      {
        low: 0,
        high: 0.5,
        before: { low: 0, high: 0.5, count: 1, predicted: 0.2, observed: 0 },
        after: null,
      },
    ]);
  });
});

describe("calibrationParamsText", () => {
  it("says what an isotonic or a Platt calibration applies", () => {
    expect(
      calibrationParamsText("isotonic", { x: [0.05, 0.4, 0.9], y: [] }),
    ).toBe("3 knots over raw scores 0.05 to 0.9");
    expect(calibrationParamsText("platt", { a: 4.2, b: -2.1 })).toBe(
      "1 / (1 + exp(−(4.2 × score − 2.1)))",
    );
    expect(calibrationParamsText("platt", {})).toBe("no coefficients recorded");
  });
});

describe("a decision's scores", () => {
  const read = (fields: Partial<DecisionInputRead>): DecisionInputRead => ({
    score_used: 0.62,
    score_kind: "raw",
    review_reason: "",
    ...fields,
  });

  it("says the score each input read, with its kind", () => {
    expect(
      scoreReadText(read({ score_kind: "calibrated", score_used: 0.81 })),
    ).toBe("0.81 calibrated");
    expect(readCalibrated([read({}), read({ score_kind: "calibrated" })])).toBe(
      true,
    );
    expect(readCalibrated([read({})])).toBe(false);
  });

  it("says each review reason once, in words", () => {
    expect(
      reviewReasons([
        read({ review_reason: "calibration_missing" }),
        read({ review_reason: "calibration_missing" }),
        read({}),
      ]),
    ).toEqual([expect.stringMatching(/^The policy reads calibrated scores/)]);
    expect(reviewReasons([read({ review_reason: "new_reason" })])).toEqual([
      "Sent to review: new reason.",
    ]);
    expect(reviewReasonText("calibration_missing_for_style")).toMatch(
      /a prompt style the request named/,
    );
    expect(reviewReasonText("")).toBeNull();
  });

  it("says a contested verdict's review code in words, without the calibration note", () => {
    const words = reviewReasonText("verdict_contested");
    expect(words).toMatch(
      /^New evidence disagrees with the reviewer's verdict for this window/,
    );
    expect(words).not.toMatch(/model's own label/);
  });
});

describe("edgeDigits", () => {
  it("prints every bin edge exactly, by the bins' width", () => {
    const bins = (n: number) =>
      Array.from({ length: n }, (_, i) => ({ low: i / n, high: (i + 1) / n }));
    expect(edgeDigits(bins(10))).toBe(1);
    expect(edgeDigits(bins(20))).toBe(2);
    expect(edgeDigits(bins(4))).toBe(2);
    expect(edgeDigits(bins(8))).toBe(3);
    expect(edgeDigits(bins(3))).toBe(4);
  });
});

describe("targetsText and labelsText", () => {
  const name = (label: string) => label.toLowerCase();

  it("lists the targets in label order", () => {
    expect(targetsText({ DISENGAGED: 0, INTERESTED: 1 }, name)).toBe(
      "interested 1, disengaged 0",
    );
    expect(labelsText(["DISENGAGED", "INTERESTED"], name)).toBe(
      "interested and disengaged",
    );
    expect(labelsText(["INTERESTED"], name)).toBe("interested");
  });
});

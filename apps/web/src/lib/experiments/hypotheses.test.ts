import { describe, expect, it } from "vitest";
import {
  hypothesis,
  hypothesisAnalysis,
  hypothesisResult,
} from "@/test/experiments";
import {
  analysisName,
  formatEstimate,
  resultFigure,
  runLinkLabel,
  tallyText,
  totalsText,
  verdictLabel,
  verdictTotals,
} from "./hypotheses";

describe("verdictLabel", () => {
  it("names the protocol's three verdicts and a mixed analysis", () => {
    expect(
      ["supported", "not supported", "inconclusive", "mixed"].map(verdictLabel),
    ).toEqual(["Supported", "Not supported", "Inconclusive", "Mixed"]);
  });

  it("reads a verdict the API adds first in words", () => {
    expect(verdictLabel("not run")).toBe("Not run");
  });
});

describe("analysisName and tallyText", () => {
  it("names the dataset version and counts each verdict, the empty ones too", () => {
    const analysis = hypothesisAnalysis({
      dataset: "wts-calls",
      dataset_version: "0",
      supported: 3,
      inconclusive: 9,
      not_supported: 0,
    });

    expect(analysisName(analysis)).toBe("wts-calls v0");
    expect(tallyText(analysis)).toBe(
      "3 supported, 9 inconclusive, 0 not supported",
    );
  });
});

describe("formatEstimate and resultFigure", () => {
  it("shows three places at least and the four a loss is stored at", () => {
    expect(formatEstimate(0.1)).toBe("0.100");
    expect(formatEstimate(0.363)).toBe("0.363");
    expect(formatEstimate(-0.0125)).toBe("-0.0125");
    expect(formatEstimate(-0.667)).toBe("-0.667");
  });

  it("puts the interval beside the estimate, as the report prints it", () => {
    expect(resultFigure(hypothesisResult())).toBe("0.363 [0.260, 0.475]");
    expect(
      resultFigure(
        hypothesisResult({ estimate: -0.0125, low: -0.0393, high: 0.0107 }),
      ),
    ).toBe("-0.0125 [-0.0393, 0.0107]");
  });
});

describe("runLinkLabel", () => {
  it("names a run by its purpose and its model", () => {
    expect(
      runLinkLabel({
        id: "r1",
        purpose: "reproduction",
        model: "baseline",
        commit: "c",
      }),
    ).toBe("Reproduction, baseline");
  });
});

describe("verdictTotals and totalsText", () => {
  it("counts every analysis' verdicts from the data, whatever they are", () => {
    const totals = verdictTotals([
      hypothesis(),
      hypothesis({
        id: "H2",
        analyses: [
          hypothesisAnalysis({
            supported: 3,
            inconclusive: 9,
            not_supported: 1,
          }),
        ],
      }),
    ]);

    // H1's two analyses hold 0 + 1 supported and 1 + 0 inconclusive.
    expect(totals).toEqual({
      total: 15,
      supported: 4,
      inconclusive: 10,
      notSupported: 1,
    });
    expect(totalsText(totals)).toBe(
      "Of 15 verdicts, 4 supported, 10 inconclusive and 1 not supported.",
    );
  });

  it("claims nothing about the mix when it is not inconclusive", () => {
    const only = verdictTotals([
      hypothesis({
        analyses: [
          hypothesisAnalysis({
            supported: 2,
            inconclusive: 0,
            not_supported: 0,
          }),
        ],
      }),
    ]);

    expect(totalsText(only)).toBe(
      "Of 2 verdicts, 2 supported, 0 inconclusive and 0 not supported.",
    );
  });
});

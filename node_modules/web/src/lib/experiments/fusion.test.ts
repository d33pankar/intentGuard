import { describe, expect, it } from "vitest";
import {
  fusionFigures,
  fusionFiguresOf,
  learnedBlock,
  runFusion,
} from "@/test/experiments";
import {
  ALL_PATTERNS,
  figuresFor,
  fitRowsOf,
  fusionFills,
  fusionMethodLabel,
  isFitted,
  learnedChoiceText,
  methodsDecided,
  PATTERNS,
  patternLabel,
  readLearned,
  splitCases,
  tablePatterns,
  weightsText,
} from "./fusion";
import { intervalMethodLabel } from "./metrics";

describe("patterns", () => {
  it("name each of the seven in words, every pattern apart", () => {
    expect(PATTERNS.map(patternLabel)).toEqual([
      "Call",
      "Email",
      "Feedback form",
      "Call and email",
      "Call and feedback form",
      "Email and feedback form",
      "All three",
    ]);
    expect(patternLabel(ALL_PATTERNS)).toBe("Every pattern");
  });

  it("put the block's patterns in its order, each once, and every pattern last", () => {
    expect(tablePatterns(runFusion())).toEqual([...PATTERNS, "all"]);
    const reordered = runFusion();
    expect(
      tablePatterns({
        settings: {
          ...reordered.settings,
          patterns: ["email", "call", "email", "all"],
        },
      }),
    ).toEqual(["email", "call", "all"]);
    expect(
      tablePatterns({ settings: { ...reordered.settings, patterns: [] } }),
    ).toEqual([...PATTERNS, "all"]);
  });
});

describe("methods and figures", () => {
  it("names the three methods, and one the API adds in words", () => {
    expect(["average", "weighted", "learned"].map(fusionMethodLabel)).toEqual([
      "Average",
      "Weighted",
      "Learned",
    ]);
    expect(fusionMethodLabel("stacked_vote")).toBe("Stacked Vote");
  });

  it("finds a method's figures by pattern, and none for a method not run", () => {
    const figures = fusionFiguresOf(["average", "weighted"]);
    expect(figuresFor(figures, "weighted", "call+form")?.pattern).toBe(
      "call+form",
    );
    expect(figuresFor(figures, "learned", "call")).toBeNull();
    expect(methodsDecided({ figures })).toEqual(["average", "weighted"]);
    expect(
      methodsDecided({
        figures: [
          fusionFigures({ method: "later" }),
          fusionFigures({ method: "learned" }),
          fusionFigures({ method: "average" }),
        ],
      }),
    ).toEqual(["average", "learned", "later"]);
  });
});

describe("choices", () => {
  it("says the weights in the channels' order", () => {
    expect(weightsText({ form: 1, call: 2, email: 0.5 })).toBe(
      "call 2, email 0.5, form 1",
    );
    expect(weightsText({ chat: 1, call: 0 })).toBe("call 0, chat 1");
  });

  it("says what learned chose, or why it was not run", () => {
    const { learned } = runFusion().choices;
    expect(isFitted(learned)).toBe(true);
    expect(learnedChoiceText(learned)).toBe("fitted at C = 1 on 30 train rows");
    const notRun = {
      status: "not_run",
      reason: "train holds no DISENGAGED case",
      fit_rows: { INTERESTED: 9 },
      candidates: [],
    };
    expect(isFitted(notRun)).toBe(false);
    expect(learnedChoiceText(notRun)).toBe(
      "not run: train holds no DISENGAGED case",
    );
  });

  it("offers weighted always, and learned only when it was fitted", () => {
    expect(fusionFills(runFusion()).map((f) => f.kind)).toEqual([
      "weighted",
      "learned",
    ]);
    expect(fusionFills(runFusion())[0].label).toBe(
      "Weighted: call 2, email 0.5, form 1",
    );
    const notRun = runFusion();
    const unfitted = {
      choices: {
        ...notRun.choices,
        learned: {
          status: "not_run",
          reason: "x",
          fit_rows: {},
          candidates: [],
        },
      },
    };
    expect(fusionFills(unfitted).map((f) => f.kind)).toEqual(["weighted"]);
  });
});

describe("learned's fit rows and the every-pattern interval", () => {
  it("reads learned's fit rows by label, and counts them in its choice", () => {
    expect(fitRowsOf(runFusion().choices.learned)).toEqual([
      ["DISENGAGED", 18],
      ["INTERESTED", 12],
    ]);
    expect(
      learnedChoiceText({
        status: "fitted",
        C: 0.1,
        reason: "",
        fit_rows: { INTERESTED: 1 },
      }),
    ).toBe("fitted at C = 0.1 on 1 train row");
  });

  it("names a case bootstrap, the every-pattern row's interval", () => {
    const [all, call] = fusionFiguresOf(["average"]);
    expect([all.interval, call.interval]).toEqual(["case_bootstrap", "wilson"]);
    expect(intervalMethodLabel("case_bootstrap")).toBe("case bootstrap");
  });
});

describe("readLearned", () => {
  it("reads a stored block, its fitting run included", () => {
    expect(readLearned(learnedBlock())).toEqual({
      schema: 1,
      channels: ["call", "email", "form"],
      intercept: -1.25,
      score: { call: 2.5, email: 1.75, form: 0.5 },
      presence: { call: 0.1, email: -0.2, form: 0.05 },
      fittedBy: "r-fusion-0001",
    });
  });

  it("reads anything of another shape as nothing", () => {
    expect(readLearned(null)).toBeNull();
    expect(readLearned([])).toBeNull();
    expect(readLearned({ ...learnedBlock(), intercept: "1" })).toBeNull();
    expect(
      readLearned({ ...learnedBlock(), score: { call: Number.NaN } }),
    ).toBeNull();
    expect(readLearned({ ...learnedBlock(), channels: [1] })).toBeNull();
    // `schema_version` is the API's name for it in `PolicyOut.learned`, not the block's.
    const { schema: _, ...unnamed } = learnedBlock();
    expect(readLearned({ ...unnamed, schema_version: 1 })).toBeNull();
  });
});

describe("splitCases", () => {
  it("reads each split's cases, texts and labels, train, val, test first", () => {
    expect(
      splitCases({
        test: { cases: 2, texts: 6, case_label: { INTERESTED: 2 } },
        train: { cases: 1, texts: 3 },
        broken: "nope",
      }),
    ).toEqual([
      { split: "train", cases: 1, texts: 3, labels: [] },
      { split: "test", cases: 2, texts: 6, labels: [["INTERESTED", 2]] },
    ]);
  });
});

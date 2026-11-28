import { describe, expect, it } from "vitest";
import {
  comparisonHref,
  decisionName,
  defaultPeriod,
  expectedShadows,
  formatPValue,
  formatRate,
  isCostlyChange,
  labelName,
  modelTab,
  promptStyleText,
  rateCount,
  rateInterval,
  searchParam,
  shadowableModels,
  shadowEmptyText,
  shadowRefusal,
  shadowRuleSchema,
} from "./shadow";

function refusal(code: string) {
  return {
    success: false,
    error: { code, title: code, detail: `${code} detail` },
  };
}

describe("shadowableModels", () => {
  it("keeps candidates and active models, candidates first, never a disabled one", () => {
    const models = [
      { name: "zeroshot", version: "1.0", status: "active" },
      { name: "old", version: "v0", status: "disabled" },
      { name: "demo-tfidf", version: "b", status: "candidate" },
      { name: "baseline", version: "1.0", status: "active" },
      { name: "demo-tfidf", version: "a", status: "candidate" },
    ];
    expect(
      shadowableModels(models).map((m) => `${m.name} ${m.version}`),
    ).toEqual(["demo-tfidf a", "demo-tfidf b", "baseline 1.0", "zeroshot 1.0"]);
    // The input is left as it was.
    expect(models[0].name).toBe("zeroshot");
  });
});

describe("expectedShadows", () => {
  const rule = (id: string, style: string, fields = {}) => ({
    enabled: true,
    model_status: "candidate",
    model_version: { id, name: id, version: "1", kind: "linear" },
    prompt_style: style,
    created_at: "2026-11-22T09:00:00Z",
    ...fields,
  });
  const call = {
    scoredAt: "2026-11-22T10:00:00Z",
    decidedBy: { modelId: "m1", promptStyle: "" },
  };

  it("counts the model and style pairs that can write a row for the call", () => {
    expect(expectedShadows([], call)).toBe(0);
    expect(
      expectedShadows(
        [
          rule("m9", ""),
          rule("m3", "role"),
          rule("m3", "direct"),
          rule("m3", "role"),
          // Stopped, or its model disabled: it writes no row.
          rule("m7", "", { enabled: false }),
          rule("m5", "", { model_status: "disabled" }),
          // Started after the call was scored: it never shadows it.
          rule("m6", "", { created_at: "2026-11-22T10:00:01Z" }),
          // The version and style that decided the call.
          rule("m1", ""),
        ],
        call,
      ),
    ).toBe(3);
  });

  it("keeps the deciding model in another style, and every rule before the call is scored or decided", () => {
    expect(expectedShadows([rule("m1", "role")], call)).toBe(1);
    expect(
      expectedShadows(
        [
          rule("m1", ""),
          rule("m6", "", { created_at: "2026-11-23T00:00:00Z" }),
        ],
        { scoredAt: null, decidedBy: null },
      ),
    ).toBe(2);
  });
});

describe("shadowEmptyText", () => {
  it("says whether the campaign shadows any model, how many rules may score the call, and why none has", () => {
    expect(
      shadowEmptyText({ enabledRules: 0, expected: 0, following: true }),
    ).toBe(
      "No shadow model has scored this call: the campaign shadows no model.",
    );
    expect(
      shadowEmptyText({ enabledRules: 2, expected: 0, following: true }),
    ).toMatch(
      /started after it was scored, or shadow the model that decided it/,
    );
    expect(
      shadowEmptyText({ enabledRules: 2, expected: 2, following: true }),
    ).toBe(
      "2 shadow rules of this campaign may score this call; their rows come after the decision.",
    );
    expect(
      shadowEmptyText({ enabledRules: 1, expected: 1, following: false }),
    ).toBe(
      "No row yet from the campaign's 1 shadow rule: this call was sampled out, or is not yet scored.",
    );
  });
});

describe("shadowRuleSchema", () => {
  it("needs a model and a whole sample of 1 to 100 percent", () => {
    expect(
      shadowRuleSchema.safeParse({ model_version_id: "", sample_percent: 50 })
        .success,
    ).toBe(false);
    for (const sample of [0, 101, 2.5]) {
      expect(
        shadowRuleSchema.safeParse({
          model_version_id: "m9",
          sample_percent: sample,
        }).success,
      ).toBe(false);
    }
    expect(
      shadowRuleSchema.parse({ model_version_id: "m9", sample_percent: "40" }),
    ).toEqual({ model_version_id: "m9", prompt_style: "", sample_percent: 40 });
  });
});

describe("shadowRefusal", () => {
  it("explains each 409 with what to do next, and anything else in the API's words", () => {
    expect(shadowRefusal(refusal("shadow_limit"))).toMatch(
      /already shadows 3 models, the most it may: stop one of them first/,
    );
    expect(shadowRefusal(refusal("shadow_rule_exists"))).toMatch(
      /already shadows the campaign in that prompt style/,
    );
    // An LLM scorer whose host lost its owner's consent (ADR-0036).
    expect(shadowRefusal(refusal("consent_missing"))).toMatch(
      /no owner has consented to: an owner grants consent in Settings, LLM providers/,
    );
    expect(shadowRefusal(refusal("rate_limited"))).toBe("rate_limited detail");
  });
});

describe("the model page's links", () => {
  it("reads the tab a link asks for, else the overview", () => {
    expect(modelTab("comparison")).toBe("comparison");
    expect(modelTab(["comparison", "overview"])).toBe("comparison");
    expect(modelTab("runs")).toBe("overview");
    expect(modelTab(undefined)).toBe("overview");
  });

  it("reads a search parameter's first value, trimmed", () => {
    expect(searchParam(" c1 ")).toBe("c1");
    expect(searchParam(["a", "b"])).toBe("a");
    expect(searchParam(undefined)).toBe("");
  });

  it("links the comparison on a campaign, naming a style only when there is one", () => {
    expect(comparisonHref("m9", { campaignId: "c1" })).toBe(
      "/models/m9?tab=comparison&campaign=c1",
    );
    expect(comparisonHref("m3", { campaignId: "c1", style: "role" })).toBe(
      "/models/m3?tab=comparison&campaign=c1&style=role",
    );
  });
});

describe("the comparison's words and figures", () => {
  it("names labels, decisions and an empty prompt style", () => {
    expect(labelName("DISENGAGED")).toBe("Disengaged");
    expect(labelName("NEW_LABEL")).toBe("NEW_LABEL");
    expect(decisionName("continue")).toBe("Continue");
    expect(decisionName("stop")).toBe("Stop");
    expect(decisionName("review")).toBe("Review");
    expect(promptStyleText("")).toBe("—");
    expect(promptStyleText("role")).toBe("role");
  });

  it("calls continue to stop, and only it, the costly change", () => {
    expect(isCostlyChange({ before: "continue", after: "stop" })).toBe(true);
    expect(isCostlyChange({ before: "stop", after: "continue" })).toBe(false);
    expect(isCostlyChange({ before: "continue", after: "review" })).toBe(false);
  });

  it("reads a rate with its count and interval, and one over no items as not defined", () => {
    const rate = { count: 3, n: 4, estimate: 0.75, low: 0.301, high: 0.954 };
    expect(formatRate(rate)).toBe("75%");
    expect(rateCount(rate)).toBe("3 of 4");
    expect(rateInterval(rate)).toBe("95% CI 30.1% – 95.4%");
    const none = { count: 0, n: 0, estimate: null, low: null, high: null };
    expect(formatRate(none)).toBe("not defined");
    expect(rateInterval(none)).toBe("");
  });

  it("prints a p-value to three places, and a tiny one as under 0.001", () => {
    expect(formatPValue(1)).toBe("1.000");
    expect(formatPValue(0.0312)).toBe("0.031");
    expect(formatPValue(0.0004)).toBe("< 0.001");
  });

  it("opens on the last 30 UTC days, today included", () => {
    expect(defaultPeriod(Date.parse("2026-11-22T23:30:00Z"))).toEqual({
      from: "2026-10-24",
      to: "2026-11-22",
    });
  });
});

import type { CampaignOut, ModelVersionOut } from "@intentguard/api-client";
import { describe, expect, it } from "vitest";
import {
  activeModels,
  activeSibling,
  campaignList,
  campaignModelText,
  defaultModel,
  familyLabel,
  formatBytes,
  listSeparator,
  modelHref,
  modelOptionLabel,
  modelRefusal,
  modelStatusLabel,
  promotionActionLabel,
  reasonSchema,
  runLabel,
} from "./models";

function model(fields: Partial<ModelVersionOut>): ModelVersionOut {
  return {
    id: "m1",
    name: "baseline",
    label: "Baseline (TF-IDF)",
    kind: "baseline",
    version: "1.0",
    description: "",
    status: "active",
    is_default: true,
    prompt_styles: [],
    default_prompt_style: "",
    created_at: "2026-10-30T10:00:00Z",
    family: "baseline",
    owned: false,
    artifact_sha256: "",
    calibrated: false,
    ...fields,
  };
}

function campaign(fields: Partial<CampaignOut>): CampaignOut {
  return {
    id: "c1",
    product_id: "p1",
    product_name: "Gold Card",
    name: "Default",
    status: "active",
    window_policy: "per_communication",
    is_default: true,
    created_at: "2026-10-30T10:00:00Z",
    model_version: null,
    ...fields,
  };
}

function refused(code: string) {
  return { success: false, error: { code, title: "Refused", detail: "API" } };
}

describe("the registry's vocabulary", () => {
  it("names statuses, families and promotion actions, and words an unknown one", () => {
    expect(modelStatusLabel("candidate")).toBe("Candidate");
    expect(modelStatusLabel("retired")).toBe("Retired");
    expect(familyLabel("tfidf")).toBe("TF-IDF");
    expect(familyLabel("onnx_classifier")).toBe("ONNX classifier");
    expect(familyLabel("toString")).toBe("ToString");
    expect(promotionActionLabel("demote")).toBe("Demoted");
  });

  it("links a version's page", () => {
    expect(modelHref("m 1")).toBe("/models/m%201");
  });

  it("offers a version by its label, name and version", () => {
    expect(modelOptionLabel(model({}))).toBe(
      "Baseline (TF-IDF) (baseline 1.0)",
    );
    expect(
      modelOptionLabel(model({ label: "", name: "acme", version: "v2" })),
    ).toBe("acme (acme v2)");
  });
});

describe("activeModels and defaultModel", () => {
  const models = [
    model({ id: "m2", is_default: false, status: "candidate" }),
    model({}),
    model({ id: "m3", is_default: false, status: "disabled" }),
  ];

  it("keeps the active versions only: a candidate never decides", () => {
    expect(activeModels(models).map((m) => m.id)).toEqual(["m1"]);
  });

  it("finds the active default", () => {
    expect(defaultModel(models)?.id).toBe("m1");
    expect(defaultModel([model({ status: "disabled" })])).toBeUndefined();
  });
});

describe("reasonSchema", () => {
  it.each([
    ["", false],
    ["too short", false],
    ["  ten chars  ", false],
    ["ten chars!", true],
    ["x".repeat(500), true],
    ["x".repeat(501), false],
  ])("judges %j: %s", (reason, valid) => {
    expect(reasonSchema.safeParse(reason).success).toBe(valid);
  });

  it("says the bounds", () => {
    expect(reasonSchema.safeParse("short").error?.issues[0].message).toBe(
      "A reason is at least 10 characters",
    );
  });
});

describe("runLabel", () => {
  it("labels a run with its split, size and headline figures", () => {
    expect(
      runLabel({
        name: "demo-candidate",
        split: "val",
        n: 17,
        accuracy: 0.4118,
        macro_f1: 0.333,
        created_at: "2026-11-21T20:28:01Z",
      }),
    ).toBe("demo-candidate · val · n=17 · accuracy 0.412 · macro F1 0.333");
    expect(
      runLabel({
        name: "r",
        split: "test",
        n: null,
        accuracy: null,
        macro_f1: null,
        created_at: "2026-11-21T20:28:01Z",
      }),
    ).toBe("r · test");
  });
});

describe("campaignModelText", () => {
  it("names the model the campaign's current policy names", () => {
    expect(
      campaignModelText(
        campaign({
          model_version: {
            id: "m9",
            name: "acme-tfidf",
            version: "v2",
            kind: "linear",
          },
        }),
        [model({})],
      ),
    ).toBe("Gold Card · Default scores with acme-tfidf v2.");
  });

  it("names the default model when the policy names none", () => {
    expect(campaignModelText(campaign({}), [model({})])).toBe(
      "Gold Card · Default scores with the default model, Baseline (TF-IDF) (baseline 1.0).",
    );
    expect(campaignModelText(campaign({}), [])).toBe(
      "Gold Card · Default scores with the default model.",
    );
  });
});

describe("modelRefusal", () => {
  const gold = campaign({});
  const platinum = campaign({ id: "c2", product_name: "Platinum Card" });
  const spring = campaign({ id: "c3", name: "Spring" });

  it.each([
    ["model_not_candidate", /not one any more/],
    ["model_not_evaluated", /needs a measurement/],
    ["model_name_active", /Demote that version first/],
    ["artifact_mismatch", /no longer matches this version's checksum/],
    ["model_not_active", /not active any more/],
    ["not_found", /a built-in model is never promoted or demoted/],
  ])("explains %s", (code, explained) => {
    expect(modelRefusal(refused(code))).toMatch(explained);
  });

  it("names the campaigns that still use the model", () => {
    expect(modelRefusal(refused("model_in_use"), { inUse: [gold] })).toBe(
      "Gold Card · Default still scores with this model. Give that campaign a new policy version with another model, then demote it.",
    );
    expect(
      modelRefusal(refused("model_in_use"), {
        inUse: [gold, platinum, spring],
      }),
    ).toMatch(
      /^Gold Card · Default, Platinum Card · Default and Gold Card · Spring still score with this model\. Give each of them/,
    );
    expect(modelRefusal(refused("model_in_use"))).toMatch(
      /A campaign's current policy version still names this model/,
    );
  });

  it("names the version of the same name that is active", () => {
    expect(
      modelRefusal(refused("model_name_active"), {
        activeVersion: { name: "demo-tfidf", version: "v2" },
      }),
    ).toBe(
      "Another version of this model, demo-tfidf v2, is active. Demote that version first: an organization has one active version of a name.",
    );
  });

  it("says to register the bundle under a new version: a name and version are taken once", () => {
    expect(modelRefusal(refused("artifact_mismatch"))).toBe(
      "The stored bundle is missing or no longer matches this version's checksum, so it cannot be promoted. Register the bundle again under a new version, or ask an operator to restore the stored one.",
    );
  });

  it("says the API's own message for anything else", () => {
    expect(modelRefusal(refused("rate_limited"))).toBe("API");
  });

  it("lists campaigns as a sentence does", () => {
    expect(campaignList([])).toBe("");
    expect(campaignList([gold, platinum])).toBe(
      "Gold Card · Default and Platinum Card · Default",
    );
  });
});

describe("activeSibling", () => {
  it("finds the organization's other active version of the name", () => {
    const own = { owned: true, name: "demo-tfidf" };
    const models = [
      { ...own, id: "m9", status: "candidate" },
      { ...own, id: "m8", status: "disabled" },
      { ...own, id: "m7", status: "active" },
      { id: "m1", owned: false, name: "baseline", status: "active" },
    ];
    expect(activeSibling(models, { id: "m9", name: "demo-tfidf" })?.id).toBe(
      "m7",
    );
    expect(activeSibling(models, { id: "m7", name: "demo-tfidf" })).toBe(
      undefined,
    );
  });
});

describe("listSeparator", () => {
  it("joins a sentence's list with commas and a final and", () => {
    expect([0, 1, 2].map((i) => listSeparator(i, 3))).toEqual([
      "",
      ", ",
      " and ",
    ]);
  });
});

describe("formatBytes", () => {
  it.each([
    [null, "—"],
    [512, "512 bytes"],
    [4096, "4.0 KiB"],
    [5 * 1024 * 1024, "5.0 MiB"],
  ])("formats %s as %s", (size, text) => {
    expect(formatBytes(size)).toBe(text);
  });
});

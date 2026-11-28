import {
  auditEventsListQueryKey,
  modelsGetQueryKey,
  type ShadowRuleOut,
  shadowRulesListQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { modelVersion } from "@/test/models";

const mocks = vi.hoisted(() => ({
  rules: vi.fn(),
  models: vi.fn(),
  create: vi.fn(),
  stop: vi.fn(),
}));

// Real query keys, answers from the mocks.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    shadowRulesListOptions: (
      o: Parameters<typeof actual.shadowRulesListOptions>[0],
    ) => ({
      ...actual.shadowRulesListOptions(o),
      queryFn: () => mocks.rules(o),
    }),
    modelsListOptions: (
      o?: Parameters<typeof actual.modelsListOptions>[0],
    ) => ({
      ...actual.modelsListOptions(o),
      queryFn: () => mocks.models(o),
    }),
    shadowRulesCreateMutation: () => ({
      mutationFn: (o: unknown) => mocks.create(o),
    }),
    shadowRulesStopMutation: () => ({
      mutationFn: (o: unknown) => mocks.stop(o),
    }),
  };
});

import { ShadowModelsCard } from "./shadow-models-card";

const BASELINE = modelVersion();
const CANDIDATE = modelVersion({
  id: "m9",
  name: "demo-tfidf",
  version: "wts-train-1",
  kind: "linear",
  label: "Demo TF-IDF",
  status: "candidate",
  is_default: false,
  family: "tfidf",
  owned: true,
});
const ZEROSHOT = modelVersion({
  id: "m3",
  name: "zeroshot",
  version: "1.0",
  kind: "nli",
  label: "Zero-shot NLI",
  status: "active",
  is_default: false,
  family: "zeroshot",
  prompt_styles: ["direct", "literal", "role"],
  default_prompt_style: "literal",
});
const DISABLED = modelVersion({
  id: "m4",
  name: "old-tfidf",
  version: "v0",
  label: "Old TF-IDF",
  status: "disabled",
  is_default: false,
  owned: true,
});

function rule(fields: Partial<ShadowRuleOut> = {}): ShadowRuleOut {
  return {
    id: "s1",
    campaign_id: "c1",
    model_version: {
      id: "m9",
      name: "demo-tfidf",
      version: "wts-train-1",
      kind: "linear",
    },
    model_status: "candidate",
    prompt_style: "",
    sample_percent: 100,
    enabled: true,
    created_by: {
      id: "u1",
      email: "owner@lab.test",
      display_name: "",
      is_staff: false,
    },
    created_at: "2026-11-22T10:00:00Z",
    stopped_at: null,
    ...fields,
  };
}

const RULES = shadowRulesListQueryKey({ path: { campaign_id: "c1" } });
const MODEL = modelsGetQueryKey({ path: { model_id: "m9" } });
const TRAIL = auditEventsListQueryKey({ query: { subject_type: "campaign" } });

function refusal(
  code: string,
  fields: { field: string; message: string }[] = [],
) {
  return { success: false, error: { code, title: code, fields } };
}

function renderCard() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  // What other screens cached: the model's page and the audit trail.
  client.setQueryData(MODEL, { data: null });
  client.setQueryData(TRAIL, { data: null });
  render(
    <QueryClientProvider client={client}>
      <ShadowModelsCard campaignId="c1" />
    </QueryClientProvider>,
  );
  return client;
}

async function chooseModel(name: RegExp) {
  const select = await screen.findByLabelText("Model to shadow");
  const option = within(select)
    .getAllByRole("option")
    .find((o) => name.test(o.textContent ?? ""));
  expect(option, `an option matching ${name}`).toBeDefined();
  await userEvent.selectOptions(select, option as HTMLOptionElement);
}

describe("ShadowModelsCard", () => {
  beforeEach(() => {
    for (const mock of Object.values(mocks)) {
      mock.mockReset();
    }
    mocks.rules.mockResolvedValue({ success: true, data: [] });
    mocks.models.mockResolvedValue({
      success: true,
      data: [BASELINE, CANDIDATE, ZEROSHOT, DISABLED],
    });
  });

  it("says no model shadows the campaign yet, and asks for its rules", async () => {
    renderCard();

    expect(await screen.findByTestId("shadow-rules-empty")).toHaveTextContent(
      "No model shadows this campaign.",
    );
    expect(mocks.rules).toHaveBeenCalledWith(
      expect.objectContaining({ path: { campaign_id: "c1" } }),
    );
  });

  it("lists each rule's model, style, sample, start and stop, with a link to its comparison", async () => {
    mocks.rules.mockResolvedValue({
      success: true,
      data: [
        rule({
          id: "s2",
          model_version: {
            id: "m3",
            name: "zeroshot",
            version: "1.0",
            kind: "nli",
          },
          model_status: "active",
          prompt_style: "role",
          sample_percent: 25,
        }),
        rule({ enabled: false, stopped_at: "2026-11-22T11:00:00Z" }),
      ],
    });
    renderCard();

    const rows = await screen.findAllByTestId("shadow-rule-row");
    expect(rows).toHaveLength(2);
    const [enabled, stopped] = rows;
    expect(enabled).toHaveTextContent("zeroshot 1.0");
    expect(enabled).toHaveTextContent("role");
    expect(enabled).toHaveTextContent("25%");
    expect(enabled).toHaveTextContent("owner@lab.test");
    expect(
      within(enabled).getByTestId("shadow-rule-stopped"),
    ).toHaveTextContent("Shadowing");
    expect(
      within(enabled).getByRole("link", {
        name: "Comparison for zeroshot 1.0, role style",
      }),
    ).toHaveAttribute(
      "href",
      "/models/m3?tab=comparison&campaign=c1&style=role",
    );
    expect(
      within(enabled).getByRole("button", {
        name: "Stop zeroshot 1.0, role style",
      }),
    ).toBeInTheDocument();

    // A stopped rule is kept, with when it stopped, and offers no stop.
    expect(stopped).toHaveAttribute("data-state", "stopped");
    expect(
      within(stopped).getByTestId("shadow-rule-stopped"),
    ).not.toHaveTextContent("Shadowing");
    expect(within(stopped).queryByRole("button", { name: /^Stop/ })).toBeNull();
    expect(
      within(stopped).getByRole("link", {
        name: "Comparison for demo-tfidf wts-train-1",
      }),
    ).toHaveAttribute("href", "/models/m9?tab=comparison&campaign=c1");
  });

  it("says a rule whose model an operator disabled scores nothing", async () => {
    mocks.rules.mockResolvedValue({
      success: true,
      data: [rule({ model_status: "disabled" })],
    });
    renderCard();

    expect(await screen.findByTestId("shadow-rule-row")).toHaveTextContent(
      "Disabled by an operator: it scores nothing until enabled.",
    );
  });

  it("offers candidates and active models, candidates first, never a disabled one", async () => {
    renderCard();

    const select = await screen.findByLabelText("Model to shadow");
    const options = within(select)
      .getAllByRole("option")
      .map((o) => o.textContent);
    expect(options).toEqual([
      "Choose a model",
      "Demo TF-IDF (demo-tfidf wts-train-1) · Candidate",
      "Baseline (TF-IDF) (baseline 1.0) · Active",
      "Zero-shot NLI (zeroshot 1.0) · Active",
    ]);
  });

  it("offers a prompt style only for a model that has styles, starting at its default", async () => {
    renderCard();

    await chooseModel(/demo-tfidf/);
    expect(screen.queryByLabelText("Prompt style")).toBeNull();

    await chooseModel(/zeroshot/);
    const style = screen.getByLabelText("Prompt style");
    expect(style).toHaveValue("literal");
    expect(
      within(style)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["direct", "literal (its default)", "role"]);
  });

  it("asks for a model before it sends anything", async () => {
    renderCard();

    await userEvent.click(
      await screen.findByRole("button", { name: "Start shadowing" }),
    );

    expect(await screen.findByText("Choose a model to shadow")).toBeVisible();
    expect(mocks.create).not.toHaveBeenCalled();
  });

  it("checks the sample is 1 to 100 percent before it sends", async () => {
    renderCard();

    await chooseModel(/demo-tfidf/);
    const sample = screen.getByLabelText("Sample (% of calls)");
    await userEvent.clear(sample);
    await userEvent.type(sample, "0");
    await userEvent.click(
      screen.getByRole("button", { name: "Start shadowing" }),
    );

    expect(
      await screen.findByText("The sample is 1 to 100 percent"),
    ).toBeVisible();
    expect(mocks.create).not.toHaveBeenCalled();
  });

  it("starts a rule with the model, its style and the sample, then reads the rules again", async () => {
    mocks.create.mockResolvedValue({
      success: true,
      data: rule({ model_status: "active", prompt_style: "role" }),
    });
    const client = renderCard();
    await screen.findByTestId("shadow-rules-empty");

    await chooseModel(/zeroshot/);
    await userEvent.selectOptions(
      screen.getByLabelText("Prompt style"),
      "role",
    );
    const sample = screen.getByLabelText("Sample (% of calls)");
    await userEvent.clear(sample);
    await userEvent.type(sample, "40");
    await userEvent.click(
      screen.getByRole("button", { name: "Start shadowing" }),
    );

    await vi.waitFor(() =>
      expect(mocks.create).toHaveBeenCalledWith(
        expect.objectContaining({
          path: { campaign_id: "c1" },
          body: {
            model_version_id: "m3",
            prompt_style: "role",
            sample_percent: 40,
          },
        }),
      ),
    );
    await vi.waitFor(() => expect(mocks.rules).toHaveBeenCalledTimes(2));
    // `shadowStarted`: only the audit trail elsewhere.
    expect(client.getQueryState(TRAIL)?.isInvalidated).toBe(true);
    expect(client.getQueryState(MODEL)?.isInvalidated).toBe(false);
    // The form starts afresh.
    expect(screen.getByLabelText("Model to shadow")).toHaveValue("");
  });

  it("sends no style for a model that takes none", async () => {
    mocks.create.mockResolvedValue({ success: true, data: rule() });
    renderCard();

    await chooseModel(/zeroshot/);
    await chooseModel(/demo-tfidf/);
    await userEvent.click(
      screen.getByRole("button", { name: "Start shadowing" }),
    );

    await vi.waitFor(() =>
      expect(mocks.create).toHaveBeenCalledWith(
        expect.objectContaining({
          body: {
            model_version_id: "m9",
            prompt_style: "",
            sample_percent: 100,
          },
        }),
      ),
    );
  });

  it.each([
    [
      "shadow_limit",
      "This campaign already shadows 3 models, the most it may: stop one of them first.",
    ],
    [
      "shadow_rule_exists",
      "This model already shadows the campaign in that prompt style: the list shows its rule.",
    ],
  ])("explains a 409 %s and reads the rules again", async (code, message) => {
    mocks.create.mockRejectedValue(refusal(code));
    const client = renderCard();
    await screen.findByTestId("shadow-rules-empty");

    await chooseModel(/demo-tfidf/);
    await userEvent.click(
      screen.getByRole("button", { name: "Start shadowing" }),
    );

    expect(await screen.findByTestId("shadow-rule-notice")).toHaveTextContent(
      message,
    );
    await vi.waitFor(() => expect(mocks.rules).toHaveBeenCalledTimes(2));
    // `shadowRefused`: the models, read again.
    await vi.waitFor(() =>
      expect(client.getQueryState(MODEL)?.isInvalidated).toBe(true),
    );
  });

  it("explains a model disabled since the list was read, and reads the models again", async () => {
    mocks.create.mockRejectedValue(
      refusal("invalid_input", [
        {
          field: "model_version_id",
          message: "is not a candidate or active model",
        },
      ]),
    );
    renderCard();

    await chooseModel(/demo-tfidf/);
    expect(mocks.models).toHaveBeenCalledTimes(1);
    await userEvent.click(
      screen.getByRole("button", { name: "Start shadowing" }),
    );

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This model cannot be shadowed: an operator disabled it since the list was read",
    );
    expect(screen.getByLabelText("Model to shadow")).toHaveValue("");
    await vi.waitFor(() => expect(mocks.models).toHaveBeenCalledTimes(2));
  });

  it("explains a refused prompt style at its field", async () => {
    mocks.create.mockRejectedValue(
      refusal("invalid_input", [
        {
          field: "prompt_style",
          message: "zeroshot takes direct, literal or role",
        },
      ]),
    );
    renderCard();

    await chooseModel(/zeroshot/);
    await userEvent.click(
      screen.getByRole("button", { name: "Start shadowing" }),
    );

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The model takes no such prompt style (zeroshot takes direct, literal or role).",
    );
  });

  it("explains a refused sample at its field", async () => {
    mocks.create.mockRejectedValue(
      refusal("invalid_input", [
        { field: "body.sample_percent", message: "1 to 100" },
      ]),
    );
    renderCard();

    await chooseModel(/demo-tfidf/);
    await userEvent.click(
      screen.getByRole("button", { name: "Start shadowing" }),
    );

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The sample is 1 to 100 percent of the calls.",
    );
  });

  it("explains any other refusal in the API's words", async () => {
    mocks.create.mockRejectedValue({
      success: false,
      error: { code: "rate_limited", title: "Too many requests" },
    });
    renderCard();

    await chooseModel(/demo-tfidf/);
    await userEvent.click(
      screen.getByRole("button", { name: "Start shadowing" }),
    );

    expect(await screen.findByTestId("shadow-rule-notice")).toHaveTextContent(
      "Too many requests",
    );
  });

  it("offers no new rule while the campaign shadows three models", async () => {
    mocks.rules.mockResolvedValue({
      success: true,
      data: [
        rule({ id: "s1" }),
        rule({ id: "s2", prompt_style: "direct" }),
        rule({ id: "s3", prompt_style: "role" }),
        rule({ id: "s4", enabled: false, stopped_at: "2026-11-22T11:00:00Z" }),
      ],
    });
    renderCard();

    expect(await screen.findByTestId("shadow-at-limit")).toHaveTextContent(
      "This campaign shadows 3 models, the most it may",
    );
    expect(
      screen.getByRole("button", { name: "Start shadowing" }),
    ).toBeDisabled();
  });

  it("says when the models could not be read", async () => {
    mocks.models.mockRejectedValue({
      success: false,
      error: { code: "rate_limited", title: "Too many requests" },
    });
    renderCard();

    expect(await screen.findByTestId("shadow-models-error")).toHaveTextContent(
      "The models could not be read (Too many requests)",
    );
  });

  it("stops a rule after asking, then reads the rules again", async () => {
    mocks.rules
      .mockResolvedValueOnce({ success: true, data: [rule()] })
      .mockResolvedValue({
        success: true,
        data: [rule({ enabled: false, stopped_at: "2026-11-22T11:00:00Z" })],
      });
    mocks.stop.mockResolvedValue({
      success: true,
      data: rule({ enabled: false, stopped_at: "2026-11-22T11:00:00Z" }),
    });
    const client = renderCard();

    const row = await screen.findByTestId("shadow-rule-row");
    await userEvent.click(
      within(row).getByRole("button", { name: "Stop demo-tfidf wts-train-1" }),
    );
    const dialog = await screen.findByTestId("stop-shadow-dialog");
    expect(dialog).toHaveTextContent(
      "Stop shadowing with demo-tfidf wts-train-1?",
    );
    expect(dialog).toHaveTextContent(
      "The rule and the shadow assessments it wrote are kept",
    );
    expect(mocks.stop).not.toHaveBeenCalled();
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Stop shadowing" }),
    );

    await vi.waitFor(() =>
      expect(mocks.stop).toHaveBeenCalledWith(
        expect.objectContaining({
          path: { campaign_id: "c1", rule_id: "s1" },
        }),
      ),
    );
    await vi.waitFor(() =>
      expect(screen.getByTestId("shadow-rule-row")).toHaveAttribute(
        "data-state",
        "stopped",
      ),
    );
    expect(client.getQueryState(TRAIL)?.isInvalidated).toBe(true);
    expect(client.getQueryState(RULES)?.data).toBeDefined();
  });

  it("keeps a rule shadowing when the stop is dismissed", async () => {
    mocks.rules.mockResolvedValue({ success: true, data: [rule()] });
    renderCard();

    const row = await screen.findByTestId("shadow-rule-row");
    await userEvent.click(
      within(row).getByRole("button", { name: "Stop demo-tfidf wts-train-1" }),
    );
    const dialog = await screen.findByTestId("stop-shadow-dialog");
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Keep shadowing" }),
    );

    await vi.waitFor(() =>
      expect(screen.queryByTestId("stop-shadow-dialog")).toBeNull(),
    );
    expect(mocks.stop).not.toHaveBeenCalled();
  });

  it("explains a refused stop in the dialog, and reads the rules again", async () => {
    mocks.rules.mockResolvedValue({ success: true, data: [rule()] });
    mocks.stop.mockRejectedValue({
      success: false,
      error: { code: "not_found", title: "Shadow rule not found" },
    });
    renderCard();

    const row = await screen.findByTestId("shadow-rule-row");
    await userEvent.click(
      within(row).getByRole("button", { name: "Stop demo-tfidf wts-train-1" }),
    );
    const dialog = await screen.findByTestId("stop-shadow-dialog");
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Stop shadowing" }),
    );

    expect(
      await within(dialog).findByTestId("stop-shadow-notice"),
    ).toHaveTextContent("Shadow rule not found");
    await vi.waitFor(() => expect(mocks.rules).toHaveBeenCalledTimes(2));
    // `shadowStopRefused`: the rules, never the models.
    expect(mocks.models).toHaveBeenCalledTimes(1);
  });

  it("keeps the dialog through its exit when the stopped rule lands at once, and hands focus to the card's heading", async () => {
    // A 100 ms exit animation, as in a browser; jsdom has none of its own.
    const prototype = Element.prototype as unknown as Record<string, unknown>;
    prototype.getAnimations = () => [
      {
        finished: new Promise<void>((resolve) => setTimeout(resolve, 100)),
        effect: { getTiming: () => ({ duration: 100, iterations: 1 }) },
        pending: false,
        playState: "running",
      },
    ];
    try {
      mocks.rules
        .mockResolvedValueOnce({ success: true, data: [rule()] })
        .mockResolvedValue({
          success: true,
          data: [rule({ enabled: false, stopped_at: "2026-11-22T11:00:00Z" })],
        });
      mocks.stop.mockResolvedValue({
        success: true,
        data: rule({ enabled: false, stopped_at: "2026-11-22T11:00:00Z" }),
      });
      renderCard();

      const row = await screen.findByTestId("shadow-rule-row");
      await userEvent.click(
        within(row).getByRole("button", {
          name: "Stop demo-tfidf wts-train-1",
        }),
      );
      const dialog = await screen.findByTestId("stop-shadow-dialog");
      await userEvent.click(
        within(dialog).getByRole("button", { name: "Stop shadowing" }),
      );
      await vi.waitFor(() =>
        expect(screen.getByTestId("shadow-rule-row")).toHaveAttribute(
          "data-state",
          "stopped",
        ),
      );

      await vi.waitFor(() =>
        expect(screen.queryByTestId("stop-shadow-dialog")).toBeNull(),
      );
      await vi.waitFor(() =>
        expect(document.activeElement).toHaveTextContent("Shadow models"),
      );
      expect(document.activeElement).not.toBe(document.body);
    } finally {
      delete prototype.getAnimations;
    }
  });
});

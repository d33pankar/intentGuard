import type { ShadowAssessmentOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { llmEvidence } from "@/test/llm";

const mocks = vi.hoisted(() => ({ shadows: vi.fn(), rules: vi.fn() }));

vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    shadowAssessmentsListOptions: (
      o: Parameters<typeof actual.shadowAssessmentsListOptions>[0],
    ) => ({
      ...actual.shadowAssessmentsListOptions(o),
      queryFn: () => mocks.shadows(o),
    }),
    shadowRulesListOptions: (
      o: Parameters<typeof actual.shadowRulesListOptions>[0],
    ) => ({
      ...actual.shadowRulesListOptions(o),
      queryFn: () => mocks.rules(o),
    }),
  };
});

import { SHADOW_POLL_MS, ShadowCard } from "./shadow-card";

/** The deciding assessment: the default model, in no prompt style. */
const PRIMARY = {
  id: "a1",
  label: "INTERESTED",
  prompt_style: "",
  model_version: { id: "m1" },
};
const SCORED_AT = "2026-11-22T10:00:00Z";

/** A shadow assessment as `shadow_assessments_list` answers one. */
function shadow(
  fields: Partial<ShadowAssessmentOut> = {},
): ShadowAssessmentOut {
  return {
    id: "s1",
    communication_id: "k1",
    primary_id: "a1",
    model_version: {
      id: "m9",
      name: "demo-tfidf",
      version: "wts-train-1",
      kind: "linear",
    },
    policy_id: "p1",
    prompt_style: "",
    scored_scope: "customer",
    label: "INTERESTED",
    score: 0.71,
    calibrated_score: null,
    score_kind: "raw",
    score_used: 0.71,
    calibration_missing: false,
    guard: "",
    insufficient_signal: false,
    opt_out_detected: false,
    evidence: { schema: 2, cues: [] },
    latency_ms: 4,
    created_at: "2026-11-22T10:00:01Z",
    ...fields,
  } as ShadowAssessmentOut;
}

function renderCard(follow = false, pending = false) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <ShadowCard
        communicationId="k1"
        campaignId="c1"
        scoredAt={pending ? null : SCORED_AT}
        primary={pending ? null : PRIMARY}
        follow={follow}
        pending={pending}
      />
    </QueryClientProvider>,
  );
}

describe("ShadowCard", () => {
  beforeEach(() => {
    mocks.shadows.mockReset();
    mocks.rules.mockReset();
    mocks.rules.mockResolvedValue({ success: true, data: [] });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("asks for the communication's shadow rows", async () => {
    mocks.shadows.mockResolvedValue({ success: true, data: [] });
    renderCard();

    expect(await screen.findByTestId("shadow-empty")).toHaveTextContent(
      "No shadow model has scored this call: the campaign shadows no model.",
    );
    expect(mocks.shadows).toHaveBeenCalledWith(
      expect.objectContaining({ path: { communication_id: "k1" } }),
    );
  });

  it("shows an LLM shadow's rationale under its row, as plain text, and nothing under another model's", async () => {
    mocks.shadows.mockResolvedValue({
      success: true,
      data: [
        shadow(),
        shadow({
          id: "s3",
          model_version: {
            id: "m8",
            name: "acme-llm",
            version: "v1",
            kind: "llm",
          },
          evidence: {
            schema_version: 3,
            cues: [],
            llm: llmEvidence({ rationale: "<b>The stub</b> read it." }),
          },
        }),
      ],
    });
    renderCard();

    const llmRows = await screen.findAllByTestId("shadow-llm-row");
    expect(llmRows).toHaveLength(1);
    expect(within(llmRows[0]).getByTestId("llm-answered-by")).toHaveTextContent(
      "OpenAI-compatible · stub-model",
    );
    expect(within(llmRows[0]).getByTestId("llm-rationale").textContent).toBe(
      "<b>The stub</b> read it.",
    );
    expect(llmRows[0].querySelector("b")).toBeNull();
    expect(within(llmRows[0]).getByTestId("llm-grounded")).toHaveTextContent(
      "Grounded",
    );
  });

  it("shows each row's model, label, score and the score its label read, beside the decision's", async () => {
    mocks.shadows.mockResolvedValue({
      success: true,
      data: [
        shadow(),
        shadow({
          id: "s2",
          model_version: {
            id: "m7",
            name: "acme-setfit",
            version: "v2",
            kind: "onnx",
          },
          prompt_style: "direct",
          label: "DISENGAGED",
          score: 0.31,
          calibrated_score: 0.22,
          score_kind: "calibrated",
          score_used: 0.22,
          guard: "opt_out",
        }),
      ],
    });
    renderCard();

    const rows = await screen.findAllByTestId("shadow-row");
    expect(rows).toHaveLength(2);
    const [same, other] = rows;
    expect(
      within(same).getByRole("link", { name: "demo-tfidf wts-train-1" }),
    ).toHaveAttribute("href", "/models/m9");
    expect(within(same).getByTestId("shadow-label")).toHaveTextContent(
      "Interested",
    );
    expect(within(same).getByTestId("shadow-score-read")).toHaveTextContent(
      "0.71 raw",
    );
    expect(within(same).getByTestId("shadow-beside")).toHaveTextContent(
      "Same label",
    );

    expect(other).toHaveTextContent("acme-setfit v2 · direct");
    expect(within(other).getByTestId("shadow-label")).toHaveTextContent(
      "Disengaged",
    );
    expect(other).toHaveTextContent("calibrated 0.22");
    expect(other).toHaveTextContent("by the opt-out rule");
    expect(within(other).getByTestId("shadow-score-read")).toHaveTextContent(
      "0.22 calibrated",
    );
    expect(within(other).getByTestId("shadow-beside")).toHaveTextContent(
      "Differs: the deciding model said Interested",
    );
  });

  it("never claims a shadow row decided anything", async () => {
    mocks.shadows.mockResolvedValue({ success: true, data: [shadow()] });
    renderCard();

    const card = await screen.findByTestId("shadow-card");
    await within(card).findByTestId("shadow-row");
    expect(card).toHaveTextContent("They never decide");
    expect(card).not.toHaveTextContent(/\bdecided\b/);
  });

  it("notes a calibration missing for the style: the label is the raw score's, and a decision would have gone to review", async () => {
    mocks.shadows.mockResolvedValue({
      success: true,
      data: [shadow({ calibration_missing: true })],
    });
    renderCard();

    expect(
      await screen.findByTestId("shadow-calibration-missing"),
    ).toHaveTextContent(
      "its label is read from the raw score. Had it decided, the call would have gone to review.",
    );
  });

  it("says a row that shadows an earlier assessment does", async () => {
    mocks.shadows.mockResolvedValue({
      success: true,
      data: [shadow({ primary_id: "a0" })],
    });
    renderCard();

    expect(await screen.findByTestId("shadow-beside")).toHaveTextContent(
      "Beside an earlier assessment",
    );
  });

  it("explains a refusal in the API's words", async () => {
    mocks.shadows.mockRejectedValue({
      success: false,
      error: { code: "rate_limited", title: "Too many requests" },
    });
    renderCard();

    expect(await screen.findByText("Too many requests")).toBeInTheDocument();
  });

  /** An enabled rule of the campaign, as `shadow_rules_list` answers one. */
  /** A rule of the campaign, as `shadow_rules_list` answers one. */
  function enabledRule(
    modelId: string,
    style = "",
    fields: Record<string, unknown> = {},
  ) {
    return {
      id: `r-${modelId}-${style}`,
      campaign_id: "c1",
      model_version: {
        id: modelId,
        name: modelId,
        version: "1",
        kind: "linear",
      },
      model_status: "candidate",
      prompt_style: style,
      sample_percent: 100,
      enabled: true,
      created_by: null,
      created_at: "2026-11-22T09:00:00Z",
      stopped_at: null,
      ...fields,
    };
  }

  it("reads the rows again while the rules that can shadow the call say more may come, and stops once they have", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mocks.rules.mockResolvedValue({
      success: true,
      data: [
        enabledRule("m9"),
        // None of these writes a row for this call.
        enabledRule("m7", "", { enabled: false }),
        enabledRule("m5", "", { model_status: "disabled" }),
        enabledRule("m6", "", { created_at: "2026-11-22T10:00:05Z" }),
        enabledRule("m1"),
      ],
    });
    mocks.shadows
      .mockResolvedValueOnce({ success: true, data: [] })
      .mockResolvedValue({ success: true, data: [shadow()] });
    renderCard(true);

    expect(await screen.findByTestId("shadow-empty")).toHaveTextContent(
      "1 shadow rule of this campaign may score this call; their rows come after the decision.",
    );
    expect(mocks.rules).toHaveBeenCalledWith(
      expect.objectContaining({ path: { campaign_id: "c1" } }),
    );
    await act(() => vi.advanceTimersByTimeAsync(SHADOW_POLL_MS));
    expect(await screen.findByTestId("shadow-row")).toBeInTheDocument();

    // One rule that can shadow it, one row: nothing more to wait for.
    const calls = mocks.shadows.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(SHADOW_POLL_MS * 3));
    expect(mocks.shadows).toHaveBeenCalledTimes(calls);
  });

  it("never polls for a campaign that shadows no model, even while it follows", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mocks.shadows.mockResolvedValue({ success: true, data: [] });
    renderCard(true);

    expect(await screen.findByTestId("shadow-empty")).toHaveTextContent(
      "the campaign shadows no model",
    );
    await vi.waitFor(() => expect(mocks.rules).toHaveBeenCalledTimes(1));
    await act(() => vi.advanceTimersByTimeAsync(SHADOW_POLL_MS * 3));
    expect(mocks.shadows).toHaveBeenCalledTimes(1);
  });

  it("says why no rule can shadow the call, and never polls for it", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mocks.rules.mockResolvedValue({
      success: true,
      data: [
        enabledRule("m1"),
        enabledRule("m6", "", { created_at: "2026-11-22T10:00:05Z" }),
      ],
    });
    mocks.shadows.mockResolvedValue({ success: true, data: [] });
    renderCard(true);

    await vi.waitFor(() =>
      expect(screen.getByTestId("shadow-empty")).toHaveTextContent(
        "the campaign's shadow rules started after it was scored, or shadow the model that decided it",
      ),
    );
    await act(() => vi.advanceTimersByTimeAsync(SHADOW_POLL_MS * 3));
    expect(mocks.shadows).toHaveBeenCalledTimes(1);
  });

  it("reads the rows once when it does not follow, and says the call was sampled out or is not yet scored", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mocks.rules.mockResolvedValue({ success: true, data: [enabledRule("m9")] });
    mocks.shadows.mockResolvedValue({ success: true, data: [] });
    renderCard(false);

    await vi.waitFor(() =>
      expect(screen.getByTestId("shadow-empty")).toHaveTextContent(
        "No row yet from the campaign's 1 shadow rule: this call was sampled out, or is not yet scored.",
      ),
    );
    await act(() => vi.advanceTimersByTimeAsync(SHADOW_POLL_MS * 3));
    expect(mocks.shadows).toHaveBeenCalledTimes(1);
  });

  it("says a pending call's rows come after its decision, without polling", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mocks.rules.mockResolvedValue({ success: true, data: [enabledRule("m9")] });
    mocks.shadows.mockResolvedValue({ success: true, data: [] });
    renderCard(false, true);

    await vi.waitFor(() =>
      expect(screen.getByTestId("shadow-empty")).toHaveTextContent(
        "their rows come after the decision",
      ),
    );
    await act(() => vi.advanceTimersByTimeAsync(SHADOW_POLL_MS * 3));
    expect(mocks.shadows).toHaveBeenCalledTimes(1);
  });
});

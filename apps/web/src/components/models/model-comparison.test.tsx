import type {
  AgainstPeopleOut,
  ComparisonOut,
  DisagreementOut,
  RateOut,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { campaignUsing } from "@/test/models";

const mocks = vi.hoisted(() => ({
  compare: vi.fn(),
  disagreements: vi.fn(),
  campaigns: vi.fn(),
}));

// Real query keys, answers from the mocks.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  type Options<T extends (...args: never[]) => unknown> = Parameters<T>[0];
  return {
    ...actual,
    modelsCompareOptions: (o: Options<typeof actual.modelsCompareOptions>) => ({
      ...actual.modelsCompareOptions(o),
      queryFn: () => mocks.compare(o),
    }),
    modelsCompareDisagreementsInfiniteOptions: (
      o: Options<typeof actual.modelsCompareDisagreementsInfiniteOptions>,
    ) => ({
      ...actual.modelsCompareDisagreementsInfiniteOptions(o),
      queryFn: ({ pageParam }: { pageParam: unknown }) =>
        mocks.disagreements(o, pageParam),
    }),
    campaignsListOptions: (
      o?: Options<typeof actual.campaignsListOptions>,
    ) => ({
      ...actual.campaignsListOptions(o),
      queryFn: () => mocks.campaigns(o),
    }),
  };
});

import { DAY_COMMIT_MS, ModelComparison } from "./model-comparison";

/** The day the tests run on: the comparison opens on the 30 days up to it. */
const NOW = new Date("2026-11-22T10:00:00Z");
const FROM = "2026-10-24T00:00:00.000Z";
const TO = "2026-11-23T00:00:00.000Z";

const TFIDF = {
  id: "m9",
  prompt_styles: [] as string[],
  default_prompt_style: "",
};
const ZEROSHOT = {
  id: "m3",
  prompt_styles: ["direct", "literal", "role"],
  default_prompt_style: "literal",
};

function rate(count: number, n: number, low = 0.2, high = 0.9): RateOut {
  return n === 0
    ? { count, n, estimate: null, low: null, high: null }
    : { count, n, estimate: count / n, low, high };
}

const LABELS = ["INTERESTED", "UNCERTAIN", "DISENGAGED"];

const BASELINE_BRIEF = {
  id: "m1",
  name: "baseline",
  version: "1.0",
  kind: "baseline",
};
const ZEROSHOT_BRIEF = {
  id: "m3",
  name: "zeroshot",
  version: "1.0",
  kind: "nli",
};

/** Each model's accuracy against one source of people's labels. */
function people(
  source: string,
  n: number,
  activeRight: number,
  candidateRight: number,
  test: { b: number; c: number; p_value: number } = { b: 0, c: 0, p_value: 1 },
): AgainstPeopleOut {
  return {
    source,
    n,
    active: rate(activeRight, n, 0.3, 0.95),
    candidate: rate(candidateRight, n, 0.15, 0.85),
    ...test,
  };
}

function confusion(counts: Record<string, number>) {
  return LABELS.flatMap((active) =>
    LABELS.map((candidate) => ({
      active,
      candidate,
      count: counts[`${active}:${candidate}`] ?? 0,
    })),
  );
}

function comparison(fields: Partial<ComparisonOut> = {}): ComparisonOut {
  return {
    model: {
      id: "m9",
      name: "demo-tfidf",
      version: "wts-train-1",
      kind: "linear",
    },
    campaign: {
      id: "c1",
      name: "Default",
      product_id: "p1",
      product_name: "Gold Card",
    },
    prompt_style: "",
    active_model: null,
    start: FROM,
    end: TO,
    scored: 10,
    self_scored: 0,
    active_models: [
      { model: BASELINE_BRIEF, prompt_style: "", scored: 10, shadowed: 8 },
    ],
    coverage: rate(8, 10, 0.49, 0.94),
    guard_decided: 0,
    agreement: rate(6, 8, 0.41, 0.93),
    confusion: confusion({
      "INTERESTED:INTERESTED": 4,
      "DISENGAGED:DISENGAGED": 2,
      "INTERESTED:DISENGAGED": 1,
      "UNCERTAIN:INTERESTED": 1,
    }),
    replayed: 7,
    fused_not_replayed: false,
    unchanged: 5,
    changes: [
      { before: "continue", after: "stop", count: 1 },
      { before: "continue", after: "review", count: 0 },
      { before: "stop", after: "continue", count: 0 },
      { before: "stop", after: "review", count: 0 },
      { before: "review", after: "continue", count: 1 },
      { before: "review", after: "stop", count: 0 },
    ],
    against_people: [
      people("annotation", 4, 3, 2, { b: 1, c: 0, p_value: 1 }),
      people("review", 0, 0, 0),
      people("override", 1, 1, 0, { b: 1, c: 0, p_value: 1 }),
    ],
    by_scenario: [
      {
        key: "clear_interest",
        guard_decided: 1,
        agreement: rate(3, 4),
        people: people("annotation", 2, 2, 1, { b: 1, c: 0, p_value: 1 }),
      },
    ],
    by_style: [],
    ...fields,
  };
}

function disagreement(fields: Partial<DisagreementOut> = {}): DisagreementOut {
  return {
    id: "s1",
    communication_id: "k2aaaaaa-0000-0000-0000-000000000000",
    created_at: "2026-11-22T09:00:00Z",
    active_model_version_id: "m1",
    active_label: "INTERESTED",
    active_score: 0.82,
    active_score_used: 0.82,
    candidate_label: "DISENGAGED",
    candidate_score: 0.31,
    candidate_score_used: 0.25,
    candidate_guard: "",
    ...fields,
  };
}

function page(items: DisagreementOut[], next: string | null = null) {
  return { success: true, data: { items, next_cursor: next } };
}

function renderComparison(
  props: Partial<Parameters<typeof ModelComparison>[0]> = {},
) {
  // The app's own query defaults (`app-providers.tsx`), so the requests
  // counted are the ones a reader's browser sends.
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: 30_000 } },
  });
  render(
    <QueryClientProvider client={client}>
      <ModelComparison model={TFIDF} {...props} />
    </QueryClientProvider>,
  );
}

/** The query the latest comparison asked for. */
function lastCompareQuery() {
  const calls = mocks.compare.mock.calls;
  return calls[calls.length - 1]?.[0]?.query;
}

describe("ModelComparison", () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true, now: NOW });
    for (const mock of Object.values(mocks)) {
      mock.mockReset();
    }
    mocks.campaigns.mockResolvedValue({
      success: true,
      data: [
        campaignUsing({ model_version: null }),
        campaignUsing({ id: "c2", name: "Spring", model_version: null }),
      ],
    });
    mocks.compare.mockResolvedValue({ success: true, data: comparison() });
    mocks.disagreements.mockResolvedValue(page([disagreement()]));
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("asks for a campaign before it compares anything", async () => {
    renderComparison();

    expect(await screen.findByTestId("comparison-choose")).toHaveTextContent(
      "Choose a campaign this model shadows",
    );
    expect(mocks.compare).not.toHaveBeenCalled();
  });

  it("compares over the linked campaign and the last 30 UTC days, today included", async () => {
    renderComparison({ initialCampaignId: "c1" });

    expect(await screen.findByTestId("comparison-scope")).toHaveTextContent(
      "Gold Card · Default · 2026-10-24 to 2026-11-22 (UTC)",
    );
    expect(mocks.compare).toHaveBeenCalledWith(
      expect.objectContaining({
        path: { model_id: "m9" },
        query: {
          campaign_id: "c1",
          from: FROM,
          to: TO,
          prompt_style: null,
          active_model_id: null,
        },
      }),
    );
    expect(screen.getByLabelText("From")).toHaveValue("2026-10-24");
    expect(screen.getByLabelText("To")).toHaveValue("2026-11-22");
    // A model that takes no prompt style offers none.
    expect(screen.queryByLabelText("Prompt style")).toBeNull();
  });

  it("compares over the campaign chosen in the picker", async () => {
    renderComparison();

    const select = await screen.findByLabelText("Campaign");
    await vi.waitFor(() =>
      expect(within(select).getAllByRole("option")).toHaveLength(3),
    );
    await userEvent.selectOptions(select, "c2");

    await screen.findByTestId("comparison-results");
    expect(lastCompareQuery()).toEqual(
      expect.objectContaining({ campaign_id: "c2" }),
    );
  });

  it("compares again over a new period once a day is committed, and refuses one that ends before it starts", async () => {
    renderComparison({ initialCampaignId: "c1" });
    await screen.findByTestId("comparison-results");

    const from = screen.getByLabelText("From");
    await userEvent.clear(from);
    await userEvent.type(from, "2026-11-01");
    await userEvent.tab();
    await vi.waitFor(() =>
      expect(lastCompareQuery()).toEqual(
        expect.objectContaining({ from: "2026-11-01T00:00:00.000Z", to: TO }),
      ),
    );

    const calls = mocks.compare.mock.calls.length;
    const to = screen.getByLabelText("To");
    await userEvent.clear(to);
    await userEvent.type(to, "2026-10-30{Enter}");
    expect(
      await screen.findByTestId("comparison-period-problem"),
    ).toHaveTextContent("The period ends before it starts.");
    expect(screen.queryByTestId("comparison-results")).toBeNull();
    expect(mocks.compare).toHaveBeenCalledTimes(calls);
  });

  it("reads a typed day once, after typing pauses, never per keystroke", async () => {
    renderComparison({ initialCampaignId: "c1" });
    await screen.findByTestId("comparison-results");
    const calls = mocks.compare.mock.calls.length;

    const from = screen.getByLabelText("From");
    await userEvent.clear(from);
    await userEvent.type(from, "2026-11-01");
    // Still typing: the comparison has not moved.
    expect(mocks.compare).toHaveBeenCalledTimes(calls);
    expect(screen.getByTestId("comparison-scope")).toHaveTextContent(
      "2026-10-24 to 2026-11-22",
    );

    await act(() => vi.advanceTimersByTimeAsync(DAY_COMMIT_MS));
    await vi.waitFor(() =>
      expect(screen.getByTestId("comparison-scope")).toHaveTextContent(
        "2026-11-01 to 2026-11-22",
      ),
    );
    expect(mocks.compare).toHaveBeenCalledTimes(calls + 1);
  });

  it("writes the chosen campaign and style back to the address, so a reload shows them", async () => {
    window.history.replaceState(null, "", "/models/m3?tab=comparison");
    try {
      renderComparison({ model: ZEROSHOT });

      const select = await screen.findByLabelText("Campaign");
      await vi.waitFor(() =>
        expect(within(select).getAllByRole("option")).toHaveLength(3),
      );
      await userEvent.selectOptions(select, "c2");
      await userEvent.selectOptions(
        screen.getByLabelText("Prompt style"),
        "role",
      );

      const query = new URLSearchParams(window.location.search);
      expect(window.location.pathname).toBe("/models/m3");
      expect(query.get("tab")).toBe("comparison");
      expect(query.get("campaign")).toBe("c2");
      expect(query.get("style")).toBe("role");

      await userEvent.selectOptions(select, "");
      expect(new URLSearchParams(window.location.search).has("campaign")).toBe(
        false,
      );
    } finally {
      window.history.replaceState(null, "", "/");
    }
  });

  it("offers the prompt styles of a model that has them, opening on the linked one", async () => {
    mocks.compare.mockResolvedValue({
      success: true,
      data: comparison({ prompt_style: "role" }),
    });
    renderComparison({
      model: ZEROSHOT,
      initialCampaignId: "c1",
      initialStyle: "role",
    });

    const style = await screen.findByLabelText("Prompt style");
    expect(style).toHaveValue("role");
    expect(await screen.findByTestId("comparison-scope")).toHaveTextContent(
      "prompt style role",
    );
    expect(lastCompareQuery()).toEqual(
      expect.objectContaining({ prompt_style: "role" }),
    );

    await userEvent.selectOptions(style, "direct");
    await vi.waitFor(() =>
      expect(lastCompareQuery()).toEqual(
        expect.objectContaining({ prompt_style: "direct" }),
      ),
    );
  });

  it("opens a model with styles on its own default when the link names none it has", async () => {
    renderComparison({
      model: ZEROSHOT,
      initialCampaignId: "c1",
      initialStyle: "nonsense",
    });

    expect(await screen.findByLabelText("Prompt style")).toHaveValue("literal");
  });

  it("shows a skeleton while the comparison is read", async () => {
    mocks.compare.mockReturnValue(new Promise(() => {}));
    renderComparison({ initialCampaignId: "c1" });

    const card = await screen.findByTestId("model-comparison");
    await vi.waitFor(() => expect(mocks.compare).toHaveBeenCalled());
    expect(card.querySelector("[data-slot=skeleton]")).not.toBeNull();
    expect(screen.queryByTestId("comparison-results")).toBeNull();
  });

  it("explains a refusal in the API's words", async () => {
    mocks.compare.mockRejectedValue({
      success: false,
      error: {
        code: "invalid_input",
        title: "Invalid input",
        detail: "The model takes no such prompt style",
      },
    });
    renderComparison({ initialCampaignId: "c1" });

    expect(await screen.findByTestId("comparison-error")).toHaveTextContent(
      "The model takes no such prompt style",
    );
  });

  it("shows the scored calls, the coverage and the agreement with their intervals", async () => {
    renderComparison({ initialCampaignId: "c1" });

    expect(
      await screen.findByTestId("comparison-scored-value"),
    ).toHaveTextContent("10");
    expect(screen.getByTestId("comparison-coverage-value")).toHaveTextContent(
      "80%",
    );
    expect(screen.getByTestId("comparison-coverage-detail")).toHaveTextContent(
      "8 of 10 · 95% CI 49% – 94%",
    );
    expect(screen.getByTestId("comparison-agreement-value")).toHaveTextContent(
      "75%",
    );
    expect(screen.getByTestId("comparison-agreement-detail")).toHaveTextContent(
      "6 of 8 · 95% CI 41% – 93%",
    );
  });

  it("says when no call of the campaign was scored in the period", async () => {
    mocks.compare.mockResolvedValue({
      success: true,
      data: comparison({
        scored: 0,
        coverage: rate(0, 0),
        agreement: rate(0, 0),
      }),
    });
    renderComparison({ initialCampaignId: "c1" });

    expect(await screen.findByTestId("comparison-empty")).toHaveTextContent(
      "No call of this campaign was decided in this period by another model, or by this one in another style.",
    );
    expect(screen.getByTestId("comparison-agreement-value")).toHaveTextContent(
      "not defined",
    );
    expect(screen.queryByTestId("comparison-confusion")).toBeNull();
    expect(mocks.disagreements).not.toHaveBeenCalled();
  });

  it("says when the model shadowed none of the calls, linking the campaign to shadow it on", async () => {
    mocks.compare.mockResolvedValue({
      success: true,
      data: comparison({ coverage: rate(0, 10), agreement: rate(0, 0) }),
    });
    renderComparison({ initialCampaignId: "c1" });

    const empty = await screen.findByTestId("comparison-empty");
    expect(empty).toHaveTextContent(
      "This model shadowed none of the 10 calls scored in this period.",
    );
    expect(
      within(empty).getByRole("link", { name: /shadow it on the campaign/i }),
    ).toHaveAttribute("href", "/campaigns/c1");
    expect(screen.queryByTestId("comparison-changes")).toBeNull();
  });

  it("shows the confusion, the deciding model's label by this model's", async () => {
    renderComparison({ initialCampaignId: "c1" });

    const table = await screen.findByTestId("comparison-confusion");
    expect(
      within(table).getByTestId("confusion-INTERESTED-INTERESTED"),
    ).toHaveTextContent("4");
    expect(
      within(table).getByTestId("confusion-INTERESTED-DISENGAGED"),
    ).toHaveTextContent("1");
    expect(
      within(table).getByTestId("confusion-UNCERTAIN-DISENGAGED"),
    ).toHaveTextContent("0");
    // Agreement and empty cells list nothing; a disagreement with calls does.
    expect(
      within(
        within(table).getByTestId("confusion-INTERESTED-INTERESTED"),
      ).queryByRole("button"),
    ).toBeNull();
    expect(
      within(
        within(table).getByTestId("confusion-UNCERTAIN-DISENGAGED"),
      ).queryByRole("button"),
    ).toBeNull();
    expect(within(table).getAllByRole("button")).toHaveLength(2);
    // The table names its orientation in its caption.
    expect(
      within(table).getByText(
        /^Rows: the deciding model's label; columns: this model's/,
      ),
    ).toBeInTheDocument();
  });

  it("keeps a confusion cell's name when it is chosen: only its pressed state changes", async () => {
    renderComparison({ initialCampaignId: "c1" });

    const name =
      "1 call the deciding model labelled Interested and this model Disengaged";
    const button = await screen.findByRole("button", { name });
    expect(button).toHaveAttribute("aria-pressed", "false");
    await userEvent.click(button);
    expect(screen.getByRole("button", { name })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("lists the calls labelled apart, each linked to its page, with both labels and scores", async () => {
    renderComparison({ initialCampaignId: "c1" });

    const row = await screen.findByTestId("disagreement-row");
    expect(within(row).getByRole("link", { name: "k2aaaaaa" })).toHaveAttribute(
      "href",
      "/communications/k2aaaaaa-0000-0000-0000-000000000000",
    );
    expect(within(row).getByTestId("disagreement-active")).toHaveTextContent(
      "Interested 0.82",
    );
    expect(within(row).getByTestId("disagreement-candidate")).toHaveTextContent(
      "Disengaged 0.25 (raw 0.31)",
    );
    expect(mocks.disagreements).toHaveBeenCalledWith(
      expect.objectContaining({
        path: { model_id: "m9" },
        query: expect.objectContaining({
          campaign_id: "c1",
          from: FROM,
          to: TO,
          active_label: null,
          candidate_label: null,
        }),
      }),
      expect.anything(),
    );
  });

  it("narrows the disagreements to a chosen confusion cell, and shows them all again", async () => {
    renderComparison({ initialCampaignId: "c1" });
    await screen.findByTestId("disagreement-row");

    const cell = screen.getByTestId("confusion-UNCERTAIN-INTERESTED");
    const button = within(cell).getByRole("button");
    expect(button).toHaveAttribute("aria-pressed", "false");
    mocks.disagreements.mockResolvedValue(
      page([
        disagreement({
          id: "s2",
          communication_id: "k3bbbbbb-0000-0000-0000-000000000000",
          active_label: "UNCERTAIN",
          candidate_label: "INTERESTED",
        }),
      ]),
    );
    await userEvent.click(button);

    expect(await screen.findByTestId("disagreements-filter")).toHaveTextContent(
      "Deciding model Uncertain, this model Interested",
    );
    expect(cell).toHaveAttribute("data-selected", "true");
    expect(within(cell).getByRole("button")).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(
      await screen.findByRole("link", { name: "k3bbbbbb" }),
    ).toBeInTheDocument();
    expect(mocks.disagreements).toHaveBeenLastCalledWith(
      expect.objectContaining({
        query: expect.objectContaining({
          active_label: "UNCERTAIN",
          candidate_label: "INTERESTED",
        }),
      }),
      expect.anything(),
    );

    await userEvent.click(
      screen.getByRole("button", { name: "Show every disagreement" }),
    );
    expect(screen.queryByTestId("disagreements-filter")).toBeNull();
    expect(cell).not.toHaveAttribute("data-selected");
  });

  it("says a chosen cell holds no call any more", async () => {
    renderComparison({ initialCampaignId: "c1" });
    await screen.findByTestId("disagreement-row");

    mocks.disagreements.mockResolvedValue(page([]));
    await userEvent.click(
      within(screen.getByTestId("confusion-INTERESTED-DISENGAGED")).getByRole(
        "button",
      ),
    );

    expect(await screen.findByTestId("disagreements-empty")).toHaveTextContent(
      "No call in this cell.",
    );
  });

  it("loads more disagreements from the cursor", async () => {
    mocks.disagreements
      .mockResolvedValueOnce(page([disagreement()], "next-1"))
      .mockResolvedValueOnce(
        page([
          disagreement({
            id: "s9",
            communication_id: "k9cccccc-0000-0000-0000-000000000000",
          }),
        ]),
      );
    renderComparison({ initialCampaignId: "c1" });

    await screen.findByTestId("disagreement-row");
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));

    await vi.waitFor(() =>
      expect(screen.getAllByTestId("disagreement-row")).toHaveLength(2),
    );
    expect(mocks.disagreements).toHaveBeenLastCalledWith(
      expect.anything(),
      "next-1",
    );
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("says when the two models labelled every shadowed call alike", async () => {
    mocks.disagreements.mockResolvedValue(page([]));
    renderComparison({ initialCampaignId: "c1" });

    expect(await screen.findByTestId("disagreements-empty")).toHaveTextContent(
      "The two models gave every shadowed call the same label.",
    );
  });

  it("lists the decisions that would change, continue to stop first and set apart as the costly one", async () => {
    renderComparison({ initialCampaignId: "c1" });

    const changes = await screen.findByTestId("comparison-changes");
    const rows = within(changes).getAllByTestId("comparison-change");
    expect(rows).toHaveLength(6);
    expect(rows[0]).toHaveAttribute("data-costly", "true");
    expect(rows[0]).toHaveTextContent("ContinueStop");
    expect(rows[0]).toHaveTextContent("Costly: outreach would stop");
    expect(rows[0]).toHaveTextContent("1");
    for (const row of rows.slice(1)) {
      expect(row).not.toHaveAttribute("data-costly");
    }
    expect(rows[4]).toHaveTextContent("ReviewContinue1");
    // Neutral emphasis: the decision colours stay with decision pills.
    expect(rows[0].className).not.toMatch(/emerald|red-|amber/);
    expect(
      within(changes).getByTestId("comparison-replayed"),
    ).toHaveTextContent(
      "7 shadowed calls' decisions replayed with this model's label and score under the same policy: 5 unchanged, 2 changed. 1 shadowed call was not replayed",
    );
  });

  it("says a windowed campaign's fused decisions are never replayed", async () => {
    mocks.compare.mockResolvedValue({
      success: true,
      data: comparison({ fused_not_replayed: true, replayed: 0, unchanged: 0 }),
    });
    renderComparison({ initialCampaignId: "c1" });

    const changes = await screen.findByTestId("comparison-changes");
    expect(
      within(changes).getByTestId("comparison-replayed"),
    ).toHaveTextContent(
      "8 shadowed calls were not replayed: a fused decision never is.",
    );
    expect(
      within(changes).getByTestId("comparison-fused-not-replayed"),
    ).toHaveTextContent(
      "This campaign decides over windows: a fused decision read its window under the policy of its time, even with one input, so it is never replayed.",
    );
  });

  it("says nothing of windows for a per-communication campaign", async () => {
    renderComparison({ initialCampaignId: "c1" });

    await screen.findByTestId("comparison-changes");
    expect(screen.queryByTestId("comparison-fused-not-replayed")).toBeNull();
  });

  it("measures the two models against annotators, with the McNemar test", async () => {
    renderComparison({ initialCampaignId: "c1" });

    const section = await screen.findByTestId("comparison-people");
    const annotation = within(section).getByTestId("people-annotation");
    expect(annotation).toHaveTextContent(
      "Annotations · Two people, blind to both models. n = 4",
    );
    expect(within(annotation).getByTestId("people-active")).toHaveTextContent(
      "Deciding model75%3 of 495% CI 30% – 95%",
    );
    expect(
      within(annotation).getByTestId("people-candidate"),
    ).toHaveTextContent("This model50%2 of 4");
    expect(
      within(annotation).getByTestId("comparison-mcnemar"),
    ).toHaveTextContent(
      "1 call only the deciding model got right, 0 only this model; exact McNemar p = 1.000.",
    );
  });

  it("shows reviews and overrides as counts under a caveat, never as a measurement", async () => {
    mocks.compare.mockResolvedValue({
      success: true,
      data: comparison({
        against_people: [
          people("annotation", 4, 3, 2, { b: 1, c: 0, p_value: 1 }),
          people("review", 12, 0, 7, { b: 0, c: 7, p_value: 0.0156 }),
          people("override", 5, 0, 4, { b: 0, c: 4, p_value: 0.125 }),
        ],
      }),
    });
    renderComparison({ initialCampaignId: "c1" });

    const unmeasured = await screen.findByTestId("people-unmeasured");
    expect(within(unmeasured).getByTestId("people-caveat")).toHaveTextContent(
      "Favours this model by construction: not a measurement.",
    );
    const review = within(unmeasured).getByTestId("people-review");
    expect(review).toHaveTextContent(
      "Reviews · Calls the deciding model sent to review, labelled by the reviewer. 12 calls: the reviewer's label is the deciding model's on 0, this model's on 7.",
    );
    const override = within(unmeasured).getByTestId("people-override");
    expect(override).toHaveTextContent("Decisions disputed by the reviewer.");
    expect(override).toHaveTextContent(
      "5 calls: the reviewer's label is the deciding model's on 0, this model's on 4.",
    );
    // No rate, interval or p-value for either, and no anchoring wording.
    for (const row of [review, override]) {
      expect(row.textContent).not.toMatch(/%|p =|CI/);
    }
    expect(screen.getByTestId("comparison-people")).not.toHaveTextContent(
      "saw the deciding model's score",
    );
    expect(screen.getAllByTestId("comparison-mcnemar")).toHaveLength(1);
  });

  it("says no annotator has measured the calls when only reviews or overrides labelled them", async () => {
    mocks.compare.mockResolvedValue({
      success: true,
      data: comparison({
        against_people: [
          people("annotation", 0, 0, 0),
          people("review", 3, 1, 2),
          people("override", 0, 0, 0),
        ],
      }),
    });
    renderComparison({ initialCampaignId: "c1" });

    expect(
      await screen.findByTestId("people-annotation-none"),
    ).toHaveTextContent("annotate them to measure the two models");
    expect(screen.queryByTestId("comparison-mcnemar")).toBeNull();
    expect(screen.getByTestId("people-override")).toHaveTextContent(
      "None in these calls.",
    );
  });

  it("says when no person has labelled the calls", async () => {
    mocks.compare.mockResolvedValue({
      success: true,
      data: comparison({
        against_people: [
          people("annotation", 0, 0, 0),
          people("review", 0, 0, 0),
          people("override", 0, 0, 0),
        ],
      }),
    });
    renderComparison({ initialCampaignId: "c1" });

    expect(
      await screen.findByTestId("comparison-people-none"),
    ).toHaveTextContent("No person has labelled these calls yet");
  });

  it("says the calls this model decided itself, and those a guard decided, are left out", async () => {
    mocks.compare.mockResolvedValue({
      success: true,
      data: comparison({ self_scored: 3, guard_decided: 2 }),
    });
    renderComparison({ initialCampaignId: "c1" });

    expect(
      await screen.findByTestId("comparison-scored-note"),
    ).toHaveTextContent(
      "3 calls this model decided itself in this style left out.",
    );
    expect(screen.getByTestId("comparison-agreement-note")).toHaveTextContent(
      "2 shadowed calls a guard decided left out: a guard gives both models the same label.",
    );
    expect(
      screen.getByTestId("comparison-confusion-caption"),
    ).toHaveTextContent("2 shadowed calls a guard decided left out");
  });

  it("names no left-out calls when there are none", async () => {
    renderComparison({ initialCampaignId: "c1" });

    await screen.findByTestId("comparison-scored-value");
    expect(screen.queryByTestId("comparison-scored-note")).toBeNull();
    expect(screen.queryByTestId("comparison-agreement-note")).toBeNull();
  });

  it("lists the deciding models, and offers no choice when one decided every call", async () => {
    renderComparison({ initialCampaignId: "c1" });

    const row = await screen.findByTestId("comparison-active-model");
    expect(
      within(row).getByRole("link", { name: "baseline 1.0" }),
    ).toHaveAttribute("href", "/models/m1");
    expect(row).toHaveTextContent("baseline 1.0—108");
    expect(screen.queryByLabelText("Deciding model")).toBeNull();
  });

  it("reads the comparison against one deciding model, keeping every choice offered", async () => {
    const two = [
      { model: BASELINE_BRIEF, prompt_style: "", scored: 7, shadowed: 6 },
      {
        model: ZEROSHOT_BRIEF,
        prompt_style: "literal",
        scored: 2,
        shadowed: 1,
      },
      { model: ZEROSHOT_BRIEF, prompt_style: "role", scored: 1, shadowed: 1 },
    ];
    mocks.compare.mockImplementation(
      async (o: { query: { active_model_id: string | null } }) => ({
        success: true,
        data:
          o.query.active_model_id === "m3"
            ? comparison({
                active_model: ZEROSHOT_BRIEF,
                scored: 3,
                active_models: two.slice(1),
              })
            : comparison({ active_models: two }),
      }),
    );
    mocks.disagreements.mockResolvedValue(
      page([
        disagreement(),
        disagreement({
          id: "s2",
          communication_id: "k4dddddd-0000-0000-0000-000000000000",
          active_model_version_id: "m3",
        }),
      ]),
    );
    renderComparison({ initialCampaignId: "c1" });

    const picker = await screen.findByLabelText("Deciding model");
    expect(
      within(picker)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual([
      "Every deciding model",
      "baseline 1.0 · 7 calls",
      "zeroshot 1.0 · 3 calls",
    ]);
    // With several deciding models, each disagreement names its own.
    const rows = await screen.findAllByTestId("disagreement-row");
    expect(
      within(rows[1]).getByTestId("disagreement-active"),
    ).toHaveTextContent("zeroshot 1.0");

    await userEvent.selectOptions(picker, "m3");
    await vi.waitFor(() =>
      expect(screen.getByTestId("comparison-scored-value")).toHaveTextContent(
        "3",
      ),
    );
    expect(lastCompareQuery()).toEqual(
      expect.objectContaining({ active_model_id: "m3" }),
    );
    expect(mocks.disagreements).toHaveBeenLastCalledWith(
      expect.objectContaining({
        query: expect.objectContaining({ active_model_id: "m3" }),
      }),
      expect.anything(),
    );
    // The choices come from the comparison against every model: they stay.
    expect(
      within(screen.getByLabelText("Deciding model")).getAllByRole("option"),
    ).toHaveLength(3);
    expect(screen.getAllByTestId("comparison-active-model")).toHaveLength(2);

    await userEvent.selectOptions(screen.getByLabelText("Deciding model"), "");
    await vi.waitFor(() =>
      expect(screen.getByTestId("comparison-scored-value")).toHaveTextContent(
        "10",
      ),
    );
  });

  it("shows the figures per scenario, and says no annotation tagged a style", async () => {
    renderComparison({ initialCampaignId: "c1" });

    const scenario = await screen.findByTestId("comparison-by-scenario-row");
    expect(scenario).toHaveTextContent("Clear interest");
    expect(scenario).toHaveTextContent("75% (3 of 4)");
    expect(scenario).toHaveTextContent("100% (n = 2)");
    expect(scenario).toHaveTextContent("50% (n = 2)");
    // Of the annotated calls of the scenario, one a guard decided.
    expect(within(scenario).getAllByRole("cell").at(-1)).toHaveTextContent("1");
    expect(screen.getByTestId("comparison-by-style")).toHaveTextContent(
      "No annotation tagged these calls with a writing style.",
    );
  });
});

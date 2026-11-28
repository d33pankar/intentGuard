import {
  type CampaignOut,
  campaignsListQueryKey,
  productsListQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

// Every product starts with a campaign called "Default".
const CAMPAIGN: CampaignOut = {
  id: "c1",
  product_id: "p1",
  product_name: "Gold Card",
  name: "Default",
  status: "active",
  window_policy: "per_communication",
  is_default: true,
  created_at: "2026-10-30T10:00:00Z",
  model_version: null,
};

const updateCampaign = vi.fn();
const fetchHistory = vi.fn();
const state = vi.hoisted(() => ({
  campaign: null as unknown,
  policies: [] as unknown[],
  modelsFail: false,
}));
// The real query-key helpers stay: the cache is seeded with the keys other screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    campaignsGetOptions: () => ({
      queryKey: ["campaign"],
      queryFn: async () => ({ data: state.campaign ?? CAMPAIGN }),
    }),
    campaignsUpdateMutation: () => ({
      mutationFn: (options: unknown) => updateCampaign(options),
    }),
    policiesListOptions: () => ({
      queryKey: ["policies"],
      queryFn: async () => ({ data: state.policies }),
    }),
    modelsListOptions: () => ({
      queryKey: ["models"],
      queryFn: async () => {
        if (state.modelsFail) {
          throw {
            success: false,
            error: { code: "rate_limited", title: "Too many requests" },
          };
        }
        return { data: [] };
      },
    }),
    // The campaign's shadow models (ADR-0032); the card is shadow-models-card.test's concern.
    shadowRulesListOptions: () => ({
      queryKey: ["shadow-rules"],
      queryFn: async () => ({ data: [] }),
    }),
    auditEventsListOptions: (
      options: Parameters<typeof actual.auditEventsListQueryKey>[0],
    ) => ({
      queryKey: actual.auditEventsListQueryKey(options),
      queryFn: () => fetchHistory(options?.query),
    }),
  };
});

import { CampaignDetail } from "./campaign-detail";

function newClient(): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
}

function wrap(children: ReactNode, client: QueryClient = newClient()) {
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

/** The product page's campaign table and the dashboard's campaign filter. */
const CAMPAIGN_LISTS = [
  campaignsListQueryKey({ query: { product_id: "p1" } }),
  campaignsListQueryKey({ query: {} }),
];
const PRODUCTS = productsListQueryKey({ query: { include_archived: false } });

/** A policy version naming `model`, or the default model, on `scoreKind` scores. */
function policy(
  version: number,
  model: CampaignOut["model_version"],
  scoreKind = "raw",
) {
  return {
    id: `p${version}`,
    campaign_id: "c1",
    version,
    threshold: 0.5,
    review_low: 0.4,
    review_high: 0.6,
    cost_false_stop: 1,
    cost_false_continue: 1,
    fusion: "average",
    config: {},
    note: "",
    created_by: null,
    created_at: "2026-11-22T10:00:00Z",
    model_version: model,
    score_kind: scoreKind,
    cost_review: 0,
    source_run_id: null as string | null,
    channel_weights: {} as Record<string, number>,
    expected_channels: [] as string[],
    within_channel: "latest",
    review_on_conflict: true,
  };
}

const TFIDF = {
  id: "m9",
  name: "demo-tfidf",
  version: "wts-train-1",
  kind: "linear",
};

describe("CampaignDetail", () => {
  beforeEach(() => {
    state.campaign = null;
    state.policies = [];
    state.modelsFail = false;
    updateCampaign.mockReset();
    fetchHistory.mockReset();
    fetchHistory.mockResolvedValue({
      success: true,
      data: {
        items: [
          {
            id: "e2",
            created_at: "2026-10-31T10:00:00Z",
            action: "campaign.updated",
            subject_type: "campaign",
            subject_id: "c1",
            subject_label: "Default",
            actor_kind: "member",
            actor_user_id: "user-1",
            actor_api_key_id: null,
            actor_display: "admin@lab.test",
            actor_role: "admin",
            changes: { status: { before: "active", after: "paused" } },
            context: {},
            request_id: "",
          },
        ],
        next_cursor: null,
      },
    });
  });

  it("shows the campaign's history to an audit.view holder", async () => {
    render(
      wrap(<CampaignDetail campaignId="c1" canManage={false} canViewAudit />),
    );

    const history = await screen.findByTestId("subject-history");
    expect(history).toHaveTextContent("campaign.updated");
    expect(history).toHaveTextContent("status: active → paused");
    expect(fetchHistory).toHaveBeenCalledWith(
      expect.objectContaining({ subject_type: "campaign", subject_id: "c1" }),
    );
  });

  it("never asks for the history without audit.view", async () => {
    render(
      wrap(
        <CampaignDetail
          campaignId="c1"
          canManage={false}
          canViewAudit={false}
        />,
      ),
    );

    expect(await screen.findByTestId("campaign-title")).toBeInTheDocument();
    expect(screen.queryByText("History")).toBeNull();
    expect(fetchHistory).not.toHaveBeenCalled();
  });

  it("shows the campaign's shadow models only to research.manage", async () => {
    const { unmount } = render(
      wrap(
        <CampaignDetail
          campaignId="c1"
          canManage={false}
          canViewAudit={false}
        />,
      ),
    );
    await screen.findByTestId("campaign-title");
    expect(screen.queryByTestId("shadow-models")).toBeNull();
    unmount();

    render(
      wrap(
        <CampaignDetail
          campaignId="c1"
          canManage={false}
          canViewAudit={false}
          canResearch
        />,
      ),
    );
    expect(await screen.findByTestId("shadow-rules-empty")).toHaveTextContent(
      "No model shadows this campaign.",
    );
  });

  it("titles the campaign with its product", async () => {
    render(
      wrap(
        <CampaignDetail
          campaignId="c1"
          canManage={false}
          canViewAudit={false}
        />,
      ),
    );
    const title = await screen.findByTestId("campaign-title");
    expect(title).toHaveTextContent(/^Gold Card · Default default$/);
  });

  it("names the model each policy version scores with, and the campaign's current one", async () => {
    state.campaign = { ...CAMPAIGN, model_version: TFIDF };
    state.policies = [policy(2, TFIDF), policy(1, null)];
    render(
      wrap(
        <CampaignDetail
          campaignId="c1"
          canManage={false}
          canViewAudit={false}
        />,
      ),
    );

    expect(await screen.findByTestId("campaign-model")).toHaveTextContent(
      "demo-tfidf wts-train-1",
    );
    const table = await screen.findByTestId("policies-table");
    const rows = within(table).getAllByRole("row");
    expect(
      within(rows[1]).getByRole("link", { name: "demo-tfidf wts-train-1" }),
    ).toHaveAttribute("href", "/models/m9");
    // No model named: the default model scores.
    expect(rows[2]).toHaveTextContent("Default");
  });

  it("says a windowed campaign's window, and how each version fuses its channels", async () => {
    state.campaign = {
      ...CAMPAIGN,
      is_default: false,
      window_policy: "monthly",
    };
    state.policies = [
      {
        ...policy(2, null),
        fusion: "weighted",
        channel_weights: { call: 2 },
        expected_channels: ["email"],
      },
      policy(1, null),
    ];
    render(
      wrap(<CampaignDetail campaignId="c1" canManage canViewAudit={false} />),
    );

    expect(await screen.findByTestId("campaign-window")).toHaveTextContent(
      "Monthly",
    );
    const described = screen.getByText(/calendar month of the event time/);
    expect(described).toHaveTextContent("it cannot change later");
    expect(described).toHaveTextContent(
      "An opt-out stops its own window and, in a monthly campaign, also the month it was received",
    );
    const cells = (await screen.findAllByTestId("policy-fusion")).map(
      (cell) => cell.textContent,
    );
    expect(cells).toEqual([
      "Weighted: call 2, email 1, chat 1, form 1 · expects email · newest per channel · conflicts to review",
      "Average · newest per channel · conflicts to review",
    ]);
    // The form says this campaign reads its fusion fields.
    expect(await screen.findByTestId("policy-fusion-scope")).toHaveTextContent(
      "This campaign decides once per window",
    );
  });

  it("shows a per-communication campaign's fusion as the version names it, a stored learned one as how it fuses", async () => {
    state.policies = [
      { ...policy(2, null), fusion: "learned" },
      policy(1, null),
    ];
    render(
      wrap(
        <CampaignDetail
          campaignId="c1"
          canManage={false}
          canViewAudit={false}
        />,
      ),
    );

    const cells = (await screen.findAllByTestId("policy-fusion")).map(
      (cell) => cell.textContent,
    );
    expect(cells).toEqual(["Learned (fuses as average)", "Average"]);
  });

  it("says which score each policy version reads", async () => {
    state.campaign = { ...CAMPAIGN, model_version: TFIDF };
    state.policies = [policy(2, TFIDF, "calibrated"), policy(1, null)];
    render(
      wrap(
        <CampaignDetail
          campaignId="c1"
          canManage={false}
          canViewAudit={false}
        />,
      ),
    );

    const table = await screen.findByTestId("policies-table");
    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((h) => h.textContent),
    ).toContain("Score");
    expect(
      within(table)
        .getAllByTestId("policy-score-kind")
        .map((cell) => cell.textContent),
    ).toEqual(["Calibrated", "Raw"]);
  });

  it("links each policy version to the run its numbers came from, for research members", async () => {
    state.campaign = { ...CAMPAIGN, model_version: TFIDF };
    state.policies = [
      {
        ...policy(2, TFIDF),
        cost_review: 0.1,
        source_run_id: "6f1c2d3e-0000-4000-8000-000000000001",
      },
      policy(1, null),
    ];
    const { unmount } = render(
      wrap(
        <CampaignDetail
          campaignId="c1"
          canManage={false}
          canViewAudit={false}
          canResearch
        />,
      ),
    );

    const table = await screen.findByTestId("policies-table");
    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((h) => h.textContent),
    ).toEqual(
      expect.arrayContaining(["Source", "Costs (stop / continue / review)"]),
    );
    const sources = within(table).getAllByTestId("policy-source-run");
    expect(
      within(sources[0]).getByRole("link", { name: "Run 6f1c2d3e" }),
    ).toHaveAttribute(
      "href",
      "/experiments/runs/6f1c2d3e-0000-4000-8000-000000000001",
    );
    expect(sources[1]).toHaveTextContent("By hand");
    expect(within(table).getAllByRole("row")[1]).toHaveTextContent(
      "1 / 1 / 0.1",
    );
    unmount();

    // Without research access the run is named, not linked: its page is closed to them.
    render(
      wrap(
        <CampaignDetail
          campaignId="c1"
          canManage={false}
          canViewAudit={false}
        />,
      ),
    );
    const named = (await screen.findAllByTestId("policy-source-run"))[0];
    expect(named).toHaveTextContent("Run 6f1c2d3e");
    expect(within(named).queryByRole("link")).toBeNull();
  });

  it("says a campaign whose policy names no model scores with the default", async () => {
    render(
      wrap(
        <CampaignDetail
          campaignId="c1"
          canManage={false}
          canViewAudit={false}
        />,
      ),
    );

    expect(await screen.findByTestId("campaign-model")).toHaveTextContent(
      "default",
    );
  });

  it("still offers the policy form when the models cannot be read, saying the choices are partial", async () => {
    state.modelsFail = true;
    render(
      wrap(<CampaignDetail campaignId="c1" canManage canViewAudit={false} />),
    );

    expect(await screen.findByTestId("policy-models-error")).toHaveTextContent(
      "The models could not be read (Too many requests)",
    );
    expect(screen.getByTestId("policy-form")).toBeInTheDocument();
  });

  it("marks every campaign list stale after a status change", async () => {
    updateCampaign.mockResolvedValue({
      success: true,
      data: { ...CAMPAIGN, status: "paused" },
    });
    const client = newClient();
    for (const key of [...CAMPAIGN_LISTS, PRODUCTS]) {
      client.setQueryData(key, { data: [] });
    }
    const user = userEvent.setup();
    render(
      wrap(
        <CampaignDetail campaignId="c1" canManage canViewAudit={false} />,
        client,
      ),
    );

    await user.selectOptions(await screen.findByLabelText(/status/i), "paused");

    await vi.waitFor(() =>
      expect(updateCampaign).toHaveBeenCalledWith(
        expect.objectContaining({
          path: { campaign_id: "c1" },
          body: { status: "paused" },
        }),
      ),
    );
    await vi.waitFor(() => {
      for (const key of CAMPAIGN_LISTS) {
        expect(client.getQueryState(key)?.isInvalidated).toBe(true);
      }
    });
    expect(client.getQueryState(PRODUCTS)?.isInvalidated).toBe(false);
  });
});

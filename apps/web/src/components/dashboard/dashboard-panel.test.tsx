import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

const exporter = vi.hoisted(() => ({ downloadExport: vi.fn() }));
// The menu's own tests cover the SDK call; here, what the panel asks it for.
vi.mock("@/lib/exports", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/exports")>()),
  downloadExport: exporter.downloadExport,
}));

vi.mock("@intentguard/api-client", () => ({
  campaignsListOptions: () => ({
    queryKey: ["campaigns"],
    // every product starts with a campaign called "Default"
    queryFn: async () => ({
      data: [
        {
          id: "c1",
          name: "Default",
          product_id: "p1",
          product_name: "Gold Card",
        },
        {
          id: "c2",
          name: "Q4 push",
          product_id: "p1",
          product_name: "Gold Card",
        },
        {
          id: "c3",
          name: "Default",
          product_id: "p2",
          product_name: "Platinum Card",
        },
      ],
    }),
  }),
  dashboardSummaryOptions: () => ({
    queryKey: ["summary"],
    queryFn: async () => ({
      data: {
        customers_decided: 3,
        interested: 1,
        not_interested: 1,
        needs_review: 1,
        average_score: 0.5,
        opt_outs: 1,
        communications_total: 4,
        communications_pending: 1,
        communications_scored: 3,
        communications_failed: 0,
        // customer-campaign pairs without a decision (ADR-0021)
        awaiting_decision: 2,
        contacted: 4,
        not_contacted: 5,
      },
    }),
  }),
  dashboardActivityOptions: () => ({
    queryKey: ["activity"],
    queryFn: async () => ({
      data: [
        { day: "2026-10-29", communications: 0, average_score: null },
        { day: "2026-10-30", communications: 4, average_score: 0.52 },
      ],
    }),
  }),
  dashboardScoreDistributionOptions: () => ({
    queryKey: ["distribution"],
    queryFn: async () => ({
      data: [
        { low: 0, high: 0.2, count: 1 },
        { low: 0.2, high: 0.4, count: 0 },
        { low: 0.4, high: 0.6, count: 1 },
        { low: 0.6, high: 0.8, count: 0 },
        { low: 0.8, high: 1, count: 1 },
      ],
    }),
  }),
  dashboardResultsInfiniteOptions: () => ({
    queryKey: ["results"],
    queryFn: async () => ({
      data: {
        items: [
          {
            id: "d1",
            customer: { id: "u1", mid: "MID-000001", full_name: "Asha" },
            campaign_id: "c1",
            campaign: {
              id: "c1",
              name: "Default",
              product_id: "p1",
              product_name: "Axis Bank ACE Credit Card",
            },
            window_id: "default",
            version: 2,
            status: "DECIDED",
            engine_resolution: "Interested",
            to_stop: false,
            aggregate_score: 0.81,
            policy_version: 1,
            reason: "x",
            source: "engine",
            author_display: "Engine",
            supersedes_id: null,
            window_start: null,
            window_end: null,
            communication_id: "k1",
            created_at: "2026-10-30T10:00:00Z",
          },
          // A monthly campaign's pair: its newest window, fused (ADR-0035).
          {
            id: "d9",
            customer: { id: "u2", mid: "MID-000002", full_name: "Ravi" },
            campaign_id: "c2",
            campaign: {
              id: "c2",
              name: "Monthly",
              product_id: "p1",
              product_name: "Axis Bank ACE Credit Card",
            },
            window_id: "2026-10",
            version: 2,
            status: "DECIDED",
            engine_resolution: "Interested",
            to_stop: false,
            aggregate_score: 0.74,
            policy_version: 1,
            reason: "average of call+email",
            source: "engine",
            author_display: "Engine",
            supersedes_id: "d8",
            window_start: "2026-10-01T00:00:00Z",
            window_end: "2026-11-01T00:00:00Z",
            communication_id: "k9",
            created_at: "2026-10-30T11:00:00Z",
          },
        ],
        next_cursor: null,
      },
    }),
  }),
}));

import { barHeight, DashboardPanel } from "./dashboard-panel";

function wrap(children: ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

const CHART_CARDS = ["Activity", "Score distribution"];

/** The loading placeholder inside the card with this title, or null. */
function cardSkeleton(title: string): Element | null {
  const card = screen.getByText(title).closest('[data-slot="card"]');
  if (!card) {
    throw new Error(`no card titled "${title}"`);
  }
  return card.querySelector('[data-slot="skeleton"]');
}

describe("DashboardPanel", () => {
  it("scales bars and never below a visible minimum", () => {
    expect(barHeight(0, 10)).toBe(0);
    expect(barHeight(10, 10)).toBe(100);
    expect(barHeight(1, 1000)).toBe(4);
    expect(barHeight(3, 0)).toBe(0);
  });

  it("shows the KPIs and the current decisions", async () => {
    render(wrap(<DashboardPanel orgName="Acme" canExport={false} />));
    // the cards render a placeholder until the summary query resolves
    await vi.waitFor(() =>
      expect(screen.getByTestId("kpi-interested")).toHaveTextContent("1"),
    );
    expect(screen.getByTestId("kpi-review")).toHaveTextContent("1");
    expect(screen.getByTestId("kpi-opt-outs")).toHaveTextContent("1");
    expect(screen.getByTestId("kpi-communications")).toHaveTextContent(
      "3 scored · 1 queued",
    );
    const table = await screen.findByTestId("results-table");
    expect(table).toHaveTextContent("Asha");
    // several products each have a "Default" campaign: rows name the product too
    expect(table).toHaveTextContent("Axis Bank ACE Credit Card · Default");
    expect(table).toHaveTextContent("Interested — continue");
    expect(table).toHaveTextContent("v2");
    expect(
      (await screen.findByTestId("score-histogram")).querySelectorAll("li"),
    ).toHaveLength(5);
  });

  it("shows a windowed pair's version with its window and its score as fused", async () => {
    render(wrap(<DashboardPanel orgName="Acme" canExport={false} />));

    const [plain, fused] = await screen.findAllByTestId("result-version");
    expect(plain).toHaveTextContent(/^v2$/);
    expect(fused).toHaveTextContent("v2 · October 2026");
    const [plainScore, fusedScore] = screen.getAllByTestId("result-score");
    expect(plainScore).toHaveTextContent(/^0\.81$/);
    expect(fusedScore).toHaveTextContent("0.74 fused");
  });

  it("counts the pairs owed a decision and those never reached beside the decisions", async () => {
    render(wrap(<DashboardPanel orgName="Acme" canExport={false} />));
    expect(screen.getByTestId("kpi-awaiting-decision")).toHaveTextContent("…");
    expect(screen.getByTestId("kpi-not-contacted")).toHaveTextContent("…");

    await vi.waitFor(() =>
      expect(screen.getByTestId("kpi-awaiting-decision")).toHaveTextContent(
        "2",
      ),
    );
    expect(screen.getByTestId("kpi-not-contacted")).toHaveTextContent("5");
    // Each tile names what it counts, after the three decision tiles.
    const labels = screen
      .getAllByText(
        /^(Interested|Not interested|Needs review|Awaiting decision|Not contacted|Opt-outs)$/,
      )
      .map((label) => label.textContent);
    expect(labels).toEqual([
      "Interested",
      "Not interested",
      "Needs review",
      "Awaiting decision",
      "Not contacted",
      "Opt-outs",
    ]);
  });

  it("draws one bar per day and per band, sized against the tallest", async () => {
    render(wrap(<DashboardPanel orgName="Acme" canExport={false} />));
    const heights = (chart: HTMLElement) =>
      within(chart)
        .getAllByTestId("chart-bar")
        .map((bar) => bar.style.height);

    const activity = await screen.findByTestId("activity-chart");
    expect(heights(activity)).toEqual(["0%", "100%"]);
    expect(
      within(activity).getByTitle(
        "2026-10-30: 4 communications, average score 0.52",
      ),
    ).toBeInTheDocument();

    const histogram = await screen.findByTestId("score-histogram");
    expect(heights(histogram)).toEqual(["100%", "0%", "100%", "0%", "100%"]);
    // every band keeps its count and its range label, empty bands included
    expect(within(histogram).getAllByText("1")).toHaveLength(3);
    expect(within(histogram).getAllByText("0")).toHaveLength(2);
    for (const range of ["0–0.2", "0.2–0.4", "0.4–0.6", "0.6–0.8", "0.8–1"]) {
      expect(within(histogram).getByText(range)).toBeInTheDocument();
    }
  });

  it("names each campaign in the filter with its product", async () => {
    render(wrap(<DashboardPanel orgName="Acme" canExport={false} />));
    const filter = screen.getByRole("combobox", { name: /campaign/i });
    await within(filter).findByRole("option", {
      name: "Platinum Card · Default",
    });
    expect(
      within(filter)
        .getAllByRole("option")
        .map((option) => [option.getAttribute("value"), option.textContent]),
    ).toEqual([
      ["", "All campaigns"],
      ["c1", "Gold Card · Default"],
      ["c2", "Gold Card · Q4 push"],
      ["c3", "Platinum Card · Default"],
    ]);
  });

  it("offers data.export holders the decisions of the chosen campaign: the table's current ones, or every version", async () => {
    exporter.downloadExport.mockResolvedValue(undefined);
    const user = userEvent.setup();
    render(wrap(<DashboardPanel orgName="Acme" canExport={true} />));
    await screen.findByTestId("results-table");
    const filter = screen.getByRole("combobox", { name: /campaign/i });
    await within(filter).findByRole("option", { name: "Gold Card · Q4 push" });
    await user.selectOptions(filter, "c2");

    // The menu sits on the results table it exports.
    const results = screen.getByText("Results").closest('[data-slot="card"]');
    const trigger = within(results as HTMLElement).getByRole("button", {
      name: "Export",
    });
    await user.click(trigger);
    let menu = await screen.findByRole("menu");
    expect(menu).toHaveAccessibleDescription(/selected campaign/);
    await user.click(
      within(
        within(menu).getByRole("group", { name: "Current decisions" }),
      ).getByRole("menuitem", { name: "CSV" }),
    );
    await vi.waitFor(() =>
      expect(exporter.downloadExport).toHaveBeenCalledOnce(),
    );
    // "Exporting…" until the first download settles.
    await user.click(await screen.findByRole("button", { name: "Export" }));
    menu = await screen.findByRole("menu");
    await user.click(
      within(
        within(menu).getByRole("group", { name: "All versions" }),
      ).getByRole("menuitem", { name: "JSONL" }),
    );

    await vi.waitFor(() =>
      expect(exporter.downloadExport).toHaveBeenCalledTimes(2),
    );
    expect(exporter.downloadExport.mock.calls).toEqual([
      ["decisions", { campaign_id: "c2", current_only: true }, "csv"],
      ["decisions", { campaign_id: "c2", current_only: false }, "jsonl"],
    ]);
  });

  it("shows no export to a member without data.export", async () => {
    render(wrap(<DashboardPanel orgName="Acme" canExport={false} />));

    await screen.findByTestId("results-table");
    expect(screen.queryByRole("button", { name: "Export" })).toBeNull();
  });

  it("holds the chart space with a placeholder until the data arrives", async () => {
    render(wrap(<DashboardPanel orgName="Acme" canExport={false} />));
    for (const title of CHART_CARDS) {
      expect(cardSkeleton(title), `${title} placeholder`).not.toBeNull();
    }
    expect(screen.queryByTestId("activity-chart")).not.toBeInTheDocument();
    expect(screen.queryByTestId("score-histogram")).not.toBeInTheDocument();

    expect(await screen.findByTestId("activity-chart")).toBeInTheDocument();
    expect(await screen.findByTestId("score-histogram")).toBeInTheDocument();
    for (const title of CHART_CARDS) {
      expect(cardSkeleton(title), `${title} placeholder`).toBeNull();
    }
  });
});

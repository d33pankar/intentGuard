import type { CustomerStatusOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { formatDate } from "@/lib/format";
import { statusRow } from "@/test/status";

const fetchStatuses = vi.fn();
const exporter = vi.hoisted(() => ({ downloadExport: vi.fn() }));
// The real key helpers stay: each choice of filters is its own cached list.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    customerStatusListInfiniteOptions: (
      options: Parameters<typeof actual.customerStatusListInfiniteQueryKey>[0],
    ) => ({
      queryKey: actual.customerStatusListInfiniteQueryKey(options),
      queryFn: ({ pageParam }: { pageParam: unknown }) =>
        fetchStatuses(options?.query, pageParam),
    }),
    campaignsListOptions: (
      options: Parameters<typeof actual.campaignsListQueryKey>[0],
    ) => ({
      queryKey: actual.campaignsListQueryKey(options),
      // Every product starts with a campaign called "Default".
      queryFn: async () => ({
        success: true,
        data: [
          {
            id: "c1",
            name: "Default",
            product_id: "p1",
            product_name: "Gold Card",
          },
          {
            id: "c2",
            name: "Default",
            product_id: "p2",
            product_name: "Platinum Card",
          },
        ],
      }),
    }),
  };
});

// The menu's own tests cover the SDK call; here, what the panel asks it for.
vi.mock("@/lib/exports", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/exports")>()),
  downloadExport: exporter.downloadExport,
}));

import { StatusPanel } from "./status-panel";

/** The query the unfiltered list asks for, and the first page's parameter. */
const UNFILTERED = { status: null, campaign_id: null, limit: 50 };
const FIRST_PAGE = { query: {} };

/** Reached once in four tries, then a call the engine decided Interested. */
const DECIDED = statusRow({
  id: "s1",
  status: "interested",
  resolution: "Interested",
  attempts_total: 4,
  attempts_successful: 1,
  attempts_failed: 3,
  first_contacted_at: "2026-10-31T09:00:00Z",
  last_contacted_at: "2026-10-31T09:00:00Z",
  last_attempt_at: "2026-10-31T09:30:00Z",
  last_outcome: "busy",
  communications_total: 1,
  decision_id: "d1",
  decision_version: 2,
  decision_status: "DECIDED",
  decision_source: "review",
  engine_resolution: "Interested",
  to_stop: false,
  aggregate_score: 0.81,
  decided_at: "2026-10-31T10:00:00Z",
});
/** Two tries that never connected, and no call: not contacted, and no decision. */
const TRIED = statusRow({
  id: "s2",
  status: "not_contacted",
  resolution: "Not contacted",
  customer: {
    id: "u2",
    mid: "MID-000008",
    full_name: "",
    merged_into_mid: null,
  },
  campaign: {
    id: "c2",
    name: "Default",
    product_id: "p2",
    product_name: "Platinum Card",
  },
  attempts_total: 2,
  attempts_failed: 2,
  last_attempt_at: "2026-10-31T08:30:00Z",
  last_outcome: "no_answer",
});

function page(items: CustomerStatusOut[], nextCursor: string | null = null) {
  return { success: true, data: { items, next_cursor: nextCursor } };
}

function renderPanel({ canExport = false } = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <StatusPanel canExport={canExport} />
    </QueryClientProvider>,
  );
}

/**
 * Opens the Export menu and chooses `format`; returns the menu's caption. The
 * button is awaited: it reads "Exporting…" until the previous export settles.
 */
async function exportAs(
  user: ReturnType<typeof userEvent.setup>,
  format: "CSV" | "JSONL",
): Promise<string> {
  await user.click(await screen.findByRole("button", { name: "Export" }));
  const menu = await screen.findByRole("menu");
  const caption = menu.getAttribute("aria-describedby");
  const text = caption
    ? (document.getElementById(caption)?.textContent ?? "")
    : "";
  await user.click(within(menu).getByRole("menuitem", { name: format }));
  return text;
}

/** The table's rows, newest activity first. */
async function rows(): Promise<HTMLElement[]> {
  const table = await screen.findByTestId("status-table");
  const body = within(table).getAllByRole("rowgroup")[1];
  return within(body).getAllByRole("row");
}

function cells(row: HTMLElement): (string | null)[] {
  return within(row)
    .getAllByRole("cell")
    .map((cell) => cell.textContent);
}

function options(select: HTMLElement): (string | null)[][] {
  return within(select)
    .getAllByRole("option")
    .map((option) => [option.getAttribute("value"), option.textContent]);
}

describe("StatusPanel", () => {
  beforeEach(() => {
    fetchStatuses.mockReset();
    exporter.downloadExport.mockReset();
  });

  it("lists each pair: whom, which campaign, its status, attempts, last contact and decision", async () => {
    fetchStatuses.mockResolvedValue(page([DECIDED, TRIED]));
    renderPanel();

    const [decided, tried] = await rows();
    expect(fetchStatuses).toHaveBeenCalledWith(UNFILTERED, FIRST_PAGE);
    expect(cells(decided)).toEqual([
      "AshaMID-000007",
      "Gold Card · Default",
      "Interested",
      "1 / 3",
      formatDate("2026-10-31T09:00:00Z"),
      "Interested",
    ]);
    expect(cells(tried)).toEqual([
      "—MID-000008",
      "Platinum Card · Default",
      "Not contacted",
      "0 / 2",
      "—",
      "—",
    ]);
    // The MID opens the customer; the decision opens on its review page.
    expect(
      within(decided).getByRole("link", { name: "MID-000007" }),
    ).toHaveAttribute("href", "/customers/MID-000007");
    expect(within(decided).getByTestId("status-decision-link")).toHaveAttribute(
      "href",
      "/review/decisions/d1",
    );
    expect(within(tried).queryByTestId("status-decision-link")).toBeNull();
    // Hovered, the attempts say which number is which.
    expect(within(decided).getByTitle("1 successful · 3 failed")).toBeVisible();
  });

  it("marks each row's pill with its status", async () => {
    fetchStatuses.mockResolvedValue(page([DECIDED, TRIED]));
    renderPanel();
    const [decided, tried] = await rows();

    expect(within(decided).getByTestId("status-pill")).toHaveAttribute(
      "data-status",
      "interested",
    );
    expect(within(tried).getByTestId("status-pill")).toHaveAttribute(
      "data-status",
      "not_contacted",
    );
  });

  it("offers every status by name, and each campaign with its product", async () => {
    fetchStatuses.mockResolvedValue(page([DECIDED]));
    renderPanel();
    const campaign = screen.getByLabelText(/^campaign/i);
    await within(campaign).findByRole("option", {
      name: "Platinum Card · Default",
    });

    expect(options(screen.getByLabelText(/^status/i))).toEqual([
      ["", "Any status"],
      ["needs_review", "Needs review"],
      ["interested", "Interested"],
      ["not_interested", "Not interested"],
      ["awaiting_decision", "Awaiting decision"],
      ["contacted", "Contacted"],
      ["not_contacted", "Not contacted"],
    ]);
    expect(options(campaign)).toEqual([
      ["", "All campaigns"],
      ["c1", "Gold Card · Default"],
      ["c2", "Platinum Card · Default"],
    ]);
  });

  it("asks again for the chosen status and campaign", async () => {
    fetchStatuses.mockResolvedValue(page([TRIED]));
    const user = userEvent.setup();
    renderPanel();
    await rows();

    await user.selectOptions(
      screen.getByLabelText(/^status/i),
      "not_contacted",
    );
    await vi.waitFor(() =>
      expect(fetchStatuses).toHaveBeenLastCalledWith(
        { ...UNFILTERED, status: "not_contacted" },
        FIRST_PAGE,
      ),
    );

    const campaign = screen.getByLabelText(/^campaign/i);
    await within(campaign).findByRole("option", {
      name: "Platinum Card · Default",
    });
    await user.selectOptions(campaign, "c2");
    await vi.waitFor(() =>
      expect(fetchStatuses).toHaveBeenLastCalledWith(
        { status: "not_contacted", campaign_id: "c2", limit: 50 },
        FIRST_PAGE,
      ),
    );

    // Back to any status: the filter is dropped, not sent empty.
    await user.selectOptions(screen.getByLabelText(/^status/i), "");
    await vi.waitFor(() =>
      expect(fetchStatuses).toHaveBeenLastCalledWith(
        { ...UNFILTERED, campaign_id: "c2" },
        FIRST_PAGE,
      ),
    );
  });

  it("loads the next page from the cursor and appends it", async () => {
    fetchStatuses
      .mockResolvedValueOnce(page([DECIDED], "cursor-2"))
      .mockResolvedValueOnce(page([TRIED]));
    const user = userEvent.setup();
    renderPanel();
    expect(await rows()).toHaveLength(1);

    await user.click(screen.getByRole("button", { name: "Load more" }));

    expect(await screen.findByText("MID-000008")).toBeInTheDocument();
    expect(fetchStatuses).toHaveBeenLastCalledWith(UNFILTERED, "cursor-2");
    expect(await rows()).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("says when nothing is recorded yet, and when nobody matches the filters", async () => {
    fetchStatuses.mockResolvedValue(page([]));
    const user = userEvent.setup();
    renderPanel();

    expect(
      await screen.findByText("No contact attempts or calls yet."),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("status-table")).toBeNull();

    await user.selectOptions(screen.getByLabelText(/^status/i), "contacted");

    expect(
      await screen.findByText("No customer matches these filters."),
    ).toBeInTheDocument();
  });

  it("offers data.export holders the listed rows as a file, with the panel's filters", async () => {
    fetchStatuses.mockResolvedValue(page([TRIED]));
    exporter.downloadExport.mockResolvedValue(undefined);
    const user = userEvent.setup();
    renderPanel({ canExport: true });
    await rows();

    // Unfiltered: every row, and no filter sent.
    const caption = await exportAs(user, "JSONL");
    await vi.waitFor(() =>
      expect(exporter.downloadExport).toHaveBeenLastCalledWith(
        "customer-status",
        { status: null, campaign_id: null },
        "jsonl",
      ),
    );
    // The file holds names: the menu says so.
    expect(caption).toMatch(/MID and name/);

    await user.selectOptions(
      screen.getByLabelText(/^status/i),
      "not_contacted",
    );
    const campaign = screen.getByLabelText(/^campaign/i);
    await within(campaign).findByRole("option", {
      name: "Platinum Card · Default",
    });
    await user.selectOptions(campaign, "c2");
    await exportAs(user, "CSV");

    await vi.waitFor(() =>
      expect(exporter.downloadExport).toHaveBeenLastCalledWith(
        "customer-status",
        { status: "not_contacted", campaign_id: "c2" },
        "csv",
      ),
    );
    expect(exporter.downloadExport).toHaveBeenCalledTimes(2);
  });

  it("shows no export to a member without data.export", async () => {
    fetchStatuses.mockResolvedValue(page([DECIDED]));
    renderPanel({ canExport: false });

    await rows();
    expect(screen.queryByRole("button", { name: "Export" })).toBeNull();
  });

  it("shows the API's problem when the list cannot be read", async () => {
    fetchStatuses.mockRejectedValue({
      success: false,
      error: {
        code: "rate_limited",
        title: "Too many requests",
        detail: "Too many requests; try again in a minute.",
      },
    });
    renderPanel();

    expect(
      await screen.findByText("Too many requests; try again in a minute."),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("status-table")).toBeNull();
  });
});

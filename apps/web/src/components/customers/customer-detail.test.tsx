import {
  type CampaignContactMetricsOut,
  type ContactAttemptOut,
  type CustomerOut,
  type CustomerStatusOut,
  communicationsGetQueryKey,
  communicationsListInfiniteQueryKey,
  contactAttemptsListInfiniteQueryKey,
  contactAttemptsSummaryQueryKey,
  customerStatusListInfiniteQueryKey,
  customerStatusSummaryQueryKey,
  customersListInfiniteQueryKey,
  dashboardResultsInfiniteQueryKey,
  dashboardSummaryQueryKey,
  decisionsListQueryKey,
  productsListQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { formatDate } from "@/lib/format";
import { statusRow } from "@/test/status";

const CUSTOMER: CustomerOut = {
  id: "u1",
  mid: "MID-000007",
  full_name: "Asha",
  address: "",
  attributes: {},
  identifiers: [
    {
      kind: "phone",
      value: "+91 98765 43210",
      normalized: "+919876543210",
      position: 1,
    },
  ],
  merged_into_mid: null,
  merged_mids: [],
  created_at: "2026-10-30T10:00:00Z",
};

const fetchCustomer = vi.fn();
const updateCustomer = vi.fn();
const addIdentifier = vi.fn();
const fetchHistory = vi.fn();
const fetchContactSummary = vi.fn();
const fetchRecentAttempts = vi.fn();
const fetchStatuses = vi.fn();
// The real query-key helpers stay: the cache is seeded with the keys other screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    customersGetOptions: (
      options: Parameters<typeof actual.customersGetQueryKey>[0],
    ) => ({
      queryKey: actual.customersGetQueryKey(options),
      queryFn: () => fetchCustomer(),
    }),
    customersUpdateMutation: () => ({
      mutationFn: (options: unknown) => updateCustomer(options),
    }),
    customersAddIdentifierMutation: () => ({
      mutationFn: (options: unknown) => addIdentifier(options),
    }),
    auditEventsListOptions: (
      options: Parameters<typeof actual.auditEventsListQueryKey>[0],
    ) => ({
      queryKey: actual.auditEventsListQueryKey(options),
      queryFn: () => fetchHistory(options?.query),
    }),
    contactAttemptsSummaryOptions: (
      options: Parameters<typeof actual.contactAttemptsSummaryQueryKey>[0],
    ) => ({
      queryKey: actual.contactAttemptsSummaryQueryKey(options),
      queryFn: () => fetchContactSummary(options.query),
    }),
    contactAttemptsListOptions: (
      options: Parameters<typeof actual.contactAttemptsListQueryKey>[0],
    ) => ({
      queryKey: actual.contactAttemptsListQueryKey(options),
      queryFn: () => fetchRecentAttempts(options?.query),
    }),
    customerStatusListOptions: (
      options: Parameters<typeof actual.customerStatusListQueryKey>[0],
    ) => ({
      queryKey: actual.customerStatusListQueryKey(options),
      queryFn: () => fetchStatuses(options?.query),
    }),
  };
});

import { CustomerDetail } from "./customer-detail";

/** Lists and rows on other screens that show this customer. */
const CUSTOMER_LISTS = [
  customersListInfiniteQueryKey({ query: { q: null, limit: 50 } }),
  customersListInfiniteQueryKey({ query: { q: "asha", limit: 50 } }),
];
const NAME_ELSEWHERE = [
  communicationsListInfiniteQueryKey({
    query: { status: null, customer: null, limit: 50 },
  }),
  communicationsGetQueryKey({ path: { communication_id: "k1" } }),
  decisionsListQueryKey({ query: {} }),
  dashboardResultsInfiniteQueryKey({ query: { limit: 50 } }),
  // The contacts page names each attempt's customer.
  contactAttemptsListInfiniteQueryKey({
    query: { outcome: null, channel: null, customer: null, limit: 50 },
  }),
  // So does the status page.
  customerStatusListInfiniteQueryKey({
    query: { status: null, campaign_id: null, limit: 50 },
  }),
];
/** Unaffected by any customer write. */
const UNRELATED = [
  productsListQueryKey({ query: { include_archived: false } }),
  dashboardSummaryQueryKey({ query: {} }),
  // Contact metrics count attempts; no name or identifier moves them.
  contactAttemptsSummaryQueryKey({ query: { customer: "MID-000001" } }),
  // Nor do the counts per status.
  customerStatusSummaryQueryKey({ query: {} }),
];

const GOLD_CARD = {
  id: "c1",
  name: "Default",
  product_id: "p1",
  product_name: "Gold Card",
};

/** Four attempts in one campaign: a connected one among three failed. */
const GOLD_CARD_HISTORY: CampaignContactMetricsOut = {
  campaign: GOLD_CARD,
  attempts_total: 4,
  attempts_successful: 1,
  attempts_failed: 3,
  first_contacted_at: "2026-10-31T09:00:00Z",
  last_contacted_at: "2026-10-31T09:00:00Z",
  last_attempt_at: "2026-10-31T09:30:00Z",
  last_outcome: "busy",
};

function attempt(
  id: string,
  outcome: string,
  occurred_at: string,
  mid = "MID-000007",
): ContactAttemptOut {
  return {
    id,
    event_id: `crm-${id}`,
    customer: { id: `u-${mid}`, mid, full_name: "Asha", merged_into_mid: null },
    campaign: GOLD_CARD,
    channel: "call",
    outcome,
    successful: outcome === "connected",
    occurred_at,
    duration_seconds: null,
    agent_ref: "",
    source: "import",
    import_id: "i1",
    created_at: occurred_at,
  };
}

/** Reached once in four tries, then a call the engine decided Interested. */
const GOLD_CARD_STATUS = statusRow({
  id: "s1",
  status: "interested",
  campaign: GOLD_CARD,
  resolution: "Interested",
  attempts_total: 4,
  attempts_successful: 1,
  attempts_failed: 3,
  first_contacted_at: "2026-10-31T09:00:00Z",
  last_contacted_at: "2026-10-31T09:00:00Z",
  communications_total: 1,
  decision_id: "d9",
  decision_version: 1,
  decision_status: "DECIDED",
  decision_source: "engine",
  engine_resolution: "Interested",
  to_stop: false,
});
/** Tried twice in another campaign, never reached, never scored. */
const PLATINUM_STATUS = statusRow({
  id: "s2",
  status: "not_contacted",
  campaign: {
    id: "c2",
    name: "Default",
    product_id: "p2",
    product_name: "Platinum Card",
  },
  resolution: "Not contacted",
  attempts_total: 2,
  attempts_failed: 2,
});

function statusPage(items: CustomerStatusOut[]) {
  return { success: true, data: { items, next_cursor: null } };
}

function contactSummary(campaigns: CampaignContactMetricsOut[]) {
  return { success: true, data: { customer_mid: "MID-000007", campaigns } };
}

function attemptsPage(items: ContactAttemptOut[]) {
  return { success: true, data: { items, next_cursor: null } };
}

function renderDetail({ canViewAudit = false } = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  for (const key of [...CUSTOMER_LISTS, ...NAME_ELSEWHERE, ...UNRELATED]) {
    client.setQueryData(key, { data: null });
  }
  render(
    <QueryClientProvider client={client}>
      <CustomerDetail mid="MID-000007" canIngest canViewAudit={canViewAudit} />
    </QueryClientProvider>,
  );
  return client;
}

/** The customer's history: a rename, which the trail records without values. */
const RENAMED = {
  id: "e2",
  created_at: "2026-10-31T10:00:00Z",
  action: "customer.updated",
  subject_type: "customer",
  subject_id: "u1",
  subject_label: "MID-000007",
  actor_kind: "member",
  actor_user_id: "user-1",
  actor_api_key_id: null,
  actor_display: "analyst@lab.test",
  actor_role: "analyst",
  changes: { full_name: { changed: true } },
  context: {},
  request_id: "",
};

function invalidated(client: QueryClient, key: readonly unknown[]) {
  return client.getQueryState(key)?.isInvalidated;
}

describe("CustomerDetail", () => {
  beforeEach(() => {
    fetchCustomer.mockReset();
    fetchCustomer.mockResolvedValue({ success: true, data: CUSTOMER });
    updateCustomer.mockReset();
    addIdentifier.mockReset();
    fetchHistory.mockReset();
    fetchHistory.mockResolvedValue({
      success: true,
      data: { items: [RENAMED], next_cursor: null },
    });
    fetchContactSummary.mockReset();
    fetchContactSummary.mockResolvedValue(contactSummary([]));
    fetchRecentAttempts.mockReset();
    fetchRecentAttempts.mockResolvedValue(attemptsPage([]));
    fetchStatuses.mockReset();
    fetchStatuses.mockResolvedValue(statusPage([]));
  });

  it("shows where the customer stands in each campaign, above the contact history", async () => {
    fetchStatuses.mockResolvedValue(
      statusPage([GOLD_CARD_STATUS, PLATINUM_STATUS]),
    );
    renderDetail();

    const table = await screen.findByTestId("campaign-status-table");
    // The rows cover the customer's merge group, asked for by its MID.
    expect(fetchStatuses).toHaveBeenCalledWith({
      customer: "MID-000007",
      limit: 50,
    });
    const body = within(table).getAllByRole("rowgroup")[1];
    const [gold, platinum] = within(body).getAllByRole("row");
    const cellsOf = (row: HTMLElement) =>
      within(row)
        .getAllByRole("cell")
        .map((cell) => cell.textContent);
    // The customer's own page leaves the customer column out.
    expect(cellsOf(gold)).toEqual([
      "Gold Card · Default",
      "Interested",
      "1 / 3",
      formatDate("2026-10-31T09:00:00Z"),
      "Interested",
    ]);
    expect(cellsOf(platinum)).toEqual([
      "Platinum Card · Default",
      "Not contacted",
      "0 / 2",
      "—",
      "—",
    ]);
    expect(within(gold).getByTestId("status-pill")).toHaveAttribute(
      "data-status",
      "interested",
    );
    expect(within(platinum).getByTestId("status-pill")).toHaveAttribute(
      "data-status",
      "not_contacted",
    );
    expect(within(gold).getByTestId("status-decision-link")).toHaveAttribute(
      "href",
      "/review/decisions/d9",
    );
    // Placed before the contact history card.
    const card = screen.getByTestId("campaign-status");
    expect(
      card.compareDocumentPosition(screen.getByTestId("contact-history")) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(within(card).queryByText(/most recently active/)).toBeNull();
  });

  it("says until when a pair's newest window waits for another channel, under its status (slice 4.8)", async () => {
    fetchStatuses.mockResolvedValue(
      statusPage([
        {
          ...GOLD_CARD_STATUS,
          status: "awaiting_decision",
          waiting: [
            {
              window_id: "2026-09",
              window_start: "2026-09-01T00:00:00Z",
              window_end: "2026-10-01T00:00:00Z",
              cutoff_at: "2026-10-31T11:00:00Z",
            },
          ],
        },
        PLATINUM_STATUS,
      ]),
    );
    renderDetail();

    const table = await screen.findByTestId("campaign-status-table");
    const [gold, platinum] = within(
      within(table).getAllByRole("rowgroup")[1],
    ).getAllByRole("row");
    const line = within(gold).getByTestId("waiting-line");
    expect(line).toHaveAttribute("data-window", "2026-09");
    expect(within(line).getByTestId("waiting-until")).toHaveTextContent(
      "Waiting for another channel until 31 Oct 2026, 11:00 UTC",
    );
    expect(within(line).getByTestId("waiting-note")).toHaveTextContent(
      "September 2026; at the cutoff it decides with what it has",
    );
    // In full on hover.
    expect(line).toHaveAttribute(
      "title",
      expect.stringContaining("At the cutoff it decides with what it has"),
    );
    // The older window's decision still shows meanwhile.
    expect(within(gold).getByTestId("status-decision-link")).toHaveTextContent(
      "Interested",
    );
    expect(within(platinum).queryByTestId("waiting-line")).toBeNull();
  });

  it("says when the customer has more campaigns than the 50 it lists", async () => {
    fetchStatuses.mockResolvedValue({
      success: true,
      data: { items: [GOLD_CARD_STATUS], next_cursor: "cursor-2" },
    });
    renderDetail();

    const card = await screen.findByTestId("campaign-status");
    expect(
      await within(card).findByText(
        "Only the 50 most recently active campaigns are shown.",
      ),
    ).toBeVisible();
  });

  it("says when the customer has no campaign history yet", async () => {
    renderDetail();

    const card = await screen.findByTestId("campaign-status");
    expect(
      await within(card).findByText("No campaign history yet."),
    ).toBeVisible();
    expect(screen.queryByTestId("campaign-status-table")).toBeNull();
  });

  it("shows the API's problem when the campaign statuses cannot be read", async () => {
    fetchStatuses.mockRejectedValue({
      success: false,
      error: {
        code: "rate_limited",
        title: "Too many requests",
        detail: "Too many requests; try again in a minute.",
      },
    });
    renderDetail();

    const card = await screen.findByTestId("campaign-status");
    expect(
      await within(card).findByText(
        "Too many requests; try again in a minute.",
      ),
    ).toBeVisible();
    expect(within(card).queryByText("No campaign history yet.")).toBeNull();
  });

  it("shows the customer's contact history per campaign, then the latest attempts", async () => {
    fetchContactSummary.mockResolvedValue(contactSummary([GOLD_CARD_HISTORY]));
    fetchRecentAttempts.mockResolvedValue(
      attemptsPage([
        attempt("a4", "busy", "2026-10-31T09:30:00Z"),
        attempt("a3", "connected", "2026-10-31T09:00:00Z", "MID-000003"),
      ]),
    );
    renderDetail();

    const summary = await screen.findByTestId("contact-summary");
    // Both cover the customer's merge group, asked for by its MID.
    expect(fetchContactSummary).toHaveBeenCalledWith({
      customer: "MID-000007",
    });
    expect(fetchRecentAttempts).toHaveBeenCalledWith({
      customer: "MID-000007",
      limit: 10,
    });
    const body = within(summary).getAllByRole("rowgroup")[1];
    const [gold] = within(body).getAllByRole("row");
    expect(gold).toHaveTextContent("Gold Card · Default");
    expect(within(gold).getByTestId("attempts-total")).toHaveTextContent("4");
    expect(within(gold).getByTestId("attempts-breakdown")).toHaveTextContent(
      "1 successful · 3 failed",
    );
    const lastContacted = within(gold).getByTestId("last-contacted");
    expect(lastContacted).toHaveTextContent(formatDate("2026-10-31T09:00:00Z"));
    expect(lastContacted).toHaveAttribute("datetime", "2026-10-31T09:00:00Z");
    const lastAttempt = within(gold).getByTestId("last-attempt");
    expect(lastAttempt).toHaveTextContent(formatDate("2026-10-31T09:30:00Z"));
    expect(within(lastAttempt).getByTestId("outcome-badge")).toHaveTextContent(
      "Busy",
    );

    const recent = await screen.findByTestId("recent-attempts");
    const [busy, connected] = within(recent).getAllByRole("listitem");
    expect(within(busy).getByTestId("outcome-badge")).toHaveTextContent("Busy");
    expect(busy).not.toHaveTextContent("MID-");
    // An attempt made to another customer of the merge group names its MID.
    expect(connected).toHaveTextContent("MID-000003");
    expect(within(connected).getByTestId("outcome-badge")).toHaveAttribute(
      "data-contact",
      "true",
    );
  });

  it("says when nobody has tried to reach the customer yet", async () => {
    renderDetail();

    expect(
      await screen.findByText("No contact attempts yet."),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("contact-summary")).toBeNull();
    expect(screen.queryByTestId("recent-attempts")).toBeNull();
  });

  it("says when older attempts exist than the latest ten it lists", async () => {
    fetchContactSummary.mockResolvedValue(contactSummary([GOLD_CARD_HISTORY]));
    fetchRecentAttempts.mockResolvedValue({
      success: true,
      data: {
        items: [attempt("a4", "busy", "2026-10-31T09:30:00Z")],
        next_cursor: "cursor-2",
      },
    });
    renderDetail();

    expect(
      await screen.findByText(/only the latest 10 attempts are shown/i),
    ).toBeVisible();
  });

  it("shows the API's problem when the latest attempts cannot be read", async () => {
    fetchContactSummary.mockResolvedValue(contactSummary([GOLD_CARD_HISTORY]));
    fetchRecentAttempts.mockRejectedValue({
      success: false,
      error: {
        code: "rate_limited",
        title: "Too many requests",
        detail: "Too many requests; try again in a minute.",
      },
    });
    renderDetail();

    expect(
      await screen.findByText("Too many requests; try again in a minute."),
    ).toBeVisible();
    // The per-campaign history it could read still shows.
    expect(screen.getByTestId("contact-summary")).toBeVisible();
    expect(screen.queryByTestId("recent-attempts")).toBeNull();
  });

  it("shows an audit.view holder the customer's history, a rename without the names", async () => {
    updateCustomer.mockResolvedValue({ success: true, data: CUSTOMER });
    const user = userEvent.setup();
    renderDetail({ canViewAudit: true });

    const history = await screen.findByTestId("subject-history");
    expect(fetchHistory).toHaveBeenCalledWith(
      expect.objectContaining({ subject_type: "customer", subject_id: "u1" }),
    );
    expect(history).toHaveTextContent("customer.updated");
    expect(history).toHaveTextContent("full_name changed");
    expect(history).not.toHaveTextContent("→");

    await user.click(screen.getByRole("button", { name: /save details/i }));

    // Saving is an audited write: the history on screen is fetched again.
    await vi.waitFor(() => expect(fetchHistory).toHaveBeenCalledTimes(2));
  });

  it("never asks for the history without audit.view", async () => {
    renderDetail();

    expect(await screen.findByTestId("customer-title")).toBeInTheDocument();
    expect(screen.queryByText("History")).toBeNull();
    expect(fetchHistory).not.toHaveBeenCalled();
  });

  it("marks every list that shows the customer's name stale after saving details", async () => {
    updateCustomer.mockResolvedValue({
      success: true,
      data: { ...CUSTOMER, full_name: "Asha Rao" },
    });
    const user = userEvent.setup();
    const client = renderDetail();
    const name = await screen.findByLabelText(/full name/i);

    await user.clear(name);
    await user.type(name, "Asha Rao");
    await user.click(screen.getByRole("button", { name: /save details/i }));

    await vi.waitFor(() => expect(screen.getByText("Saved.")).toBeVisible());
    expect(updateCustomer).toHaveBeenCalledWith(
      expect.objectContaining({
        path: { mid: "MID-000007" },
        body: { full_name: "Asha Rao", address: "" },
      }),
    );
    for (const key of [...CUSTOMER_LISTS, ...NAME_ELSEWHERE]) {
      expect(invalidated(client, key)).toBe(true);
    }
    for (const key of UNRELATED) {
      expect(invalidated(client, key)).toBe(false);
    }
    // The customer itself is fetched again.
    await vi.waitFor(() => expect(fetchCustomer).toHaveBeenCalledTimes(2));
  });

  it("marks the customer lists stale after adding an identifier", async () => {
    addIdentifier.mockResolvedValue({ success: true, data: CUSTOMER });
    const user = userEvent.setup();
    const client = renderDetail();
    await screen.findByTestId("customer-title");

    await user.selectOptions(screen.getByLabelText(/^kind/i), "email");
    await user.type(screen.getByLabelText(/^value/i), "asha@example.com");
    await user.click(screen.getByRole("button", { name: /add identifier/i }));

    await vi.waitFor(() =>
      expect(screen.getByText("Identifier added.")).toBeVisible(),
    );
    expect(addIdentifier).toHaveBeenCalledWith(
      expect.objectContaining({
        path: { mid: "MID-000007" },
        body: { kind: "email", value: "asha@example.com" },
      }),
    );
    for (const key of CUSTOMER_LISTS) {
      expect(invalidated(client, key)).toBe(true);
    }
    // Identifiers appear only on the customer screens.
    for (const key of [...NAME_ELSEWHERE, ...UNRELATED]) {
      expect(invalidated(client, key)).toBe(false);
    }
    await vi.waitFor(() => expect(fetchCustomer).toHaveBeenCalledTimes(2));
  });

  it("says where a merged customer went, and nothing of the kind otherwise", async () => {
    renderDetail();
    await screen.findByTestId("customer-title");
    expect(screen.queryByTestId("merged-notice")).not.toBeInTheDocument();

    fetchCustomer.mockResolvedValue({
      success: true,
      data: { ...CUSTOMER, merged_into_mid: "MID-000001" },
    });
    renderDetail();

    const notice = await screen.findByTestId("merged-notice");
    expect(notice).toHaveTextContent("Merged into MID-000001");
    // Nothing moved, but the history shows under the survivor now.
    expect(notice).toHaveTextContent(
      "This customer's history now shows under the survivor",
    );
    expect(within(notice).getByRole("link")).toHaveAttribute(
      "href",
      "/customers/MID-000001",
    );
    // At the top of the page, before the customer's own heading.
    const page = notice.parentElement as HTMLElement;
    expect(
      notice.compareDocumentPosition(
        within(page).getByTestId("customer-title"),
      ) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(within(page).queryByTestId("merged-mids")).not.toBeInTheDocument();
  });

  it("lists the customers merged into a survivor, each linked, and nothing of the kind otherwise", async () => {
    renderDetail();
    await screen.findByTestId("customer-title");
    expect(screen.queryByTestId("merged-mids")).not.toBeInTheDocument();

    fetchCustomer.mockResolvedValue({
      success: true,
      data: { ...CUSTOMER, merged_mids: ["MID-000008", "MID-000011"] },
    });
    renderDetail();

    const merged = await screen.findByTestId("merged-mids");
    expect(merged).toHaveTextContent(
      "Also holds the history of MID-000008, MID-000011.",
    );
    expect(
      within(merged)
        .getAllByRole("link")
        .map((link) => link.getAttribute("href")),
    ).toEqual(["/customers/MID-000008", "/customers/MID-000011"]);
    expect(screen.queryByTestId("merged-notice")).not.toBeInTheDocument();
  });
});

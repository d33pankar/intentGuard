import type { AuditEventOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AUDIT_ACTIONS, SUBJECT_TYPES } from "@/lib/audit";

const fetchEvents = vi.fn();
// The real key helper stays: each choice of filters is its own cached list.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    auditEventsListInfiniteOptions: (
      options: Parameters<typeof actual.auditEventsListInfiniteQueryKey>[0],
    ) => ({
      queryKey: actual.auditEventsListInfiniteQueryKey(options),
      queryFn: ({ pageParam }: { pageParam: unknown }) =>
        fetchEvents(options?.query, pageParam),
    }),
  };
});

import { AuditLogPanel } from "./audit-log-panel";

/** The query the unfiltered log asks for, and the first page's parameter. */
const UNFILTERED = { action: null, subject_type: null, limit: 50 };
const FIRST_PAGE = { query: {} };

function event(
  fields: Pick<AuditEventOut, "id" | "action" | "subject_type"> &
    Partial<AuditEventOut>,
): AuditEventOut {
  return {
    created_at: "2026-11-01T10:00:00Z",
    subject_id: null,
    subject_label: "",
    actor_kind: "member",
    actor_user_id: "user-1",
    actor_api_key_id: null,
    actor_display: "owner@lab.test",
    actor_role: "owner",
    changes: {},
    context: {},
    request_id: "",
    ...fields,
  };
}

const PRODUCT_CREATED = event({
  id: "e1",
  action: "product.created",
  subject_type: "product",
  subject_id: "p1",
  subject_label: "gold-card",
});
const CAMPAIGN_PAUSED = event({
  id: "e2",
  action: "campaign.updated",
  subject_type: "campaign",
  subject_id: "c1",
  subject_label: "Q4 push",
  actor_display: "admin@lab.test",
  actor_role: "admin",
  changes: { status: { before: "active", after: "paused" } },
});
const INGESTED_BY_KEY = event({
  id: "e3",
  action: "communication.ingested",
  subject_type: "communication",
  subject_id: "k1",
  subject_label: "MID-000007",
  actor_kind: "api_key",
  actor_user_id: null,
  actor_api_key_id: "key-1",
  actor_display: "crm (ig_ab12cd34)",
  actor_role: "",
});
const KEY_CREATED = event({
  id: "e4",
  action: "api_key.created",
  subject_type: "api_key",
  subject_id: "key-1",
  subject_label: "ig_ab12cd34",
});
const CUSTOMER_RENAMED = event({
  id: "e5",
  action: "customer.updated",
  subject_type: "customer",
  subject_id: "u1",
  subject_label: "MID-000007",
  changes: { address: { changed: true }, full_name: { changed: true } },
});

function page(items: AuditEventOut[], nextCursor: string | null = null) {
  return { success: true, data: { items, next_cursor: nextCursor } };
}

function renderPanel(canView = true) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <AuditLogPanel canView={canView} />
    </QueryClientProvider>,
  );
}

/** The log's rows, newest first. */
async function rows(): Promise<HTMLElement[]> {
  const table = await screen.findByTestId("audit-table");
  const body = within(table).getAllByRole("rowgroup")[1];
  return within(body).getAllByRole("row");
}

describe("AuditLogPanel", () => {
  beforeEach(() => {
    fetchEvents.mockReset();
  });

  it("never asks for the trail without audit.view, and says who may read it", () => {
    renderPanel(false);

    expect(screen.getByText(/open to owners and admins/i)).toBeInTheDocument();
    // Reading the trail needs audit.view: the request could only be refused.
    expect(fetchEvents).not.toHaveBeenCalled();
    expect(screen.queryByLabelText(/^action/i)).toBeNull();
  });

  it("shows when, who, what and on which subject, linking subjects that have a page", async () => {
    fetchEvents.mockResolvedValue(
      page([PRODUCT_CREATED, CAMPAIGN_PAUSED, INGESTED_BY_KEY, KEY_CREATED]),
    );
    renderPanel();

    const [product, campaign, ingested, key] = await rows();
    expect(fetchEvents).toHaveBeenCalledTimes(1);
    expect(fetchEvents).toHaveBeenCalledWith(UNFILTERED, FIRST_PAGE);

    expect(within(product).getByText("owner@lab.test")).toBeInTheDocument();
    expect(within(product).getByText("owner")).toBeInTheDocument();
    expect(within(product).getByText("product.created")).toBeInTheDocument();
    expect(
      within(product).getByRole("link", { name: "gold-card" }),
    ).toHaveAttribute("href", "/products/p1");
    expect(product.querySelector("time")).toHaveAttribute(
      "datetime",
      "2026-11-01T10:00:00Z",
    );

    expect(within(campaign).getByText("admin")).toBeInTheDocument();
    expect(
      within(campaign).getByRole("link", { name: "Q4 push" }),
    ).toHaveAttribute("href", "/campaigns/c1");
    expect(within(campaign).getByTestId("change-summary")).toHaveTextContent(
      "status: active → paused",
    );

    // An API key acts for no user: it is named by its name and prefix.
    expect(within(ingested).getByText("crm (ig_ab12cd34)")).toBeInTheDocument();
    expect(within(ingested).getByText("API key")).toBeInTheDocument();
    expect(
      within(ingested).getByRole("link", { name: "MID-000007" }),
    ).toHaveAttribute("href", "/communications/k1");

    // There is no page for a key: its prefix is plain text.
    expect(within(key).getByText("ig_ab12cd34")).toBeInTheDocument();
    expect(within(key).queryByRole("link")).toBeNull();
  });

  it("shows that a customer's name or address changed, never the values", async () => {
    fetchEvents.mockResolvedValue(page([CUSTOMER_RENAMED]));
    renderPanel();

    const [row] = await rows();
    expect(
      within(row).getByRole("link", { name: "MID-000007" }),
    ).toHaveAttribute("href", "/customers/MID-000007");
    const summary = within(row).getByTestId("change-summary");
    expect(
      within(summary)
        .getAllByRole("listitem")
        .map((change) => change.textContent),
    ).toEqual(["address changed", "full_name changed"]);
    expect(summary).not.toHaveTextContent("→");
  });

  it("offers every action of the catalogue and every subject type as a filter", async () => {
    fetchEvents.mockResolvedValue(page([]));
    renderPanel();
    await screen.findByText("No events recorded yet.");

    const options = (label: RegExp) =>
      within(screen.getByLabelText(label))
        .getAllByRole("option")
        .map((option) => option.getAttribute("value"));
    expect(options(/^action/i)).toEqual(["", ...AUDIT_ACTIONS]);
    expect(options(/^subject/i)).toEqual([
      "",
      ...SUBJECT_TYPES.map((s) => s.value),
    ]);
  });

  it("asks again for the chosen action and subject type", async () => {
    fetchEvents.mockResolvedValue(page([PRODUCT_CREATED]));
    const user = userEvent.setup();
    renderPanel();
    await rows();

    await user.selectOptions(
      screen.getByLabelText(/^action/i),
      "product.created",
    );
    await vi.waitFor(() =>
      expect(fetchEvents).toHaveBeenLastCalledWith(
        { ...UNFILTERED, action: "product.created" },
        FIRST_PAGE,
      ),
    );

    await user.selectOptions(screen.getByLabelText(/^subject/i), "product");
    await vi.waitFor(() =>
      expect(fetchEvents).toHaveBeenLastCalledWith(
        { action: "product.created", subject_type: "product", limit: 50 },
        FIRST_PAGE,
      ),
    );

    await user.selectOptions(screen.getByLabelText(/^action/i), "");
    await vi.waitFor(() =>
      expect(fetchEvents).toHaveBeenLastCalledWith(
        { ...UNFILTERED, subject_type: "product" },
        FIRST_PAGE,
      ),
    );
  });

  it("loads the next page from the cursor and appends it", async () => {
    fetchEvents
      .mockResolvedValueOnce(page([PRODUCT_CREATED], "cursor-2"))
      .mockResolvedValueOnce(page([KEY_CREATED]));
    const user = userEvent.setup();
    renderPanel();
    expect(await rows()).toHaveLength(1);

    await user.click(screen.getByRole("button", { name: "Load more" }));

    expect(await screen.findByText("ig_ab12cd34")).toBeInTheDocument();
    expect(fetchEvents).toHaveBeenLastCalledWith(UNFILTERED, "cursor-2");
    const [first, second] = await rows();
    expect(first).toHaveTextContent("product.created");
    expect(second).toHaveTextContent("api_key.created");
    // The last page has no cursor: nothing more to load.
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("says when nothing is recorded, and when nothing matches the filters", async () => {
    fetchEvents.mockResolvedValue(page([]));
    const user = userEvent.setup();
    renderPanel();

    expect(
      await screen.findByText("No events recorded yet."),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("audit-table")).toBeNull();

    await user.selectOptions(screen.getByLabelText(/^subject/i), "policy");

    expect(
      await screen.findByText("No events match these filters."),
    ).toBeInTheDocument();
  });

  it("shows the API's problem when the trail cannot be read", async () => {
    fetchEvents.mockRejectedValue({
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
    expect(screen.queryByTestId("audit-table")).toBeNull();
  });
});

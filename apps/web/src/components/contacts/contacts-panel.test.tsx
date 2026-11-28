import type { ContactAttemptOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { formatDate } from "@/lib/format";

const fetchAttempts = vi.fn();
const exporter = vi.hoisted(() => ({ downloadExport: vi.fn() }));
// The real key helpers stay: each choice of filters is its own cached list.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    contactAttemptsListInfiniteOptions: (
      options: Parameters<typeof actual.contactAttemptsListInfiniteQueryKey>[0],
    ) => ({
      queryKey: actual.contactAttemptsListInfiniteQueryKey(options),
      queryFn: ({ pageParam }: { pageParam: unknown }) =>
        fetchAttempts(options?.query, pageParam),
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
            name: "Q4 push",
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

import { ContactsPanel } from "./contacts-panel";

/** The query the unfiltered list asks for, and the first page's parameter. */
const UNFILTERED = {
  outcome: null,
  channel: null,
  campaign_id: null,
  customer: null,
  limit: 50,
};
const FIRST_PAGE = { query: {} };

function attempt(
  fields: Pick<ContactAttemptOut, "id" | "outcome"> &
    Partial<ContactAttemptOut>,
): ContactAttemptOut {
  return {
    event_id: `crm-${fields.id}`,
    customer: {
      id: "u1",
      mid: "MID-000007",
      full_name: "Asha",
      merged_into_mid: null,
    },
    campaign: {
      id: "c1",
      name: "Default",
      product_id: "p1",
      product_name: "Gold Card",
    },
    channel: "call",
    successful: fields.outcome === "connected",
    occurred_at: "2026-10-31T09:00:00Z",
    duration_seconds: null,
    agent_ref: "",
    source: "import",
    import_id: "i1",
    created_at: "2026-10-31T10:00:00Z",
    ...fields,
  };
}

const REACHED = attempt({
  id: "a2",
  outcome: "connected",
  occurred_at: "2026-10-31T09:30:00Z",
  duration_seconds: 125,
  agent_ref: "agent-7",
});
const UNANSWERED = attempt({
  id: "a1",
  outcome: "no_answer",
  channel: "sms",
  source: "api",
  customer: {
    id: "u2",
    mid: "MID-000008",
    full_name: "",
    merged_into_mid: null,
  },
  campaign: {
    id: "c2",
    name: "Q4 push",
    product_id: "p2",
    product_name: "Platinum Card",
  },
});

function page(items: ContactAttemptOut[], nextCursor: string | null = null) {
  return { success: true, data: { items, next_cursor: nextCursor } };
}

function renderPanel({ canIngest = true, canExport = false } = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <ContactsPanel canIngest={canIngest} canExport={canExport} />
    </QueryClientProvider>,
  );
}

/** The campaign filter, once its campaigns have loaded. */
async function campaignFilter(): Promise<HTMLElement> {
  const campaign = screen.getByLabelText(/^campaign/i);
  await within(campaign).findByRole("option", {
    name: "Platinum Card · Q4 push",
  });
  return campaign;
}

/** Opens the Export menu and chooses CSV; returns what the menu said the file holds. */
async function exportCsv(
  user: ReturnType<typeof userEvent.setup>,
): Promise<string> {
  await user.click(await screen.findByRole("button", { name: "Export" }));
  const menu = await screen.findByRole("menu");
  const caption = menu.getAttribute("aria-describedby");
  const text = caption
    ? (document.getElementById(caption)?.textContent ?? "")
    : "";
  await user.click(within(menu).getByRole("menuitem", { name: "CSV" }));
  return text;
}

/** The list's rows, newest first, as the text of each cell. */
async function rows(): Promise<HTMLElement[]> {
  const table = await screen.findByTestId("contacts-table");
  const body = within(table).getAllByRole("rowgroup")[1];
  return within(body).getAllByRole("row");
}

function cells(row: HTMLElement): (string | null)[] {
  return within(row)
    .getAllByRole("cell")
    .map((cell) => cell.textContent);
}

describe("ContactsPanel", () => {
  beforeEach(() => {
    fetchAttempts.mockReset();
    exporter.downloadExport.mockReset();
  });

  it("lists each attempt: when, whom, which campaign, how, what came of it", async () => {
    fetchAttempts.mockResolvedValue(page([REACHED, UNANSWERED]));
    renderPanel();

    const [reached, unanswered] = await rows();
    expect(fetchAttempts).toHaveBeenCalledWith(UNFILTERED, FIRST_PAGE);
    expect(cells(reached)).toEqual([
      formatDate("2026-10-31T09:30:00Z"),
      "AshaMID-000007",
      "Gold Card · Default",
      "Call",
      "Connected",
      "02:05",
      "agent-7",
      "Import",
    ]);
    expect(cells(unanswered)).toEqual([
      formatDate("2026-10-31T09:00:00Z"),
      "—MID-000008",
      "Platinum Card · Q4 push",
      "SMS",
      "No answer",
      "—",
      "—",
      "API",
    ]);
    // The MID opens the customer.
    expect(
      within(reached).getByRole("link", { name: "MID-000007" }),
    ).toHaveAttribute("href", "/customers/MID-000007");
  });

  it("sets a connected attempt, the only contact, apart from the failed ones", async () => {
    fetchAttempts.mockResolvedValue(page([REACHED, UNANSWERED]));
    renderPanel();
    const [reached, unanswered] = await rows();

    const contact = within(reached).getByTestId("outcome-badge");
    const tried = within(unanswered).getByTestId("outcome-badge");
    expect(contact).toHaveAttribute("data-contact", "true");
    expect(tried).toHaveAttribute("data-contact", "false");
    // Neutral tones: the decision colours belong to decision pills.
    for (const badge of [contact, tried]) {
      expect(badge.className).not.toMatch(/emerald|red-|amber/);
    }
  });

  it("offers the import to communications.ingest holders only", async () => {
    fetchAttempts.mockResolvedValue(page([REACHED]));
    renderPanel({ canIngest: true });
    expect(
      screen.getByRole("link", { name: "Import attempts" }),
    ).toHaveAttribute("href", "/contacts/import");
    await rows();
  });

  it("shows no import to a member who may only read", async () => {
    fetchAttempts.mockResolvedValue(page([REACHED]));
    renderPanel({ canIngest: false });

    await rows();
    expect(screen.queryByRole("link", { name: "Import attempts" })).toBeNull();
  });

  it("offers each campaign, named with its product, and narrows the list to the chosen one", async () => {
    fetchAttempts.mockResolvedValue(page([UNANSWERED]));
    const user = userEvent.setup();
    renderPanel();
    await rows();
    const campaign = await campaignFilter();

    expect(
      within(campaign)
        .getAllByRole("option")
        .map((option) => [option.getAttribute("value"), option.textContent]),
    ).toEqual([
      ["", "All campaigns"],
      ["c1", "Gold Card · Default"],
      ["c2", "Platinum Card · Q4 push"],
    ]);
    await user.selectOptions(campaign, "c2");
    await vi.waitFor(() =>
      expect(fetchAttempts).toHaveBeenLastCalledWith(
        { ...UNFILTERED, campaign_id: "c2" },
        FIRST_PAGE,
      ),
    );
  });

  it("offers data.export holders every attempt of the chosen campaign as a file", async () => {
    fetchAttempts.mockResolvedValue(page([REACHED, UNANSWERED]));
    exporter.downloadExport.mockResolvedValue(undefined);
    const user = userEvent.setup();
    renderPanel({ canExport: true });
    await rows();
    await user.selectOptions(await campaignFilter(), "c2");

    const caption = await exportCsv(user);

    await vi.waitFor(() =>
      expect(exporter.downloadExport).toHaveBeenCalledWith(
        "contact-attempts",
        { campaign_id: "c2" },
        "csv",
      ),
    );
    expect(caption).toMatch(/^Every attempt of the selected campaign/);
    expect(caption).not.toMatch(/do not apply/);
  });

  it("says the export covers every attempt of the campaign when the list is narrowed further", async () => {
    // The export takes a campaign only: no outcome, channel or customer.
    fetchAttempts.mockResolvedValue(page([REACHED]));
    exporter.downloadExport.mockResolvedValue(undefined);
    const user = userEvent.setup();
    renderPanel({ canExport: true });
    await rows();
    await user.selectOptions(screen.getByLabelText(/^outcome/i), "connected");
    await user.selectOptions(await campaignFilter(), "c1");

    const caption = await exportCsv(user);

    await vi.waitFor(() =>
      expect(exporter.downloadExport).toHaveBeenCalledWith(
        "contact-attempts",
        { campaign_id: "c1" },
        "csv",
      ),
    );
    expect(caption).toMatch(/^Every attempt of the selected campaign/);
    expect(caption).toMatch(
      /the outcome, channel and customer filters do not apply/i,
    );
  });

  it("shows no export to a member without data.export", async () => {
    fetchAttempts.mockResolvedValue(page([REACHED]));
    renderPanel({ canExport: false });

    await rows();
    expect(screen.queryByRole("button", { name: "Export" })).toBeNull();
  });

  it("asks again for the chosen outcome, channel and customer", async () => {
    fetchAttempts.mockResolvedValue(page([REACHED]));
    const user = userEvent.setup();
    renderPanel();
    await rows();

    await user.selectOptions(screen.getByLabelText(/^outcome/i), "connected");
    await vi.waitFor(() =>
      expect(fetchAttempts).toHaveBeenLastCalledWith(
        { ...UNFILTERED, outcome: "connected" },
        FIRST_PAGE,
      ),
    );

    await user.selectOptions(screen.getByLabelText(/^channel/i), "sms");
    await user.type(screen.getByLabelText(/customer mid/i), " MID-000007 ");
    await user.click(screen.getByRole("button", { name: "Filter" }));
    await vi.waitFor(() =>
      expect(fetchAttempts).toHaveBeenLastCalledWith(
        {
          outcome: "connected",
          channel: "sms",
          campaign_id: null,
          customer: "MID-000007",
          limit: 50,
        },
        FIRST_PAGE,
      ),
    );
  });

  it("loads the next page from the cursor and appends it", async () => {
    fetchAttempts
      .mockResolvedValueOnce(page([REACHED], "cursor-2"))
      .mockResolvedValueOnce(page([UNANSWERED]));
    const user = userEvent.setup();
    renderPanel();
    expect(await rows()).toHaveLength(1);

    await user.click(screen.getByRole("button", { name: "Load more" }));

    expect(await screen.findByText("MID-000008")).toBeInTheDocument();
    expect(fetchAttempts).toHaveBeenLastCalledWith(UNFILTERED, "cursor-2");
    expect(await rows()).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("says when nothing is recorded, and when nothing matches the filters", async () => {
    fetchAttempts.mockResolvedValue(page([]));
    const user = userEvent.setup();
    renderPanel();

    expect(
      await screen.findByText("No contact attempts yet."),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("contacts-table")).toBeNull();

    await user.selectOptions(screen.getByLabelText(/^outcome/i), "busy");

    expect(
      await screen.findByText("No contact attempts match these filters."),
    ).toBeInTheDocument();
  });

  it("shows the API's problem when the list cannot be read", async () => {
    fetchAttempts.mockRejectedValue({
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
    expect(screen.queryByTestId("contacts-table")).toBeNull();
  });
});

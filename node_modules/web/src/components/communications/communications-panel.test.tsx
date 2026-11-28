import type { CommunicationOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LIVE_LIST_POLL_MS } from "@/lib/batches";
import { batch, progressOf } from "@/test/batches";

function call(
  id: string,
  mid: string,
  product_name: string,
  name = "Default",
  channel = "call",
): CommunicationOut {
  return {
    id,
    customer: { id: `u-${id}`, mid, full_name: "", merged_into_mid: null },
    campaign: { id: `c-${id}`, name, product_id: `p-${id}`, product_name },
    channel,
    interaction_ref: "",
    event_time: "2026-10-17T00:00:00Z",
    event_date_only: true,
    source: "ui",
    status: "scored",
    error: "",
    text_chars: 120,
    has_text: true,
    has_raw: true,
    requested_model: "baseline",
    requested_prompt_style: "",
    scored_at: "2026-10-30T10:00:00Z",
    text_purged_at: null,
    masked: false,
    batch_id: null,
    form_rating: null,
    form_max_rating: null,
    email_attachments: null,
    email_quoted_lines: null,
    created_at: "2026-10-30T10:00:00Z",
  };
}

// Every product starts with a campaign called "Default".
const CALLS = [
  call("k1", "MID-000001", "Gold Card"),
  call("k2", "MID-000002", "Platinum Card"),
  call("k3", "MID-000003", "Gold Card", "Q4 push"),
];

const mocks = vi.hoisted(() => ({ listCalls: vi.fn(), getBatch: vi.fn() }));

vi.mock("@intentguard/api-client", () => ({
  communicationsListInfiniteOptions: (options: {
    query: Record<string, unknown>;
  }) => ({
    queryKey: ["communications", options.query],
    queryFn: () => mocks.listCalls(options.query),
  }),
  batchesGetOptions: (options: { path: { batch_id: string } }) => ({
    queryKey: ["batch", options.path.batch_id],
    queryFn: () => mocks.getBatch(options.path.batch_id),
  }),
}));

/** The batch the list is narrowed to, at work: one of four records created. */
const WORKING = batch({ progress: progressOf({ pending: 3, created: 1 }) });
const DONE = batch({
  status: "completed",
  progress: progressOf({ created: 4 }, { scored: 4 }),
});

import { CommunicationsPanel } from "./communications-panel";

function wrap(children: ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

describe("CommunicationsPanel", () => {
  beforeEach(() => {
    mocks.listCalls.mockReset();
    mocks.listCalls.mockResolvedValue({
      data: { items: CALLS, next_cursor: null },
    });
    mocks.getBatch.mockReset();
    mocks.getBatch.mockResolvedValue({ success: true, data: WORKING });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("names each communication's campaign with its product", async () => {
    render(wrap(<CommunicationsPanel />));
    const table = await screen.findByTestId("communications-table");
    const headers = within(table).getAllByRole("columnheader");
    const column = headers.findIndex(
      (h) => h.textContent === "Product · campaign",
    );
    expect(column).toBeGreaterThanOrEqual(0);

    const body = within(table).getAllByRole("rowgroup")[1];
    const shown = within(body)
      .getAllByRole("row")
      .map((row) => within(row).getAllByRole("cell")[column].textContent);
    expect(shown).toEqual([
      "Gold Card · Default",
      "Platinum Card · Default",
      "Gold Card · Q4 push",
    ]);
  });

  it("names each communication's channel", async () => {
    mocks.listCalls.mockResolvedValue({
      data: {
        items: [
          call("k1", "MID-000001", "Gold Card"),
          call("k4", "MID-000001", "Gold Card", "Default", "email"),
          call("k5", "MID-000001", "Gold Card", "Default", "form"),
          call("k6", "MID-000001", "Gold Card", "Default", "chat"),
        ],
        next_cursor: null,
      },
    });
    render(wrap(<CommunicationsPanel />));
    const table = await screen.findByTestId("communications-table");
    const headers = within(table).getAllByRole("columnheader");
    const column = headers.findIndex((h) => h.textContent === "Channel");
    expect(column).toBeGreaterThanOrEqual(0);

    const body = within(table).getAllByRole("rowgroup")[1];
    const shown = within(body)
      .getAllByRole("row")
      .map((row) => within(row).getAllByRole("cell")[column].textContent);
    expect(shown).toEqual(["Call", "Email", "Feedback form", "Chat"]);
  });

  it("narrows the list to one channel, and back to any", async () => {
    const user = userEvent.setup();
    render(wrap(<CommunicationsPanel />));
    await screen.findByTestId("communications-table");
    const select = screen.getByLabelText("Channel");
    expect(
      within(select)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["Any", "Call", "Email", "Chat", "Feedback form"]);
    expect(mocks.listCalls).toHaveBeenLastCalledWith(
      expect.objectContaining({ channel: null }),
    );

    // Chosen, then applied with the other filters.
    await user.selectOptions(select, "form");
    expect(mocks.listCalls).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole("button", { name: "Filter" }));
    await vi.waitFor(() =>
      expect(mocks.listCalls).toHaveBeenLastCalledWith({
        status: null,
        channel: "form",
        customer: null,
        batch_id: null,
        limit: 50,
      }),
    );

    mocks.listCalls.mockResolvedValue({
      data: { items: [], next_cursor: null },
    });
    await user.selectOptions(select, "email");
    await user.click(screen.getByRole("button", { name: "Filter" }));
    expect(
      await screen.findByText("No communications match these filters."),
    ).toBeInTheDocument();
    expect(mocks.listCalls).toHaveBeenLastCalledWith(
      expect.objectContaining({ channel: "email" }),
    );

    await user.selectOptions(select, "");
    await user.click(screen.getByRole("button", { name: "Filter" }));
    await vi.waitFor(() =>
      expect(mocks.listCalls).toHaveBeenLastCalledWith(
        expect.objectContaining({ channel: null }),
      ),
    );
  });

  it("lists every communication when no batch is named", async () => {
    render(wrap(<CommunicationsPanel />));
    await screen.findByTestId("communications-table");

    expect(mocks.listCalls).toHaveBeenCalledWith(
      expect.objectContaining({ batch_id: null }),
    );
    expect(screen.queryByTestId("batch-filter")).toBeNull();
    // No batch to read.
    expect(mocks.getBatch).not.toHaveBeenCalled();
  });

  it("lists only the communications a batch created, names the batch, and links back to every one", async () => {
    render(wrap(<CommunicationsPanel batchId="b1" />));
    await screen.findByTestId("communications-table");

    expect(mocks.listCalls).toHaveBeenCalledWith({
      status: null,
      channel: null,
      customer: null,
      batch_id: "b1",
      limit: 50,
    });
    const filter = screen.getByTestId("batch-filter");
    expect(
      await within(filter).findByRole("link", { name: "November calls" }),
    ).toHaveAttribute("href", "/batches/b1");
    expect(filter).toHaveTextContent(
      "Only the communications of November calls (processing).",
    );
    expect(
      within(filter).getByRole("link", { name: "Show every communication" }),
    ).toHaveAttribute("href", "/communications");
  });

  it("names the batch generically until it is read", async () => {
    mocks.getBatch.mockReturnValue(new Promise(() => {}));
    render(wrap(<CommunicationsPanel batchId="b1" />));

    const filter = await screen.findByTestId("batch-filter");
    expect(
      within(filter).getByRole("link", { name: "one batch" }),
    ).toHaveAttribute("href", "/batches/b1");
  });

  it("says a batch at work has created no communication yet", async () => {
    mocks.listCalls.mockResolvedValue({
      data: { items: [], next_cursor: null },
    });
    render(wrap(<CommunicationsPanel batchId="b1" />));

    expect(
      await screen.findByText(
        "The batch has created no communications yet; they appear here as it works.",
      ),
    ).toBeInTheDocument();
  });

  it("says a batch that has ended created none", async () => {
    mocks.getBatch.mockResolvedValue({ success: true, data: DONE });
    mocks.listCalls.mockResolvedValue({
      data: { items: [], next_cursor: null },
    });
    render(wrap(<CommunicationsPanel batchId="b1" />));

    expect(
      await screen.findByText("The batch created no communications."),
    ).toBeInTheDocument();
  });

  it("reads the list again while the batch works, once more at its end, then no more", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mocks.getBatch
      .mockResolvedValueOnce({ success: true, data: WORKING })
      .mockResolvedValueOnce({ success: true, data: WORKING })
      .mockResolvedValue({ success: true, data: DONE });
    render(wrap(<CommunicationsPanel batchId="b1" />));
    await screen.findByTestId("communications-table");
    await vi.waitFor(() =>
      expect(screen.getByTestId("batch-filter")).toHaveTextContent(
        "(processing)",
      ),
    );
    expect(mocks.listCalls).toHaveBeenCalledTimes(1);

    // Still at work: the communications it created since are read.
    await act(() => vi.advanceTimersByTimeAsync(LIVE_LIST_POLL_MS));
    await vi.waitFor(() =>
      expect(mocks.listCalls.mock.calls.length).toBeGreaterThanOrEqual(2),
    );

    // Ended: the last of them are read after the batch was read ended. At
    // that tick the list's own interval may fire too, so what is guaranteed
    // is the order of the reads, not their count.
    await act(() => vi.advanceTimersByTimeAsync(LIVE_LIST_POLL_MS));
    await vi.waitFor(() =>
      expect(screen.getByTestId("batch-filter")).toHaveTextContent(
        "(completed)",
      ),
    );
    const ended = mocks.getBatch.mock.invocationCallOrder[2];
    await vi.waitFor(() =>
      expect(
        Math.max(...mocks.listCalls.mock.invocationCallOrder),
      ).toBeGreaterThan(ended),
    );

    // Then no more: the list stops reading once the batch has ended.
    const settled = mocks.listCalls.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(LIVE_LIST_POLL_MS * 3));
    expect(mocks.listCalls).toHaveBeenCalledTimes(settled);
    expect(mocks.getBatch).toHaveBeenCalledTimes(3);
  });
});

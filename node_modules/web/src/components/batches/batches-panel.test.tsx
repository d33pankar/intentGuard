import type { BatchOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { batchName, LIVE_LIST_POLL_MS } from "@/lib/batches";
import { formatDate } from "@/lib/format";
import { batch, progressOf } from "@/test/batches";

const mocks = vi.hoisted(() => ({ listBatches: vi.fn() }));

/** The list's request: its filters, and the cursor of a later page. */
interface ListCall {
  query: { status: string | null; source: string | null; limit: number };
  pageParam: unknown;
}

vi.mock("@intentguard/api-client", () => ({
  batchesListInfiniteOptions: (options: { query: ListCall["query"] }) => ({
    queryKey: [{ _id: "batchesList", query: options.query }],
    queryFn: ({ pageParam }: { pageParam: unknown }) =>
      mocks.listBatches({ query: options.query, pageParam }),
  }),
}));

import { BatchesPanel } from "./batches-panel";

/** An uploaded file of four records, done: two created, a duplicate, a rejection. */
const DONE = batch({
  id: "b1",
  status: "completed",
  completed_at: "2026-11-21T10:31:00Z",
  progress: progressOf(
    { created: 2, duplicate: 1, rejected: 1 },
    { scored: 2 },
  ),
});

/** Records sent through the API, unnamed, one of three still pending. */
const WORKING = batch({
  id: "b2",
  name: "",
  source: "api",
  format: "json",
  source_name: "",
  actor_display: "Dialer key",
  created_at: "2026-11-21T11:00:00Z",
  progress: progressOf({ pending: 1, created: 1, identity_conflict: 1 }),
});

function page(items: BatchOut[], next: string | null = null) {
  return { success: true, data: { items, next_cursor: next } };
}

function renderPanel(canIngest = true) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <BatchesPanel canIngest={canIngest} />
    </QueryClientProvider>,
  );
  return client;
}

/** The body rows of the batches table. */
async function rows(): Promise<HTMLElement[]> {
  const table = await screen.findByTestId("batches-table");
  return within(within(table).getAllByRole("rowgroup")[1]).getAllByRole("row");
}

function cellTexts(row: HTMLElement): string[] {
  return within(row)
    .getAllByRole("cell")
    .map((cell) => cell.textContent ?? "");
}

describe("BatchesPanel", () => {
  beforeEach(() => {
    mocks.listBatches.mockReset();
    mocks.listBatches.mockResolvedValue(page([DONE]));
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("lists each batch with where it came from, where it stands, how far it got and what came of it", async () => {
    mocks.listBatches.mockResolvedValue(page([WORKING, DONE]));
    renderPanel();

    const [working, done] = await rows();

    expect(cellTexts(done)).toEqual([
      "November callsnovember-calls.jsonl",
      "Upload",
      "JSONL",
      "Completed",
      "4 / 4",
      "2 created1 duplicate1 rejected0 conflicts0 failed",
      "owner@lab.test",
      formatDate(DONE.created_at),
    ]);
    // A batch without a name is called by when it was created; the API's
    // batches have no file.
    expect(cellTexts(working)).toEqual([
      batchName(WORKING),
      "API",
      "JSON",
      "Processing",
      "2 / 3",
      "1 created0 duplicates0 rejected1 conflict0 failed",
      "Dialer key",
      formatDate(WORKING.created_at),
    ]);
    // Each bar is read out with its batch's name: a list holds many.
    expect(
      within(done).getByRole("progressbar", {
        name: "Records settled, November calls",
      }),
    ).toHaveAttribute("value", "100");
    expect(
      within(working).getByRole("progressbar", {
        name: `Records settled, ${batchName(WORKING)}`,
      }),
    ).toHaveAttribute("value", "66");
    // A file name cut short is shown whole on hover.
    expect(within(done).getByText("november-calls.jsonl")).toHaveAttribute(
      "title",
      "november-calls.jsonl",
    );
    // A count of nothing recedes.
    expect(within(done).getByTestId("row-count-failed")).toHaveClass(
      "text-muted-foreground",
    );
    expect(within(done).getByTestId("row-count-created")).not.toHaveClass(
      "text-muted-foreground",
    );
  });

  it("opens each batch from its name", async () => {
    mocks.listBatches.mockResolvedValue(page([WORKING, DONE]));
    renderPanel();
    const [working, done] = await rows();

    expect(
      within(done).getByRole("link", { name: "November calls" }),
    ).toHaveAttribute("href", "/batches/b1");
    expect(
      within(working).getByRole("link", { name: batchName(WORKING) }),
    ).toHaveAttribute("href", "/batches/b2");
  });

  it("draws the statuses in neutral tones: the decision colours belong to decision pills", async () => {
    mocks.listBatches.mockResolvedValue(page([WORKING, DONE]));
    renderPanel();
    await rows();

    for (const pill of screen.getAllByTestId("batch-status")) {
      expect(pill.className).not.toMatch(/emerald|red-|amber/);
    }
  });

  it("narrows the list to one status", async () => {
    const user = userEvent.setup();
    renderPanel();
    await rows();
    expect(mocks.listBatches).toHaveBeenLastCalledWith(
      expect.objectContaining({
        query: { status: null, source: null, limit: 200 },
      }),
    );

    mocks.listBatches.mockResolvedValue(page([]));
    await user.selectOptions(screen.getByLabelText("Status"), "processing");

    expect(
      await screen.findByText("No batches match these filters."),
    ).toBeInTheDocument();
    expect(mocks.listBatches).toHaveBeenLastCalledWith(
      expect.objectContaining({
        query: { status: "processing", source: null, limit: 200 },
      }),
    );
  });

  it("narrows the list to one source, the inbox's named as such", async () => {
    const user = userEvent.setup();
    renderPanel();
    await rows();
    const select = screen.getByLabelText("Source");
    expect(
      within(select)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["Any source", "API", "Upload", "Inbox"]);

    await user.selectOptions(select, "discovery");

    await vi.waitFor(() =>
      expect(mocks.listBatches).toHaveBeenLastCalledWith(
        expect.objectContaining({
          query: { status: null, source: "discovery", limit: 200 },
        }),
      ),
    );
  });

  it("shows a batch the inbox brought as the inbox's: its source, its loose transcripts and its creator", async () => {
    const found = batch({
      id: "b9",
      name: "",
      source: "discovery",
      format: "txt",
      source_name: "",
      actor_display: "discovery",
      status: "completed",
      progress: progressOf({ created: 3 }, { scored: 3 }),
    });
    mocks.listBatches.mockResolvedValue(page([found]));
    renderPanel();

    const [row] = await rows();

    const cells = cellTexts(row);
    expect(cells[1]).toBe("Inbox");
    expect(cells[2]).toBe("Text files");
    expect(cells[6]).toBe("Inbox");
  });

  it("says when there is no batch yet", async () => {
    mocks.listBatches.mockResolvedValue(page([]));
    renderPanel();

    expect(await screen.findByText("No batches yet.")).toBeInTheDocument();
  });

  it("shows why the list could not be read", async () => {
    mocks.listBatches.mockRejectedValue({
      success: false,
      error: { code: "rate_limited", title: "Too many requests", detail: null },
    });
    renderPanel();

    expect(await screen.findByText("Too many requests")).toBeInTheDocument();
  });

  it("offers the upload to members who may ingest, and only to them", async () => {
    renderPanel(true);
    expect(
      await screen.findByRole("link", { name: "Upload batch" }),
    ).toHaveAttribute("href", "/batches/new");
  });

  it("offers no upload to members who may not ingest", async () => {
    renderPanel(false);
    await rows();

    expect(screen.queryByRole("link", { name: "Upload batch" })).toBeNull();
  });

  it("loads the next page from the cursor", async () => {
    mocks.listBatches
      .mockResolvedValueOnce(page([WORKING], "cursor-2"))
      .mockResolvedValueOnce(page([DONE]));
    const user = userEvent.setup();
    renderPanel();
    await rows();

    await user.click(screen.getByRole("button", { name: "Load more" }));

    await vi.waitFor(async () => expect(await rows()).toHaveLength(2));
    expect(mocks.listBatches).toHaveBeenLastCalledWith(
      expect.objectContaining({ pageParam: "cursor-2" }),
    );
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("reads the list again while a batch on it is at work, and stops once every batch has ended", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mocks.listBatches
      .mockResolvedValueOnce(page([WORKING, DONE]))
      .mockResolvedValue(page([{ ...WORKING, status: "completed" }, DONE]));
    renderPanel();
    await rows();
    expect(mocks.listBatches).toHaveBeenCalledTimes(1);

    await act(() => vi.advanceTimersByTimeAsync(LIVE_LIST_POLL_MS));
    await vi.waitFor(() => expect(mocks.listBatches).toHaveBeenCalledTimes(2));
    await vi.waitFor(() =>
      expect(
        screen
          .getAllByTestId("batch-status")
          .map((pill) => pill.getAttribute("data-status")),
      ).toEqual(["completed", "completed"]),
    );

    // Every batch has ended: nothing moves any more.
    await act(() => vi.advanceTimersByTimeAsync(LIVE_LIST_POLL_MS * 3));
    expect(mocks.listBatches).toHaveBeenCalledTimes(2);
  });

  it("stops reading the list again once it holds more than two pages", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mocks.listBatches
      .mockResolvedValueOnce(page([WORKING], "cursor-2"))
      .mockResolvedValueOnce(page([{ ...WORKING, id: "b3" }], "cursor-3"))
      .mockResolvedValueOnce(page([DONE]));
    const user = userEvent.setup({
      advanceTimers: (ms) => vi.advanceTimersByTime(ms),
    });
    renderPanel();
    await rows();
    await user.click(screen.getByRole("button", { name: "Load more" }));
    await vi.waitFor(async () => expect(await rows()).toHaveLength(2));
    await user.click(screen.getByRole("button", { name: "Load more" }));
    await vi.waitFor(async () => expect(await rows()).toHaveLength(3));
    const reads = mocks.listBatches.mock.calls.length;

    // Three pages: reading them again every 5 s would spend the read budget.
    await act(() => vi.advanceTimersByTimeAsync(LIVE_LIST_POLL_MS * 3));

    expect(mocks.listBatches).toHaveBeenCalledTimes(reads);
  });

  it("leaves a list of ended batches alone", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderPanel();
    await rows();

    await act(() => vi.advanceTimersByTimeAsync(LIVE_LIST_POLL_MS * 2));

    expect(mocks.listBatches).toHaveBeenCalledTimes(1);
  });
});

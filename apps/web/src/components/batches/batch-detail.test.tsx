import type { BatchOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { formatDate } from "@/lib/format";
import { batch, batchRecord, progressOf } from "@/test/batches";

/** What the page hands the generated SSE function. */
interface EventsOptions {
  signal: AbortSignal;
  onSseEvent?: (event: { event?: string; data: unknown }) => void;
}

const mocks = vi.hoisted(() => ({
  getBatch: vi.fn(),
  /** What the event stream sends before it stays open. */
  sent: [] as { event: string; data: unknown }[],
  events: vi.fn(),
}));

vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    batchesGetOptions: (options: { path: { batch_id: string } }) => ({
      queryKey: actual.batchesGetQueryKey(options),
      queryFn: () => mocks.getBatch(),
    }),
    batchesEvents: (options: EventsOptions) => {
      mocks.events(options);
      async function* stream() {
        for (const sent of mocks.sent) {
          options.onSseEvent?.(sent);
          yield sent.data;
        }
        await new Promise<void>((resolve) =>
          options.signal.addEventListener("abort", () => resolve(), {
            once: true,
          }),
        );
      }
      return Promise.resolve({ stream: stream() });
    },
    batchesRecordsListInfiniteOptions: (options: {
      path: { batch_id: string };
    }) => ({
      queryKey: actual.batchesRecordsListInfiniteQueryKey(options),
      queryFn: async () => ({
        success: true,
        data: {
          items: [
            batchRecord({
              position: 1,
              outcome: "created",
              communication_id: "k1",
            }),
            batchRecord({ position: 2, outcome: "pending" }),
          ],
          next_cursor: null,
        },
      }),
    }),
    campaignsListOptions: () => ({
      queryKey: ["campaigns"],
      queryFn: async () => ({ success: true, data: [] }),
    }),
    batchesCancelMutation: () => ({ mutationFn: vi.fn() }),
    batchesRetryMutation: () => ({ mutationFn: vi.fn() }),
  };
});

import { BatchDetail } from "./batch-detail";

const WORKING = batch({
  progress: progressOf({ pending: 3, created: 1 }),
});

function renderDetail(canIngest = true): QueryClient {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <BatchDetail batchId="b1" canIngest={canIngest} />
    </QueryClientProvider>,
  );
  return client;
}

function answer(shown: BatchOut) {
  mocks.getBatch.mockResolvedValue({ success: true, data: shown });
}

describe("BatchDetail", () => {
  beforeEach(() => {
    mocks.getBatch.mockReset();
    mocks.events.mockReset();
    mocks.sent = [];
    answer(WORKING);
  });

  it("heads the page with the batch's name, status, records, creator and time", async () => {
    renderDetail();

    const heading = await screen.findByTestId("batch-heading");
    expect(within(heading).getByTestId("batch-title")).toHaveTextContent(
      "November calls",
    );
    expect(within(heading).getByTestId("batch-status")).toHaveTextContent(
      "Processing",
    );
    expect(
      screen.getByText(
        `4 records · created by owner@lab.test · ${formatDate(WORKING.created_at)}`,
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Batches" })).toHaveAttribute(
      "href",
      "/batches",
    );
  });

  it("shows the summary, the progress and the records, and links the batch's communications", async () => {
    renderDetail();

    await screen.findByTestId("batch-heading");
    expect(screen.getByTestId("batch-summary")).toBeVisible();
    expect(screen.getByTestId("batch-count-pending")).toHaveTextContent("3");
    expect(
      await screen.findByRole("link", { name: "Open the communication" }),
    ).toHaveAttribute("href", "/communications/k1");
    expect(
      screen.getByRole("link", { name: "View the batch's communications" }),
    ).toHaveAttribute("href", "/communications?batch=b1");
  });

  it("follows the batch live and shows each snapshot as it arrives", async () => {
    mocks.sent = [
      {
        event: "progress",
        data: batch({ progress: progressOf({ pending: 1, created: 3 }) }),
      },
    ];
    renderDetail();

    await vi.waitFor(() =>
      expect(screen.getByTestId("batch-count-created")).toHaveTextContent("3"),
    );
    expect(screen.getByTestId("batch-follow")).toHaveAttribute(
      "data-follow",
      "stream",
    );
    expect(mocks.events).toHaveBeenCalledTimes(1);
  });

  it("offers members who may ingest the cancel while the batch works", async () => {
    renderDetail(true);

    expect(
      await screen.findByRole("button", { name: "Cancel batch" }),
    ).toBeInTheDocument();
  });

  it("offers members who may ingest the retry of a batch with failures, and no cancel once it has ended", async () => {
    answer(
      batch({
        status: "completed",
        completed_at: "2026-11-21T10:32:00Z",
        progress: progressOf({ created: 3, failed: 1 }, { scored: 3 }),
      }),
    );
    renderDetail(true);

    expect(
      await screen.findByRole("button", { name: "Retry failed records" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel batch" })).toBeNull();
  });

  it("offers no retry to members who may not ingest, nor for a batch with nothing failed", async () => {
    answer(
      batch({
        status: "completed",
        progress: progressOf({ created: 3, failed: 1 }, { scored: 3 }),
      }),
    );
    renderDetail(false);
    await screen.findByTestId("batch-heading");
    expect(
      screen.queryByRole("button", { name: "Retry failed records" }),
    ).toBeNull();
  });

  it("offers no retry while nothing has failed", async () => {
    renderDetail(true);

    await screen.findByRole("button", { name: "Cancel batch" });
    expect(
      screen.queryByRole("button", { name: "Retry failed records" }),
    ).toBeNull();
  });

  it("offers no cancel to members who may not ingest", async () => {
    renderDetail(false);

    await screen.findByTestId("batch-heading");
    expect(screen.queryByRole("button", { name: "Cancel batch" })).toBeNull();
  });

  it("offers no cancel once the batch has ended, and follows it no more", async () => {
    answer(
      batch({
        status: "completed",
        completed_at: "2026-11-21T10:32:00Z",
        progress: progressOf({ created: 4 }, { scored: 4 }),
      }),
    );
    renderDetail(true);

    await screen.findByTestId("batch-heading");
    expect(screen.queryByRole("button", { name: "Cancel batch" })).toBeNull();
    expect(screen.getByTestId("batch-follow")).toHaveAttribute(
      "data-follow",
      "none",
    );
    expect(mocks.events).not.toHaveBeenCalled();
  });

  it("says why a file could not be read", async () => {
    answer(
      batch({
        status: "failed",
        error: "Row 12 has 3 values; the header has 5",
        progress: progressOf(),
      }),
    );
    renderDetail();

    expect(await screen.findByTestId("batch-error")).toHaveTextContent(
      "Row 12 has 3 values; the header has 5",
    );
  });

  it("keeps the page, an open dialog included, when reading the batch again fails, and says so", async () => {
    const user = userEvent.setup();
    const client = renderDetail();
    await screen.findByTestId("batch-heading");
    await user.click(screen.getByRole("button", { name: "Cancel batch" }));
    await screen.findByTestId("cancel-batch-dialog");

    // A later read is refused: a 429, say, on a poll or a focus.
    mocks.getBatch.mockRejectedValue({
      success: false,
      error: {
        code: "rate_limited",
        title: "Too many requests",
        detail: "Slow down",
      },
    });
    await act(() =>
      client.refetchQueries({ queryKey: [{ _id: "batchesGet" }] }),
    );

    expect(await screen.findByTestId("batch-read-failed")).toHaveTextContent(
      "The batch could not be read again (Slow down); this page shows it as last read.",
    );
    expect(screen.getByTestId("batch-heading")).toBeVisible();
    expect(screen.getByTestId("cancel-batch-dialog")).toBeInTheDocument();
    expect(screen.getByTestId("batch-records")).toBeVisible();
  });

  it("announces what the batch came to once it settles, and nothing before", async () => {
    mocks.sent = [
      {
        event: "end",
        data: batch({
          status: "completed",
          progress: progressOf({ created: 3, rejected: 1 }, { scored: 3 }),
        }),
      },
    ];
    renderDetail();

    const announcement = await screen.findByTestId("batch-announcement");
    // An output element: a polite live region (role "status").
    expect(announcement.tagName).toBe("OUTPUT");
    await vi.waitFor(() =>
      expect(announcement).toHaveTextContent(
        "Completed: 3 created, 1 rejected.",
      ),
    );
  });

  it("says nothing while the batch works", async () => {
    renderDetail();

    expect(
      await screen.findByTestId("batch-announcement"),
    ).toBeEmptyDOMElement();
  });

  it("says when the batch cannot be found", async () => {
    mocks.getBatch.mockRejectedValue({
      success: false,
      error: {
        code: "not_found",
        title: "Not found",
        detail: "Batch not found",
      },
    });
    renderDetail();

    expect(await screen.findByText("Batch not found")).toBeInTheDocument();
  });
});

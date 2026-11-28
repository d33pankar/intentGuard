import {
  type BatchOut,
  batchesGetQueryKey,
  batchesRecordsListInfiniteQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import { Activity, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { STALE_AFTER } from "@/lib/api/invalidate";
import { batch, progressOf } from "@/test/batches";

/** What the hook hands the generated SSE function. */
interface EventsOptions {
  path: { batch_id: string };
  signal: AbortSignal;
  sseMaxRetryAttempts?: number;
  onSseEvent?: (event: {
    event?: string;
    data: unknown;
    retry?: number;
  }) => void;
  onSseError?: (error: unknown) => void;
}

/**
 * What a fake stream does next: send an event or a comment, close, fail
 * with a status, or let something else happen between two events.
 */
type Step =
  | { kind: "event"; event: "progress" | "end"; data: BatchOut }
  | { kind: "comment" }
  | { kind: "close" }
  | { kind: "fail"; status: string }
  | { kind: "meanwhile"; run: () => void };

/**
 * One connection to the fake event stream: the test pushes what the server
 * does next. Like the generated client, it calls `onSseEvent` for every
 * event, with its name and the retry delay in force, then yields its data;
 * a comment (a keepalive) reaches `onSseEvent` with no data and is not
 * yielded; a failure (an HTTP error status) calls `onSseError` and ends,
 * and a close ends it quietly.
 */
class FakeStream {
  readonly options: EventsOptions;
  /** The delay the stream's `retry:` line set; the client's default is 3 s. */
  retry = 3000;
  /** Whether the connection is over: closed, failed, or dropped by the page. */
  done = false;
  private readonly steps: Step[] = [];
  private wake: (() => void) | null = null;

  constructor(options: EventsOptions) {
    this.options = options;
  }

  push(...steps: Step[]): void {
    this.steps.push(...steps);
    this.wake?.();
  }

  progress(data: BatchOut): void {
    this.push({ kind: "event", event: "progress", data });
  }

  /** The API's last event, then the stream closes. */
  end(data: BatchOut): void {
    this.push({ kind: "event", event: "end", data }, { kind: "close" });
  }

  private next(): Promise<void> {
    return new Promise((resolve) => {
      this.wake = resolve;
      this.options.signal.addEventListener("abort", () => resolve(), {
        once: true,
      });
    });
  }

  async *stream(): AsyncGenerator<BatchOut> {
    try {
      while (!this.options.signal.aborted) {
        const step = this.steps.shift();
        if (step === undefined) {
          await this.next();
        } else if (step.kind === "event") {
          this.options.onSseEvent?.({
            event: step.event,
            data: step.data,
            retry: this.retry,
          });
          yield step.data;
        } else if (step.kind === "comment") {
          this.options.onSseEvent?.({ data: undefined, retry: this.retry });
        } else if (step.kind === "meanwhile") {
          step.run();
        } else {
          if (step.kind === "fail") {
            this.options.onSseError?.(new Error(`SSE failed: ${step.status}`));
          }
          return;
        }
      }
    } finally {
      this.done = true;
    }
  }
}

const mocks = vi.hoisted(() => ({
  getBatch: vi.fn(),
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
    batchesEvents: (options: EventsOptions) => mocks.events(options),
  };
});

import {
  FALLBACK_POLL_MS,
  MIN_RECONNECT_MS,
  RECONNECT_MS,
  RECORDS_REFRESH_MS,
  STREAM_RETRY_MAX_MS,
  STREAM_RETRY_MS,
  STREAM_SILENCE_MS,
  streamRetryDelay,
  useLiveBatch,
} from "./use-live-batch";

/** The batch as the hook keeps it, and how it follows it. */
function Probe({ batchId }: { batchId: string }) {
  const { batch: query, follow } = useLiveBatch(batchId);
  const current = query.data?.data;
  return (
    <p
      data-testid="probe"
      data-follow={follow}
      data-status={current?.status ?? ""}
      data-settled={current?.progress.settled ?? ""}
      data-scoring={current?.progress.scoring.pending ?? ""}
      data-error={query.isError ? "yes" : "no"}
    />
  );
}

const WORKING = batch({ progress: progressOf({ pending: 4 }) });
const HALFWAY = batch({
  progress: progressOf({ pending: 2, created: 1, rejected: 1 }),
});
const DONE = batch({
  status: "completed",
  completed_at: "2026-11-21T10:32:00Z",
  progress: progressOf(
    { created: 2, duplicate: 1, rejected: 1 },
    { scored: 2 },
  ),
});

/** Four records, `n` of them created and the rest pending. */
function settled(n: number): BatchOut {
  return batch({ progress: progressOf({ pending: 4 - n, created: n }) });
}

/** Cancelled with two communications created, `scoring` of them still to score. */
function cancelled(scoring: number): BatchOut {
  return batch({
    status: "cancelled",
    cancelled_at: "2026-11-21T10:31:00Z",
    progress: progressOf(
      { created: 2, cancelled: 2 },
      { pending: scoring, scored: 2 - scoring },
    ),
  });
}

/** The records list as the batch's page reads it. */
const RECORDS = batchesRecordsListInfiniteQueryKey({
  path: { batch_id: "b1" },
  query: { outcome: null, limit: 200 },
});

let client: QueryClient;
let streams: FakeStream[];

function tree(mode: "visible" | "hidden" = "visible"): ReactNode {
  return (
    <QueryClientProvider client={client}>
      <Activity mode={mode}>
        <Probe batchId="b1" />
      </Activity>
    </QueryClientProvider>
  );
}

function renderProbe() {
  return render(tree());
}

function probe(): HTMLElement {
  return screen.getByTestId("probe");
}

async function connected(count = 1): Promise<FakeStream> {
  await vi.waitFor(() => expect(streams).toHaveLength(count));
  return streams[count - 1];
}

/** One cached query per operation a batch's end leaves stale. */
function seedFinishedLists(): void {
  for (const id of STALE_AFTER.batchFinished) {
    client.setQueryData([{ _id: id, query: { limit: 50 } }], { data: null });
  }
}

function staleIds(): string[] {
  return client
    .getQueryCache()
    .getAll()
    .filter((query) => query.state.isInvalidated)
    .map((query) => (query.queryKey[0] as { _id: string })._id);
}

/** Shows or hides the tab, as the browser does. */
function setTabVisibility(state: DocumentVisibilityState): void {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => state,
  });
  document.dispatchEvent(new Event("visibilitychange"));
}

/** The calls a spy on `invalidateQueries` saw: their filters first. */
interface InvalidateSpy {
  mock: { calls: unknown[][] };
}

/** How often the records list was marked stale, the list a page reads being one of them. */
function recordRefreshes(spy: InvalidateSpy): number {
  return spy.mock.calls.filter(([filters]) => {
    const key = (filters as { queryKey?: [{ _id?: string }] } | undefined)
      ?.queryKey;
    return key?.[0]?._id === "batchesRecordsList";
  }).length;
}

describe("useLiveBatch", () => {
  beforeEach(() => {
    client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    streams = [];
    mocks.getBatch.mockReset();
    mocks.getBatch.mockResolvedValue({ success: true, data: WORKING });
    mocks.events.mockReset();
    mocks.events.mockImplementation(async (options: EventsOptions) => {
      const fake = new FakeStream(options);
      streams.push(fake);
      return { stream: fake.stream() };
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    Reflect.deleteProperty(document, "visibilityState");
  });

  it("follows a live batch's stream and writes each snapshot into its query, in the envelope the query reads", async () => {
    renderProbe();
    const stream = await connected();
    expect(stream.options.path).toEqual({ batch_id: "b1" });
    // A failure falls back to polling instead of the client's endless retries.
    expect(stream.options.sseMaxRetryAttempts).toBe(1);
    expect(probe()).toHaveAttribute("data-follow", "stream");

    stream.progress(HALFWAY);

    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-settled", "2"),
    );
    expect(
      client.getQueryData(batchesGetQueryKey({ path: { batch_id: "b1" } })),
    ).toEqual({ success: true, data: HALFWAY });
    // The stream brings every change: the batch is read once.
    expect(mocks.getBatch).toHaveBeenCalledTimes(1);
  });

  it("stops at the end, closes the stream and marks what the batch changed stale, once", async () => {
    seedFinishedLists();
    renderProbe();
    const stream = await connected();
    stream.progress(HALFWAY);
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-settled", "2"),
    );
    expect(staleIds()).toEqual([]);

    stream.end(DONE);

    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-status", "completed"),
    );
    expect(probe()).toHaveAttribute("data-follow", "none");
    await vi.waitFor(() =>
      expect(new Set(staleIds())).toEqual(new Set(STALE_AFTER.batchFinished)),
    );
    expect(stream.done).toBe(true);
    // A settled batch is not followed again.
    await act(() => client.refetchQueries());
    expect(streams).toHaveLength(1);
  });

  it("opens no stream for a batch already settled, and leaves every list alone", async () => {
    mocks.getBatch.mockResolvedValue({ success: true, data: DONE });
    seedFinishedLists();
    renderProbe();

    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-status", "completed"),
    );
    expect(probe()).toHaveAttribute("data-follow", "none");
    expect(mocks.events).not.toHaveBeenCalled();
    expect(staleIds()).toEqual([]);
  });

  it("follows a cancelled batch until the communications it created are scored", async () => {
    mocks.getBatch.mockResolvedValue({ success: true, data: cancelled(2) });
    seedFinishedLists();
    renderProbe();
    const stream = await connected();
    expect(probe()).toHaveAttribute("data-follow", "stream");

    stream.progress(cancelled(1));
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-scoring", "1"),
    );
    // Cancelled, but its communications still change what other screens show.
    expect(staleIds()).toEqual([]);

    stream.end(cancelled(0));

    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-follow", "none"),
    );
    await vi.waitFor(() =>
      expect(new Set(staleIds())).toEqual(new Set(STALE_AFTER.batchFinished)),
    );
    expect(streams).toHaveLength(1);
  });

  it("trusts the API's end even where the batch looks live, and follows it no more", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    seedFinishedLists();
    renderProbe();
    const stream = await connected();

    // A status this client does not know yet would look live for ever.
    stream.end(cancelled(1));

    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-follow", "none"),
    );
    await vi.waitFor(() =>
      expect(new Set(staleIds())).toEqual(new Set(STALE_AFTER.batchFinished)),
    );
    await act(() => vi.advanceTimersByTimeAsync(RECONNECT_MS * 3));
    expect(streams).toHaveLength(1);
    expect(mocks.getBatch).toHaveBeenCalledTimes(1);
  });

  it("follows the batch again when a retry puts it back to processing after its end", async () => {
    seedFinishedLists();
    renderProbe();
    const first = await connected();
    first.end(DONE);
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-follow", "none"),
    );
    await vi.waitFor(() =>
      expect(new Set(staleIds())).toEqual(new Set(STALE_AFTER.batchFinished)),
    );
    seedFinishedLists();

    // A retry answers with the batch processing again, written into its query.
    act(() => {
      client.setQueryData(batchesGetQueryKey({ path: { batch_id: "b1" } }), {
        success: true,
        data: batch({
          progress: progressOf(
            { pending: 1, created: 2, duplicate: 1 },
            { scored: 2 },
          ),
        }),
      });
    });

    const second = await connected(2);
    expect(probe()).toHaveAttribute("data-follow", "stream");
    expect(staleIds()).toEqual([]);
    // It completes again: the page stops following, and what it changed is stale once more.
    second.end(DONE);
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-follow", "none"),
    );
    await vi.waitFor(() =>
      expect(new Set(staleIds())).toEqual(new Set(STALE_AFTER.batchFinished)),
    );
    expect(streams).toHaveLength(2);
  });

  it("follows a batch that was complete when the page opened once a retry reopens it", async () => {
    mocks.getBatch.mockResolvedValue({ success: true, data: DONE });
    renderProbe();
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-status", "completed"),
    );
    expect(mocks.events).not.toHaveBeenCalled();

    act(() => {
      client.setQueryData(batchesGetQueryKey({ path: { batch_id: "b1" } }), {
        success: true,
        data: batch({ progress: progressOf({ pending: 1, created: 3 }) }),
      });
    });

    const stream = await connected();
    expect(probe()).toHaveAttribute("data-follow", "stream");
    stream.progress(HALFWAY);
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-settled", "2"),
    );
  });

  it("ends at the status the end event carries, and follows again when an older read lands after it", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderProbe();
    const first = await connected();

    first.push(
      { kind: "event", event: "end", data: DONE },
      // A read sent before the end (the retry's invalidation, say) answers late.
      {
        kind: "meanwhile",
        run: () =>
          client.setQueryData(
            batchesGetQueryKey({ path: { batch_id: "b1" } }),
            {
              success: true,
              data: HALFWAY,
            },
          ),
      },
      { kind: "close" },
    );

    // The cache says processing again: the batch is followed, not left as it was.
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-status", "processing"),
    );
    expect(probe()).toHaveAttribute("data-follow", "stream");
    await act(() => vi.advanceTimersByTimeAsync(RECONNECT_MS));
    const second = await connected(2);
    second.end(DONE);

    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-status", "completed"),
    );
    expect(probe()).toHaveAttribute("data-follow", "none");
    await act(() => vi.advanceTimersByTimeAsync(RECONNECT_MS * 3));
    expect(streams).toHaveLength(2);
  });

  it("goes back to the stream at once when a retry reopens a batch it was polling", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mocks.getBatch
      .mockResolvedValueOnce({ success: true, data: WORKING })
      .mockResolvedValue({ success: true, data: DONE });
    renderProbe();
    const first = await connected();
    first.push({ kind: "fail", status: "502 Bad Gateway" });
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-follow", "poll"),
    );
    // A poll finds the batch complete.
    await act(() => vi.advanceTimersByTimeAsync(FALLBACK_POLL_MS));
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-follow", "none"),
    );

    // A retry reopens it: the stream, not polling, and without the backoff.
    act(() => {
      client.setQueryData(batchesGetQueryKey({ path: { batch_id: "b1" } }), {
        success: true,
        data: batch({ progress: progressOf({ pending: 1, created: 3 }) }),
      });
    });

    await connected(2);
    expect(probe()).toHaveAttribute("data-follow", "stream");
    const reads = mocks.getBatch.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(FALLBACK_POLL_MS * 3));
    expect(mocks.getBatch).toHaveBeenCalledTimes(reads);
  });

  it("aborts the stream when the page goes", async () => {
    const { unmount } = renderProbe();
    const stream = await connected();
    expect(stream.options.signal.aborted).toBe(false);

    unmount();

    expect(stream.options.signal.aborted).toBe(true);
  });

  it("follows the batch again after the API closes a stream with the batch still live, as its retry says", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderProbe();
    const first = await connected();
    first.retry = 2000;
    first.progress(HALFWAY);
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-settled", "2"),
    );
    // Five minutes on, the API closes the stream without an end event.
    first.push({ kind: "close" });

    // The client gives up at a normal close: the hook waits as asked, then reopens.
    await act(() => vi.advanceTimersByTimeAsync(1500));
    expect(streams).toHaveLength(1);
    await act(() => vi.advanceTimersByTimeAsync(500));
    const second = await connected(2);
    expect(probe()).toHaveAttribute("data-follow", "stream");
    second.end(DONE);

    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-status", "completed"),
    );
    expect(streams).toHaveLength(2);
    expect(mocks.getBatch).toHaveBeenCalledTimes(1);
  });

  it("waits at least a second before reopening, whatever retry the stream set", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderProbe();
    const first = await connected();
    first.retry = 0;
    first.progress(HALFWAY);
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-settled", "2"),
    );

    first.push({ kind: "close" });
    await vi.waitFor(() => expect(first.done).toBe(true));
    await act(() => vi.advanceTimersByTimeAsync(MIN_RECONNECT_MS - 300));
    expect(streams).toHaveLength(1);
    await act(() => vi.advanceTimersByTimeAsync(300));
    await connected(2);
  });

  it("drops a stream that falls silent, and opens another", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderProbe();
    const first = await connected();
    first.progress(HALFWAY);
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-settled", "2"),
    );

    // A half-open socket after sleep: nothing arrives, not even a keepalive.
    await act(() => vi.advanceTimersByTimeAsync(STREAM_SILENCE_MS));
    expect(first.options.signal.aborted).toBe(true);
    await act(() => vi.advanceTimersByTimeAsync(MIN_RECONNECT_MS));

    const second = await connected(2);
    expect(second.options.signal.aborted).toBe(false);
    expect(probe()).toHaveAttribute("data-follow", "stream");
  });

  it("keeps a quiet stream whose keepalives arrive", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderProbe();
    const stream = await connected();
    stream.progress(HALFWAY);
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-settled", "2"),
    );

    // The API's comment every 15 s while the batch does not change.
    for (let i = 0; i < 6; i += 1) {
      await act(() => vi.advanceTimersByTimeAsync(15_000));
      stream.push({ kind: "comment" });
    }

    expect(stream.options.signal.aborted).toBe(false);
    expect(streams).toHaveLength(1);
  });

  it("closes the stream while the tab is hidden, and opens it again when it shows", async () => {
    renderProbe();
    const first = await connected();

    act(() => setTabVisibility("hidden"));

    expect(first.options.signal.aborted).toBe(true);
    expect(streams).toHaveLength(1);

    act(() => setTabVisibility("visible"));

    const second = await connected(2);
    expect(second.options.signal.aborted).toBe(false);
    second.progress(HALFWAY);
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-settled", "2"),
    );
  });

  it.each([
    "429 Too Many Requests",
    "502 Bad Gateway",
  ])("falls back to reading the batch every few seconds when the stream fails with %s, until it settles", async (status) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mocks.getBatch
      .mockResolvedValueOnce({ success: true, data: WORKING })
      .mockResolvedValueOnce({ success: true, data: HALFWAY })
      .mockResolvedValue({ success: true, data: DONE });
    renderProbe();
    const stream = await connected();

    stream.push({ kind: "fail", status });

    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-follow", "poll"),
    );
    await act(() => vi.advanceTimersByTimeAsync(FALLBACK_POLL_MS));
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-settled", "2"),
    );
    await act(() => vi.advanceTimersByTimeAsync(FALLBACK_POLL_MS));
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-status", "completed"),
    );
    expect(mocks.getBatch).toHaveBeenCalledTimes(3);

    // Settled: nothing is read again, and the stream is not tried again.
    await act(() => vi.advanceTimersByTimeAsync(STREAM_RETRY_MS * 2));
    expect(mocks.getBatch).toHaveBeenCalledTimes(3);
    expect(streams).toHaveLength(1);
  });

  it("tries the stream again after polling a while, and stays on it once it works", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderProbe();
    const first = await connected();

    // The API restarts: one failure.
    first.push({ kind: "fail", status: "502 Bad Gateway" });
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-follow", "poll"),
    );
    await act(() => vi.advanceTimersByTimeAsync(STREAM_RETRY_MS));

    const second = await connected(2);
    expect(probe()).toHaveAttribute("data-follow", "stream");
    second.progress(HALFWAY);
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-settled", "2"),
    );
    const reads = mocks.getBatch.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(FALLBACK_POLL_MS * 5));
    // Back on the stream: no polling.
    expect(mocks.getBatch).toHaveBeenCalledTimes(reads);
  });

  it("waits longer before each try of a stream that keeps failing", () => {
    expect(streamRetryDelay(1)).toBe(STREAM_RETRY_MS);
    expect(streamRetryDelay(2)).toBe(STREAM_RETRY_MS * 2);
    expect(streamRetryDelay(3)).toBe(STREAM_RETRY_MS * 4);
    expect(streamRetryDelay(20)).toBe(STREAM_RETRY_MAX_MS);
  });

  it("stops polling a batch it may no longer read, and only tries the stream again later", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderProbe();
    const first = await connected();
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-status", "processing"),
    );
    // The member was removed: the stream is refused, then every read.
    mocks.getBatch.mockRejectedValue({
      success: false,
      error: { code: "forbidden", title: "Forbidden", detail: "Not a member" },
    });
    first.push({ kind: "fail", status: "403 Forbidden" });
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-follow", "poll"),
    );
    await act(() => vi.advanceTimersByTimeAsync(FALLBACK_POLL_MS));
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-error", "yes"),
    );
    const reads = mocks.getBatch.mock.calls.length;

    // Until the stream's next try, nothing is read: the batch it last read stays.
    await act(() =>
      vi.advanceTimersByTimeAsync(STREAM_RETRY_MS - FALLBACK_POLL_MS - 1000),
    );
    expect(mocks.getBatch).toHaveBeenCalledTimes(reads);
    expect(probe()).toHaveAttribute("data-status", "processing");
    expect(streams).toHaveLength(1);

    // The try is refused too: the next waits twice as long.
    await act(() => vi.advanceTimersByTimeAsync(1000));
    const second = await connected(2);
    second.push({ kind: "fail", status: "403 Forbidden" });
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-follow", "poll"),
    );
    await act(() => vi.advanceTimersByTimeAsync(STREAM_RETRY_MS * 2 - 1000));
    expect(streams).toHaveLength(2);
    expect(mocks.getBatch).toHaveBeenCalledTimes(reads);
    await act(() => vi.advanceTimersByTimeAsync(1000));
    await connected(3);
  });

  it("reads the records list again as records settle, at most every five seconds", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    client.setQueryData(RECORDS, { pages: [{}], pageParams: [{}] });
    const invalidate = vi.spyOn(client, "invalidateQueries");
    renderProbe();
    const stream = await connected();
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-settled", "0"),
    );

    stream.progress(HALFWAY);
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-settled", "2"),
    );
    stream.progress(
      batch({ progress: progressOf({ pending: 1, created: 2, rejected: 1 }) }),
    );
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-settled", "3"),
    );
    expect(recordRefreshes(invalidate)).toBe(0);

    await act(() => vi.advanceTimersByTimeAsync(RECORDS_REFRESH_MS));

    // Both moves, in one read of this batch's records.
    expect(recordRefreshes(invalidate)).toBe(1);
    expect(client.getQueryState(RECORDS)?.isInvalidated).toBe(true);
  });

  it("leaves a records list of many pages for the batch's end", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    // Three pages of 200 loaded: reading them again every 5 s would spend the read budget.
    client.setQueryData(RECORDS, {
      pages: [{}, {}, {}],
      pageParams: [{}, "c2", "c3"],
    });
    renderProbe();
    const stream = await connected();
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-settled", "0"),
    );

    stream.progress(HALFWAY);
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-settled", "2"),
    );
    await act(() => vi.advanceTimersByTimeAsync(RECORDS_REFRESH_MS));
    expect(client.getQueryState(RECORDS)?.isInvalidated).toBe(false);

    stream.end(DONE);

    await vi.waitFor(() =>
      expect(client.getQueryState(RECORDS)?.isInvalidated).toBe(true),
    );
  });

  it("closes the stream while Activity hides the page, then follows the batch and its records again", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    client.setQueryData(RECORDS, { pages: [{}], pageParams: [{}] });
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const view = render(tree("visible"));
    const first = await connected(1);
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-settled", "0"),
    );

    // Records settle: a refresh is due in five seconds.
    first.progress(settled(2));
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-settled", "2"),
    );

    // The member opens the batch's communications: Next hides the page.
    view.rerender(tree("hidden"));
    expect(first.options.signal.aborted).toBe(true);
    await act(() => vi.advanceTimersByTimeAsync(RECORDS_REFRESH_MS * 2));
    expect(recordRefreshes(invalidate)).toBe(0);

    // Back: the stream is followed again, and the refresh that was due runs.
    view.rerender(tree("visible"));
    const second = await connected(2);
    second.progress(settled(3));
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-settled", "3"),
    );
    await act(() => vi.advanceTimersByTimeAsync(RECORDS_REFRESH_MS));
    expect(recordRefreshes(invalidate)).toBe(1);

    // And records that settle afterwards are followed as before.
    second.progress(settled(4));
    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-settled", "4"),
    );
    await act(() => vi.advanceTimersByTimeAsync(RECORDS_REFRESH_MS));
    expect(recordRefreshes(invalidate)).toBe(2);
  });

  it("gives up a stream that closes without sending the batch", async () => {
    renderProbe();
    const stream = await connected();

    stream.push({ kind: "close" });

    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-follow", "poll"),
    );
    expect(streams).toHaveLength(1);
  });

  it("ignores a snapshot of another batch", async () => {
    renderProbe();
    const stream = await connected();

    stream.progress(batch({ id: "b2", progress: progressOf({ created: 4 }) }));
    stream.progress(HALFWAY);

    await vi.waitFor(() =>
      expect(probe()).toHaveAttribute("data-settled", "2"),
    );
    expect(probe()).toHaveAttribute("data-status", "processing");
  });
});

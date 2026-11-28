"use client";

import {
  type BatchesGetResponse,
  type BatchOut,
  batchesEvents,
  batchesGetOptions,
  batchesGetQueryKey,
} from "@intentguard/api-client";
import {
  type QueryClient,
  type UseQueryResult,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { invalidateAfter, type OperationId } from "@/lib/api/invalidate";
import { isLive, refreshesLive } from "@/lib/batches";

/** How often the batch is read while its event stream is down. */
export const FALLBACK_POLL_MS = 3000;

/**
 * How long the page polls after a stream failed before it tries the stream
 * again; the wait doubles after each failure in a row, up to
 * `STREAM_RETRY_MAX_MS`.
 */
export const STREAM_RETRY_MS = 30_000;
export const STREAM_RETRY_MAX_MS = 5 * 60_000;

/** The wait before reopening a stream the API closed, unless the stream set its own (`retry:`). */
export const RECONNECT_MS = 3000;

/** The shortest wait before reopening a stream, whatever a stream asks. */
export const MIN_RECONNECT_MS = 1000;

/**
 * How long a stream may stay silent before it is taken for dead and opened
 * again. The API sends the batch whenever it changes and a comment every
 * 15 seconds otherwise, so only a socket left half-open (by sleep or a
 * change of network) is silent this long.
 */
export const STREAM_SILENCE_MS = 45_000;

/**
 * The longest a batch's records list lags behind its progress while records
 * settle: it is read again at most this often, and only when they moved.
 */
export const RECORDS_REFRESH_MS = 5000;

const RECORDS: OperationId = "batchesRecordsList";

/**
 * How the page follows the batch: its event stream, polling while the
 * stream is down, or neither, once nothing about the batch changes.
 */
export type Follow = "stream" | "poll" | "none";

/** How following stopped: the batch settled, a stream failed, or the page left (or was hidden). */
type StreamEnd = "settled" | "failed" | "aborted";

interface StreamHandlers {
  /** Each snapshot of the batch. */
  onBatch: (batch: BatchOut) => void;
  /** The API's `end`, with the status the batch ended at. */
  onEnd: (status: string) => void;
  /** A connection delivered the batch: the stream works. */
  onConnected: () => void;
  /** Whether the cached batch may still change. */
  stillLive: () => boolean;
}

function isBatchOf(batchId: string, value: unknown): value is BatchOut {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const candidate = value as Partial<Record<keyof BatchOut, unknown>>;
  return (
    candidate.id === batchId &&
    typeof candidate.status === "string" &&
    typeof candidate.progress === "object" &&
    candidate.progress !== null
  );
}

/** Resolves after `ms`, or at once when the page leaves. */
function pause(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener(
      "abort",
      () => {
        clearTimeout(timer);
        resolve();
      },
      { once: true },
    );
  });
}

/** Calls `onSilent` once `ms` pass without `heard()`. */
function watchdog(
  ms: number,
  onSilent: () => void,
): { heard: () => void; stop: () => void } {
  let timer = setTimeout(onSilent, ms);
  return {
    heard: () => {
      clearTimeout(timer);
      timer = setTimeout(onSilent, ms);
    },
    stop: () => clearTimeout(timer),
  };
}

/**
 * Follows the batch's event stream (`batches_events`), one connection after
 * another, handing every snapshot to `onBatch`.
 *
 * - An `end` event means nothing about the batch changes any more, at the
 *   status it carries: done, unless the cached batch moved on meanwhile
 *   (`stillLive`).
 * - The API closes a stream after `end` or five minutes, and the generated
 *   client stops at a normal close: while the cached batch is still live,
 *   another is opened after the stream's `retry:` (at least
 *   `MIN_RECONNECT_MS`).
 * - A connection that hears nothing, not even a keepalive comment, for
 *   `STREAM_SILENCE_MS` is dropped and another opened.
 * - A connection that fails (an HTTP error, 429 `rate_limited` included, or
 *   the network), or closes without sending the batch, ends the following:
 *   the caller polls instead.
 */
async function followStream(
  batchId: string,
  signal: AbortSignal,
  handlers: StreamHandlers,
): Promise<StreamEnd> {
  while (!signal.aborted) {
    const connection = new AbortController();
    const leave = () => connection.abort();
    signal.addEventListener("abort", leave, { once: true });
    const seen = {
      ended: false,
      failed: false,
      silent: false,
      snapshots: 0,
      retry: RECONNECT_MS,
    };
    const watch = watchdog(STREAM_SILENCE_MS, () => {
      seen.silent = true;
      connection.abort();
    });
    try {
      const { stream } = await batchesEvents({
        path: { batch_id: batchId },
        signal: connection.signal,
        // One attempt: the generated client would otherwise retry for ever.
        sseMaxRetryAttempts: 1,
        onSseError: () => {
          seen.failed = true;
        },
        // Every event and every comment, the keepalives included.
        onSseEvent: (event) => {
          watch.heard();
          if (event.retry !== undefined) {
            seen.retry = Math.max(event.retry, MIN_RECONNECT_MS);
          }
          if (event.event === "end") {
            seen.ended = true;
            if (isBatchOf(batchId, event.data)) {
              handlers.onEnd(event.data.status);
            }
          }
        },
      });
      for await (const data of stream) {
        if (isBatchOf(batchId, data)) {
          if (seen.snapshots === 0) {
            handlers.onConnected();
          }
          seen.snapshots += 1;
          handlers.onBatch(data);
        }
      }
    } catch {
      seen.failed = true;
    } finally {
      watch.stop();
      signal.removeEventListener("abort", leave);
    }
    if (signal.aborted) {
      return "aborted";
    }
    if (seen.silent && !seen.ended) {
      await pause(MIN_RECONNECT_MS, signal);
      continue;
    }
    if (!seen.ended && (seen.failed || seen.snapshots === 0)) {
      return "failed";
    }
    // After `end` too: a read that landed meanwhile may hold an older status.
    if (!handlers.stillLive()) {
      return "settled";
    }
    await pause(seen.retry, signal);
  }
  return "aborted";
}

/** The batch's query data as last written, in the envelope the query reads. */
function cachedBatch(
  queryClient: QueryClient,
  batchId: string,
): BatchOut | null {
  const cached = queryClient.getQueryData<BatchesGetResponse>(
    batchesGetQueryKey({ path: { batch_id: batchId } }),
  );
  return cached?.data ?? null;
}

/** Replaces the batch's query data with a snapshot, in the envelope the query reads. */
function writeSnapshot(
  queryClient: QueryClient,
  batchId: string,
  batch: BatchOut,
): void {
  queryClient.setQueryData<BatchesGetResponse>(
    batchesGetQueryKey({ path: { batch_id: batchId } }),
    (cached) => ({ ...cached, success: true, data: batch }),
  );
}

/** How long to poll before trying the stream again, after `failures` failures in a row. */
export function streamRetryDelay(failures: number): number {
  return Math.min(
    STREAM_RETRY_MS * 2 ** Math.max(failures - 1, 0),
    STREAM_RETRY_MAX_MS,
  );
}

function subscribeToVisibility(onChange: () => void): () => void {
  document.addEventListener("visibilitychange", onChange);
  return () => document.removeEventListener("visibilitychange", onChange);
}

/**
 * Whether the page is in view. A hidden tab keeps no stream open: each one
 * costs the API a thread and a read a second, and a member may hold ten.
 */
function useDocumentVisible(): boolean {
  return useSyncExternalStore(
    subscribeToVisibility,
    () => document.visibilityState !== "hidden",
    () => true,
  );
}

/**
 * Once the page has watched the batch settle (ended, and a cancelled one's
 * communications scored), its records' final outcomes and everything they
 * changed on other screens are stale; a batch already settled when the page
 * opened changed nothing.
 */
function useStaleOnceBatchSettles(active: boolean): void {
  const queryClient = useQueryClient();
  const sawActive = useRef(false);
  useEffect(() => {
    if (active) {
      sawActive.current = true;
    } else if (sawActive.current) {
      sawActive.current = false;
      invalidateAfter(queryClient, "batchFinished");
    }
  }, [active, queryClient]);
}

/**
 * While the batch is live, its records list is read again when its records
 * have moved, at most every `RECORDS_REFRESH_MS`: a busy batch settles
 * records every second. Reading an infinite list again reads every page it
 * holds, so a list of more than `LIVE_REFRESH_PAGES` waits for the batch to
 * settle. A refresh due when Activity hides the page runs once it is shown.
 */
function useRecordsFollowProgress(
  batchId: string,
  settled: number | undefined,
  active: boolean,
): void {
  const queryClient = useQueryClient();
  const lastSettled = useRef(settled);
  const due = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => {
    if (
      settled !== undefined &&
      lastSettled.current !== undefined &&
      settled !== lastSettled.current
    ) {
      due.current = true;
    }
    lastSettled.current = settled;
    if (!due.current || !active || timer.current !== null) {
      return;
    }
    timer.current = setTimeout(() => {
      timer.current = null;
      due.current = false;
      queryClient.invalidateQueries({
        queryKey: [{ _id: RECORDS, path: { batch_id: batchId } }],
        predicate: (query) =>
          refreshesLive(
            query.state.data as { pages?: readonly unknown[] } | undefined,
          ),
      });
    }, RECORDS_REFRESH_MS);
  }, [batchId, settled, active, queryClient]);
  // Cleared when the page goes, or when Activity hides it: refs survive
  // hiding, so the timer is forgotten too, or no refresh would follow.
  useEffect(
    () => () => {
      if (timer.current !== null) {
        clearTimeout(timer.current);
        timer.current = null;
      }
    },
    [],
  );
}

/** The batch's query, and how the page keeps it current. */
export interface LiveBatch {
  batch: UseQueryResult<BatchesGetResponse>;
  follow: Follow;
}

/**
 * A batch, kept current while it is live (slice 3.1): the API's event
 * stream writes each snapshot into the `batchesGet` query, so the page
 * renders it like any read. The stream is closed when the page goes, when
 * Activity hides it and while the tab is hidden, and opened again when it
 * shows. While the stream is down the batch is read every
 * `FALLBACK_POLL_MS`, until a read is refused (access lost, a session
 * ended), and the stream is tried again after `streamRetryDelay`. A batch
 * that becomes live again on the page (a retry puts a completed batch back
 * to processing) is followed again.
 */
export function useLiveBatch(batchId: string): LiveBatch {
  const queryClient = useQueryClient();
  const visible = useDocumentVisible();
  const [mode, setMode] = useState<"stream" | "poll">("stream");
  // The status the API's `end` came with: nothing changes while the batch
  // keeps it. A retry moves a completed batch back to processing, and the
  // page follows it again. The ref serves the stream, the state the page.
  const [endedStatus, setEndedStatus] = useState<string | null>(null);
  const endedWith = useRef<string | null>(null);
  const failures = useRef(0);
  const batch = useQuery({
    ...batchesGetOptions({ path: { batch_id: batchId } }),
    refetchInterval: (query) => {
      const cached = query.state.data?.data;
      const polling = mode === "poll" && query.state.status !== "error";
      return polling &&
        cached &&
        cached.status !== endedStatus &&
        isLive(cached)
        ? FALLBACK_POLL_MS
        : false;
    },
  });
  const current = batch.data?.data ?? null;
  const active =
    current !== null && current.status !== endedStatus && isLive(current);

  useEffect(() => {
    if (!active || !visible || mode !== "stream") {
      return;
    }
    const controller = new AbortController();
    followStream(batchId, controller.signal, {
      onBatch: (snapshot) => writeSnapshot(queryClient, batchId, snapshot),
      onEnd: (status) => {
        endedWith.current = status;
        setEndedStatus(status);
      },
      onConnected: () => {
        failures.current = 0;
      },
      stillLive: () => {
        const cached = cachedBatch(queryClient, batchId);
        return (
          cached !== null &&
          cached.status !== endedWith.current &&
          isLive(cached)
        );
      },
    }).then((end) => {
      if (end === "failed") {
        failures.current += 1;
        setMode("poll");
      }
    });
    return () => controller.abort();
  }, [batchId, active, visible, mode, queryClient]);

  // A batch that settled starts afresh on its stream if it is ever live
  // again (a retry); the failures in a row are kept for the backoff.
  useEffect(() => {
    if (!active) {
      setMode("stream");
    }
  }, [active]);

  useEffect(() => {
    if (!active || mode !== "poll") {
      return;
    }
    const timer = setTimeout(
      () => setMode("stream"),
      streamRetryDelay(failures.current),
    );
    return () => clearTimeout(timer);
  }, [active, mode]);

  useStaleOnceBatchSettles(active);
  useRecordsFollowProgress(batchId, current?.progress.settled, active);

  return { batch, follow: active ? mode : "none" };
}

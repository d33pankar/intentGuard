"use client";

import { inboxScanMutation, orgsCurrentOptions } from "@intentguard/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLayoutEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { problemCode, problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import { formatDate } from "@/lib/format";
import { useHydrated } from "@/lib/hydration";
import {
  latestScan,
  readAgo,
  SCAN_POLL_MS,
  type ScanRequest,
  scanNotice,
} from "@/lib/inbox";
import type { ScanWatch } from "./use-scan-watch";

interface InboxScanProps {
  /** The last scan the page knows, or null. */
  scannedAt: string | null;
  /** Whether this member may ask for a scan now: a manager, with the inbox on. */
  canScan: boolean;
  watch: ScanWatch;
  /** The API refused a scan because the inbox is off: someone turned it off elsewhere. */
  onInboxOff: (message: string) => void;
}

/**
 * The last scan, and a scan asked for now (ADR-0027). The scan runs in the
 * worker: while the card watches for it the last scan is read again, and
 * the notice follows it, from queued to finished, or still waiting when
 * the watch ends first.
 */
export function InboxScan({
  scannedAt,
  canScan,
  watch,
  onInboxOff,
}: InboxScanProps) {
  const queryClient = useQueryClient();
  const [request, setRequest] = useState<ScanRequest | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  // Activity keeps state when Next hides the page: a scan's answer is not news later.
  useLayoutEffect(
    () => () => {
      setRequest(null);
      setFailure(null);
    },
    [],
  );
  // The page may bring a later scan after the watch (a refresh): the later wins.
  const current = useQuery({
    ...orgsCurrentOptions(),
    enabled: watch.watching,
    refetchInterval: watch.watching ? SCAN_POLL_MS : false,
  });
  const latest = latestScan(current.data?.data?.inbox_scanned_at, scannedAt);

  const scan = useMutation({
    ...inboxScanMutation(),
    onSuccess: (answer) => {
      setRequest({ queued: answer.data?.queued ?? false, baseline: latest });
      watch.start();
      invalidateAfter(queryClient, "inboxScanRequested");
    },
    onError: (error) => {
      if (problemCode(error) === "inbox_disabled") {
        onInboxOff(problemMessage(error));
        return;
      }
      setFailure(problemMessage(error));
    },
  });

  return (
    <div className="space-y-2 text-sm">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <LastScan at={latest} />
        {canScan ? (
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              setRequest(null);
              setFailure(null);
              scan.mutate({});
            }}
            disabled={scan.isPending}
          >
            {scan.isPending ? "Asking…" : "Scan now"}
          </Button>
        ) : null}
        <output
          className="text-muted-foreground"
          data-testid="inbox-scan-notice"
        >
          {request ? scanNotice(request, latest, watch.watching) : null}
        </output>
      </div>
      {failure ? (
        <p
          className="text-destructive"
          role="alert"
          data-testid="inbox-scan-error"
        >
          {failure}
        </p>
      ) : null}
    </div>
  );
}

/**
 * When the inbox was last scanned: how long ago and the local time, which
 * depend on the reader's clock, locale and time zone, so the server sends
 * only the `<time>` and the browser writes them once it has hydrated.
 */
function LastScan({ at }: { at: string | null }) {
  const hydrated = useHydrated();
  if (at === null) {
    return <p data-testid="inbox-scanned">Not scanned yet</p>;
  }
  return (
    <p data-testid="inbox-scanned">
      {hydrated ? (
        <>
          Last scan {readAgo(at, Date.now())} (
          <time dateTime={at}>{formatDate(at)}</time>)
        </>
      ) : (
        <>
          Last scan <time dateTime={at} />
        </>
      )}
    </p>
  );
}

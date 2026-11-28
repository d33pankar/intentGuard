import { useCallback, useEffect, useState } from "react";
import { SCAN_WATCH_MS } from "@/lib/inbox";

/** Whether the card follows a scan asked for in this tab, and how to start or end that. */
export interface ScanWatch {
  watching: boolean;
  start: () => void;
  stop: () => void;
}

/**
 * A scan runs in the worker, so for `SCAN_WATCH_MS` after one is asked for
 * here the card reads the files and the last scan again. The watch ends on
 * its own, and its timer goes with the component.
 */
export function useScanWatch(): ScanWatch {
  const [until, setUntil] = useState<number | null>(null);

  useEffect(() => {
    if (until === null) {
      return;
    }
    const timer = setTimeout(
      () => setUntil(null),
      Math.max(until - Date.now(), 0),
    );
    return () => clearTimeout(timer);
  }, [until]);

  const start = useCallback(() => setUntil(Date.now() + SCAN_WATCH_MS), []);
  const stop = useCallback(() => setUntil(null), []);
  return { watching: until !== null, start, stop };
}

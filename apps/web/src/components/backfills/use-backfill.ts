"use client";

import { type BackfillOut, backfillsGetOptions } from "@intentguard/api-client";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { problemCode } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import { backfillPollMs, isUnsettled } from "@/lib/backfills";

/**
 * A backfill kept current while it runs (slice 4.11): read again
 * (`backfills_get`, no stream) until it settles, then no more: every few
 * seconds for a jobs backfill, every half minute for a provider batch (the
 * server moves it every five minutes, and it may stay open a day or two).
 * The list's copy is the start; a settled backfill is shown as the list has
 * it and is never read.
 *
 * The read stops early only when the API says the backfill is not one this
 * organization has (404); any other failure, a throttled read included, is
 * tried again at the next tick while the last figures stay on screen.
 *
 * Once this page has watched it settle, what it wrote is stale on other
 * screens (`backfillFinished`): its model's list, the comparisons over its
 * campaign and each call's Shadow card. A backfill already settled when the
 * page opened changed nothing.
 */
export function useBackfill(listed: BackfillOut): BackfillOut {
  const queryClient = useQueryClient();
  const live = isUnsettled(listed);
  const read = useQuery({
    ...backfillsGetOptions({ path: { backfill_id: listed.id } }),
    enabled: live,
    initialData: { success: true, data: listed },
    refetchInterval: (query) => {
      const current = query.state.data?.data ?? listed;
      return isUnsettled(current) &&
        problemCode(query.state.error) !== "not_found"
        ? backfillPollMs(current)
        : false;
    },
  });
  const current = live ? (read.data?.data ?? listed) : listed;
  const unsettled = isUnsettled(current);

  const sawUnsettled = useRef(false);
  useEffect(() => {
    if (unsettled) {
      sawUnsettled.current = true;
    } else if (sawUnsettled.current) {
      sawUnsettled.current = false;
      void invalidateAfter(queryClient, "backfillFinished");
    }
  }, [unsettled, queryClient]);

  return current;
}

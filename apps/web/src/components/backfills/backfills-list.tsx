"use client";

import {
  backfillsListInfiniteOptions,
  type CampaignOut,
} from "@intentguard/api-client";
import { useInfiniteQuery } from "@tanstack/react-query";
import { BackfillRow } from "@/components/backfills/backfill-row";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import { campaignLabel } from "@/lib/format";

/** A page of the list: the newest backfills first. */
const PAGE = 20;

/**
 * The model's backfills, newest first (`backfills_list`), each with its
 * progress; a running one follows itself (`BackfillRow`). Reading it needs
 * `research.manage`, which the Comparison tab already does.
 */
export function BackfillsList({
  modelId,
  campaigns,
}: {
  modelId: string;
  campaigns: readonly CampaignOut[];
}) {
  const list = useInfiniteQuery({
    ...backfillsListInfiniteOptions({
      path: { model_id: modelId },
      query: { limit: PAGE },
    }),
    initialPageParam: { path: { model_id: modelId }, query: { limit: PAGE } },
    getNextPageParam: (last) => last.data?.next_cursor ?? null,
  });
  const rows = list.data?.pages.flatMap((page) => page.data?.items ?? []) ?? [];
  const names = new Map(campaigns.map((c) => [c.id, campaignLabel(c)]));
  return (
    <section className="space-y-2" data-testid="backfills">
      <h3 className="text-sm font-medium">Backfills of this model</h3>
      {list.isPending ? <Skeleton className="h-16 w-full" /> : null}
      {list.isError ? (
        <p className="text-sm text-destructive" data-testid="backfills-error">
          {problemMessage(list.error, "The backfills could not be read")}
        </p>
      ) : null}
      {!list.isPending && !list.isError && rows.length === 0 ? (
        <p
          className="text-sm text-muted-foreground"
          data-testid="backfills-empty"
        >
          This model has not scored a past period yet.
        </p>
      ) : null}
      <ul className="divide-y">
        {rows.map((backfill) => (
          <BackfillRow
            key={backfill.id}
            backfill={backfill}
            campaign={names.get(backfill.campaign_id) ?? "A campaign"}
          />
        ))}
      </ul>
      {list.hasNextPage ? (
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={list.isFetchingNextPage}
          onClick={() => list.fetchNextPage()}
        >
          {list.isFetchingNextPage ? "Loading…" : "Load more"}
        </Button>
      ) : null}
    </section>
  );
}

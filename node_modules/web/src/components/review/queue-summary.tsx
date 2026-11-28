"use client";

import {
  type QueueSummaryOut,
  reviewsSummaryOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import { problemMessage } from "@/lib/api/errors";
import type { QueueTab } from "@/lib/reviews";
import { cn } from "@/lib/utils";

type Tile = "open" | "unassigned" | "mine" | "overdue";

/** Where each tab's tiles read their counts in the queue summary. */
const COUNTS: Readonly<
  Record<QueueTab, Readonly<Record<Tile, keyof QueueSummaryOut>>>
> = {
  decisions: {
    open: "open",
    unassigned: "unassigned",
    mine: "mine",
    overdue: "overdue",
  },
  conflicts: {
    open: "conflicts_open",
    unassigned: "conflicts_unassigned",
    mine: "conflicts_mine",
    overdue: "conflicts_overdue",
  },
};

/** A tab's name with how many of its items wait, once the counts are known: "Decisions (3)". */
export function tabLabel(label: string, count: number | undefined): string {
  return count === undefined ? label : `${label} (${count})`;
}

/**
 * How many items of a tab wait, how many nobody took, how many are yours
 * and how many are late. Only members who may decide are counted their own.
 */
export function QueueSummary({
  tab,
  canDecide,
}: {
  tab: QueueTab;
  canDecide: boolean;
}) {
  const summary = useQuery(reviewsSummaryOptions());
  const counts = summary.data?.data;
  const keys = COUNTS[tab];
  const tiles: { key: Tile; label: string }[] = [
    { key: "open", label: "Open" },
    { key: "unassigned", label: "Unassigned" },
    ...(canDecide ? [{ key: "mine" as const, label: "Assigned to you" }] : []),
    { key: "overdue", label: "Overdue" },
  ];
  return (
    <div className="space-y-2">
      <dl
        className={cn(
          "grid grid-cols-2 gap-3",
          canDecide ? "sm:grid-cols-4" : "sm:grid-cols-3",
        )}
        data-testid="review-summary"
      >
        {tiles.map((tile) => (
          <div key={tile.key} className="rounded-lg border bg-card px-4 py-3">
            <dt className="text-xs text-muted-foreground">{tile.label}</dt>
            <dd
              className="text-2xl font-semibold tabular-nums"
              data-testid={`summary-${tile.key}`}
            >
              {counts?.[keys[tile.key]] ?? "…"}
            </dd>
          </div>
        ))}
      </dl>
      {summary.isError ? (
        <p className="text-sm text-destructive">
          {problemMessage(summary.error)}
        </p>
      ) : null}
    </div>
  );
}

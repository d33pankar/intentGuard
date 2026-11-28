"use client";

import {
  campaignsListOptions,
  customerStatusListInfiniteOptions,
} from "@intentguard/api-client";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useId, useState } from "react";
import { ExportMenu } from "@/components/exports/export-menu";
import { StatusTable } from "@/components/status/status-table";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import { campaignLabel } from "@/lib/format";
import { PAIR_STATUSES, statusLabel } from "@/lib/status";

const PAGE_SIZE = 50;

/** What the list is narrowed to; an empty value is no filter. */
interface StatusFilter {
  status: string;
  campaignId: string;
}

const NO_FILTER: StatusFilter = { status: "", campaignId: "" };

/** What the status export holds (ADR-0023): the listed rows, names included. */
const EXPORT_CAPTION =
  "Every row for the filters above, with each customer's MID and name.";

/**
 * Where every customer stands in every campaign that has tried or scored
 * them (ADR-0021), newest activity first: one row per customer and campaign
 * with a contact attempt or a communication. Any member may read it;
 * `data.export` holders may also download the rows of its filters as a file.
 */
export function StatusPanel({ canExport }: { canExport: boolean }) {
  const [filter, setFilter] = useState<StatusFilter>(NO_FILTER);
  const list = useInfiniteQuery({
    ...customerStatusListInfiniteOptions({
      query: {
        status: filter.status || null,
        campaign_id: filter.campaignId || null,
        limit: PAGE_SIZE,
      },
    }),
    // The generated helper spreads the page param into the request, so the
    // first page is an empty override and later pages carry the cursor.
    initialPageParam: { query: {} },
    getNextPageParam: (last) => last.data?.next_cursor ?? null,
  });
  const rows = list.data?.pages.flatMap((p) => p.data?.items ?? []) ?? [];
  const filtered = Object.values(filter).some((value) => value !== "");

  return (
    <Card>
      <CardHeader>
        <CardTitle>Status by customer and campaign</CardTitle>
        <CardDescription>
          Newest activity first. Not contacted means tries only, with no
          connected attempt and no communication.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <StatusFilters
            filter={filter}
            onChange={(change) => setFilter((f) => ({ ...f, ...change }))}
          />
          {canExport ? (
            <ExportMenu
              kind="customer-status"
              filters={{
                status: filter.status || null,
                campaign_id: filter.campaignId || null,
              }}
              caption={EXPORT_CAPTION}
            />
          ) : null}
        </div>
        {list.isPending ? <Skeleton className="h-24 w-full" /> : null}
        {list.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(list.error)}
          </p>
        ) : null}
        {list.isSuccess && rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            {filtered
              ? "No customer matches these filters."
              : "No contact attempts or calls yet."}
          </p>
        ) : null}
        {rows.length > 0 ? <StatusTable rows={rows} /> : null}
        {list.hasNextPage ? (
          <Button
            variant="outline"
            onClick={() => list.fetchNextPage()}
            disabled={list.isFetchingNextPage}
          >
            {list.isFetchingNextPage ? "Loading…" : "Load more"}
          </Button>
        ) : null}
      </CardContent>
    </Card>
  );
}

/**
 * The status and the campaign narrow the list at once. Campaigns are named
 * with their product: every product starts with one called "Default".
 */
function StatusFilters({
  filter,
  onChange,
}: {
  filter: StatusFilter;
  onChange: (change: Partial<StatusFilter>) => void;
}) {
  const campaigns = useQuery(campaignsListOptions({ query: {} }));
  const ids = { status: useId(), campaign: useId() };
  return (
    <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end">
      <div className="space-y-1.5">
        <Label htmlFor={ids.status}>Status</Label>
        <NativeSelect
          id={ids.status}
          value={filter.status}
          onChange={(e) => onChange({ status: e.target.value })}
        >
          <NativeSelectOption value="">Any status</NativeSelectOption>
          {PAIR_STATUSES.map((s) => (
            <NativeSelectOption key={s} value={s}>
              {statusLabel(s)}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </div>
      <div className="space-y-1.5">
        <Label htmlFor={ids.campaign}>Campaign</Label>
        <NativeSelect
          id={ids.campaign}
          value={filter.campaignId}
          onChange={(e) => onChange({ campaignId: e.target.value })}
        >
          <NativeSelectOption value="">All campaigns</NativeSelectOption>
          {(campaigns.data?.data ?? []).map((c) => (
            <NativeSelectOption key={c.id} value={c.id}>
              {campaignLabel(c)}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </div>
    </div>
  );
}

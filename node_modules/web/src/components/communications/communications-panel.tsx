"use client";

import {
  type BatchOut,
  batchesGetOptions,
  type Channel,
  communicationsListInfiniteOptions,
} from "@intentguard/api-client";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { problemMessage } from "@/lib/api/errors";
import {
  batchHref,
  batchName,
  batchStatusLabel,
  isLive,
  LIVE_LIST_POLL_MS,
  refreshesLive,
} from "@/lib/batches";
import {
  COMMUNICATION_CHANNELS,
  channelName,
  isChannel,
} from "@/lib/communications";
import {
  campaignLabel,
  formatCommunicationTime,
  titleCase,
} from "@/lib/format";

const STATUSES = ["", "pending", "scored", "failed", "skipped"] as const;
const PAGE_SIZE = 50;

/** What an empty list says: a batch at work may not have created any yet. */
function emptyText(
  batchId: string | null,
  batch: BatchOut | null,
  filtered: boolean,
): string {
  if (filtered) {
    return "No communications match these filters.";
  }
  if (batchId === null) {
    return "No communications yet.";
  }
  if (batch !== null && !isLive(batch)) {
    return "The batch created no communications.";
  }
  return "The batch has created no communications yet; they appear here as it works.";
}

/** The filters the list is read with; empty is any. */
interface ListFilter {
  status: string;
  channel: "" | Channel;
  customer: string;
}

const NO_FILTER: ListFilter = { status: "", channel: "", customer: "" };

/**
 * Every communication submitted, newest first, narrowed by status, channel
 * and customer. A batch's page links here to list only the communications that
 * batch created (`batchId`): the list names the batch, offers the way back
 * to every communication, and is read again every `LIVE_LIST_POLL_MS` while
 * the batch works (while it holds no more than `LIVE_REFRESH_PAGES` pages).
 */
export function CommunicationsPanel({
  batchId = null,
}: {
  batchId?: string | null;
}) {
  const [draft, setDraft] = useState<ListFilter>(NO_FILTER);
  const [applied, setApplied] = useState<ListFilter>(NO_FILTER);
  const ids = { status: useId(), channel: useId(), customer: useId() };
  // The batch the list is narrowed to: its name, and whether it still works.
  const ofBatch = useQuery({
    ...batchesGetOptions({ path: { batch_id: batchId ?? "" } }),
    enabled: batchId !== null,
    // Not after a refused read (access lost): the list keeps what it has.
    refetchInterval: (query) => {
      const read = query.state.data?.data;
      return query.state.status !== "error" && read && isLive(read)
        ? LIVE_LIST_POLL_MS
        : false;
    },
  });
  const batch = batchId === null ? null : (ofBatch.data?.data ?? null);
  const batchWorks = batch !== null && isLive(batch);
  const list = useInfiniteQuery({
    ...communicationsListInfiniteOptions({
      query: {
        status: applied.status || null,
        channel: applied.channel || null,
        customer: applied.customer || null,
        batch_id: batchId,
        limit: PAGE_SIZE,
      },
    }),
    initialPageParam: { query: {} },
    getNextPageParam: (last) => last.data?.next_cursor ?? null,
    refetchInterval: (query) =>
      batchWorks && refreshesLive(query.state.data) ? LIVE_LIST_POLL_MS : false,
  });
  const rows = list.data?.pages.flatMap((p) => p.data?.items ?? []) ?? [];
  const filtered =
    applied.status !== "" || applied.channel !== "" || applied.customer !== "";
  // The batch's last communications arrive with its end: read the list once more then.
  const worked = useRef(false);
  const refetchList = list.refetch;
  useEffect(() => {
    if (batchWorks) {
      worked.current = true;
    } else if (worked.current) {
      worked.current = false;
      refetchList();
    }
  }, [batchWorks, refetchList]);

  return (
    <Card>
      <CardHeader>
        <CardTitle>Communications</CardTitle>
        <CardDescription>
          {batchId
            ? "The communications one batch created, newest first."
            : "Every call, email and feedback form submitted, newest first."}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {batchId ? <BatchFilter batchId={batchId} batch={batch} /> : null}
        <form
          className="flex flex-col gap-2 sm:flex-row sm:items-end"
          onSubmit={(e) => {
            e.preventDefault();
            setApplied({ ...draft, customer: draft.customer.trim() });
          }}
        >
          <div className="space-y-1.5">
            <label htmlFor={ids.status} className="text-sm font-medium">
              Status
            </label>
            <NativeSelect
              id={ids.status}
              value={draft.status}
              onChange={(e) => setDraft({ ...draft, status: e.target.value })}
            >
              {STATUSES.map((s) => (
                <NativeSelectOption key={s || "any"} value={s}>
                  {s ? titleCase(s) : "Any"}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </div>
          <div className="space-y-1.5">
            <label htmlFor={ids.channel} className="text-sm font-medium">
              Channel
            </label>
            <NativeSelect
              id={ids.channel}
              value={draft.channel}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  channel: isChannel(e.target.value) ? e.target.value : "",
                })
              }
            >
              <NativeSelectOption value="">Any</NativeSelectOption>
              {COMMUNICATION_CHANNELS.map((c) => (
                <NativeSelectOption key={c} value={c}>
                  {channelName(c)}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </div>
          <div className="flex-1 space-y-1.5">
            <label htmlFor={ids.customer} className="text-sm font-medium">
              Customer MID
            </label>
            <Input
              id={ids.customer}
              placeholder="MID-000001"
              value={draft.customer}
              onChange={(e) => setDraft({ ...draft, customer: e.target.value })}
            />
          </div>
          <Button type="submit" variant="outline">
            Filter
          </Button>
        </form>
        {list.isPending ? <Skeleton className="h-24 w-full" /> : null}
        {list.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(list.error)}
          </p>
        ) : null}
        {list.isSuccess && rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            {emptyText(batchId, batch, filtered)}
          </p>
        ) : null}
        {rows.length > 0 ? (
          <Table data-testid="communications-table">
            <TableHeader>
              <TableRow>
                <TableHead>When</TableHead>
                <TableHead>Customer</TableHead>
                <TableHead>Product · campaign</TableHead>
                <TableHead>Channel</TableHead>
                <TableHead>Status</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((c) => (
                <TableRow key={c.id}>
                  <TableCell>
                    <Link
                      className="hover:underline"
                      href={`/communications/${c.id}`}
                    >
                      {formatCommunicationTime(c)}
                    </Link>
                  </TableCell>
                  <TableCell>
                    <span className="font-medium">
                      {c.customer.full_name || "—"}
                    </span>{" "}
                    <span className="font-mono text-xs text-muted-foreground">
                      {c.customer.mid}
                    </span>
                  </TableCell>
                  <TableCell>{campaignLabel(c.campaign)}</TableCell>
                  <TableCell>{channelName(c.channel)}</TableCell>
                  <TableCell>
                    <Badge
                      variant={c.status === "scored" ? "secondary" : "outline"}
                    >
                      {titleCase(c.status)}
                    </Badge>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : null}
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
 * Says the list is narrowed to one batch: its name, which opens it, and where
 * it stands (or "one batch" until it is read), with the way back to all.
 */
function BatchFilter({
  batchId,
  batch,
}: {
  batchId: string;
  batch: BatchOut | null;
}) {
  return (
    <div
      className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-lg border bg-muted/40 px-3 py-2 text-sm"
      data-testid="batch-filter"
    >
      <span>
        Only the communications of{" "}
        <Link
          className="underline underline-offset-2"
          href={batchHref(batchId)}
        >
          {batch ? batchName(batch) : "one batch"}
        </Link>
        {batch ? ` (${batchStatusLabel(batch.status).toLowerCase()})` : ""}.
      </span>
      <Link
        className="text-muted-foreground underline underline-offset-2 hover:text-foreground"
        href="/communications"
      >
        Show every communication
      </Link>
    </div>
  );
}

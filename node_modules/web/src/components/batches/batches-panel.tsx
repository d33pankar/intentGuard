"use client";

import {
  type BatchOut,
  batchesListInfiniteOptions,
  type RecordCountsOut,
} from "@intentguard/api-client";
import { useInfiniteQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useId, useState } from "react";
import { BatchProgressBar } from "@/components/batches/batch-progress-bar";
import { BatchStatusPill } from "@/components/batches/batch-status-pill";
import { Button, buttonVariants } from "@/components/ui/button";
import {
  Card,
  CardAction,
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
  BATCH_PAGE_SIZE,
  BATCH_SOURCES,
  BATCH_STATUSES,
  batchCreator,
  batchFormatLabel,
  batchHref,
  batchName,
  batchSourceLabel,
  batchStatusLabel,
  isTerminal,
  LISTED_COUNTS,
  LIVE_LIST_POLL_MS,
  refreshesLive,
  settledText,
} from "@/lib/batches";
import { formatDate } from "@/lib/format";
import { cn } from "@/lib/utils";

/** Whether any batch on the list's pages may still change. */
function anyLive(
  pages: readonly { data?: { items: BatchOut[] } | null }[] | undefined,
): boolean {
  return (pages ?? []).some((page) =>
    (page.data?.items ?? []).some((batch) => !isTerminal(batch.status)),
  );
}

/**
 * Every batch of communications the organization submitted, newest first
 * (ADR-0025), narrowed by status and source: a file uploaded here, the API,
 * or the inbox (ADR-0027). Any member
 * may read the list; `communications.ingest` holders also get the way to
 * upload a file. While a batch on it is open or being ingested the list is
 * read again every `LIVE_LIST_POLL_MS`, as long as it holds no more than
 * `LIVE_REFRESH_PAGES` pages: batches that have ended change no more.
 */
export function BatchesPanel({ canIngest }: { canIngest: boolean }) {
  const statusId = useId();
  const sourceId = useId();
  const [status, setStatus] = useState("");
  const [source, setSource] = useState("");
  const list = useInfiniteQuery({
    ...batchesListInfiniteOptions({
      query: {
        status: BATCH_STATUSES.find((s) => s === status) ?? null,
        source: BATCH_SOURCES.find((s) => s === source) ?? null,
        limit: BATCH_PAGE_SIZE,
      },
    }),
    // The generated helper spreads the page param into the request, so the
    // first page is an empty override and later pages carry the cursor.
    initialPageParam: { query: {} },
    getNextPageParam: (last) => last.data?.next_cursor ?? null,
    refetchInterval: (query) =>
      refreshesLive(query.state.data) && anyLive(query.state.data?.pages)
        ? LIVE_LIST_POLL_MS
        : false,
  });
  const rows = list.data?.pages.flatMap((p) => p.data?.items ?? []) ?? [];

  return (
    <Card>
      <CardHeader>
        <CardTitle>Batches</CardTitle>
        <CardDescription>
          Newest first. Each record of a batch is checked and stored as a single
          upload is, and gets an outcome of its own.
        </CardDescription>
        {canIngest ? (
          <CardAction>
            <Link className={buttonVariants()} href="/batches/new">
              Upload batch
            </Link>
          </CardAction>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap gap-3">
          <div className="space-y-1.5">
            <Label htmlFor={statusId}>Status</Label>
            <NativeSelect
              id={statusId}
              value={status}
              onChange={(e) => setStatus(e.target.value)}
            >
              <NativeSelectOption value="">Any status</NativeSelectOption>
              {BATCH_STATUSES.map((s) => (
                <NativeSelectOption key={s} value={s}>
                  {batchStatusLabel(s)}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor={sourceId}>Source</Label>
            <NativeSelect
              id={sourceId}
              value={source}
              onChange={(e) => setSource(e.target.value)}
            >
              <NativeSelectOption value="">Any source</NativeSelectOption>
              {BATCH_SOURCES.map((s) => (
                <NativeSelectOption key={s} value={s}>
                  {batchSourceLabel(s)}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </div>
        </div>
        {list.isPending ? <Skeleton className="h-24 w-full" /> : null}
        {list.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(list.error)}
          </p>
        ) : null}
        {list.isSuccess && rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            {status || source
              ? "No batches match these filters."
              : "No batches yet."}
          </p>
        ) : null}
        {rows.length > 0 ? <BatchesTable batches={rows} /> : null}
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
 * Batches as the list shows them: the name, which opens the batch, with the
 * file it came from; where from, in what format, where it stands and how far
 * its records have got; what came of them; who created it and when.
 */
function BatchesTable({ batches }: { batches: BatchOut[] }) {
  return (
    <Table data-testid="batches-table">
      <TableHeader>
        <TableRow>
          <TableHead>Batch</TableHead>
          <TableHead>Source</TableHead>
          <TableHead>Format</TableHead>
          <TableHead>Status</TableHead>
          <TableHead>Progress</TableHead>
          <TableHead>Records</TableHead>
          <TableHead>Created by</TableHead>
          <TableHead>Created</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {batches.map((b) => (
          <TableRow key={b.id} data-testid="batch-row">
            <TableCell className="align-top">
              <span className="flex flex-col">
                <Link
                  className="font-medium hover:underline"
                  href={batchHref(b.id)}
                >
                  {batchName(b)}
                </Link>
                {b.source_name ? (
                  <span
                    className="max-w-56 truncate font-mono text-xs text-muted-foreground"
                    title={b.source_name}
                  >
                    {b.source_name}
                  </span>
                ) : null}
              </span>
            </TableCell>
            <TableCell className="align-top">
              {batchSourceLabel(b.source)}
            </TableCell>
            <TableCell className="align-top">
              {batchFormatLabel(b.format)}
            </TableCell>
            <TableCell className="align-top">
              <BatchStatusPill status={b.status} />
            </TableCell>
            <TableCell className="min-w-28 align-top">
              <BatchProgressBar
                progress={b.progress}
                label={`Records settled, ${batchName(b)}`}
              />
              <span className="mt-1 block text-xs text-muted-foreground tabular-nums">
                {settledText(b.progress)}
              </span>
            </TableCell>
            <TableCell className="align-top whitespace-normal">
              <OutcomeCounts records={b.progress.records} />
            </TableCell>
            <TableCell className="align-top">{batchCreator(b)}</TableCell>
            <TableCell className="align-top">
              <time dateTime={b.created_at}>{formatDate(b.created_at)}</time>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/** What came of a batch's records so far; a count of nothing recedes. */
function OutcomeCounts({ records }: { records: RecordCountsOut }) {
  return (
    <ul className="flex min-w-40 flex-wrap gap-x-2 gap-y-0.5 text-xs">
      {LISTED_COUNTS.map(({ key, one, more }) => {
        const count = records[key];
        return (
          <li
            key={key}
            className={cn(count === 0 && "text-muted-foreground")}
            data-testid={`row-count-${key}`}
          >
            <span className="font-medium tabular-nums">
              {count.toLocaleString("en")}
            </span>{" "}
            {count === 1 ? one : more}
          </li>
        );
      })}
    </ul>
  );
}

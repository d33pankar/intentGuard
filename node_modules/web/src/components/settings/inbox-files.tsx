"use client";

import {
  type IngestedFileOut,
  inboxFilesListInfiniteOptions,
} from "@intentguard/api-client";
import { useInfiniteQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useId } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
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
import { batchHref, refreshesLive } from "@/lib/batches";
import { formatDate } from "@/lib/format";
import {
  formatFileSize,
  INBOX_FILES_PAGE_SIZE,
  inboxFileStatusLabel,
  SCAN_POLL_MS,
} from "@/lib/inbox";
import { cn } from "@/lib/utils";

/**
 * The files scans found, newest first, for every member: each version of a
 * file with what became of it, and its batch when it has one. While a scan
 * asked for here may land the list is read again, as long as it holds few
 * pages (reading it again reads every page it holds).
 */
export function InboxFiles({ watching }: { watching: boolean }) {
  const headingId = useId();
  const list = useInfiniteQuery({
    ...inboxFilesListInfiniteOptions({
      query: { limit: INBOX_FILES_PAGE_SIZE },
    }),
    // The generated helper spreads the page param into the request, so the
    // first page is an empty override and later pages carry the cursor.
    initialPageParam: { query: {} },
    getNextPageParam: (last) => last.data?.next_cursor ?? null,
    refetchInterval: (query) =>
      watching && refreshesLive(query.state.data) ? SCAN_POLL_MS : false,
  });
  const rows = list.data?.pages.flatMap((p) => p.data?.items ?? []) ?? [];

  return (
    <div className="space-y-2">
      <p className="text-sm font-medium" id={headingId}>
        Latest files
      </p>
      {list.isPending ? (
        <Skeleton className="h-16 w-full" data-testid="inbox-files-loading" />
      ) : null}
      {list.isError ? (
        <p className="text-sm text-destructive" role="alert">
          {problemMessage(list.error)}
        </p>
      ) : null}
      {list.isSuccess && rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No scan has found a file yet.
        </p>
      ) : null}
      {rows.length > 0 ? (
        <FilesTable files={rows} labelledBy={headingId} />
      ) : null}
      {list.hasNextPage ? (
        <Button
          variant="outline"
          size="sm"
          onClick={() => list.fetchNextPage()}
          disabled={list.isFetchingNextPage}
        >
          {list.isFetchingNextPage ? "Loading…" : "Load more"}
        </Button>
      ) : null}
    </div>
  );
}

/**
 * How a file's status reads, in the brand tokens (the decision colours belong
 * to decision pills): ingested in mist, failed (it needs a look) in navy,
 * skipped outlined in grey.
 */
const STATUS_CLASSES: Readonly<Record<string, string>> = {
  ingested: "border-transparent bg-brand-mist text-brand-navy",
  failed: "border-transparent bg-brand-navy text-white",
  skipped: "text-muted-foreground",
};

function FileStatus({ status }: { status: string }) {
  return (
    <Badge
      variant="outline"
      className={cn(
        Object.hasOwn(STATUS_CLASSES, status)
          ? STATUS_CLASSES[status]
          : "text-muted-foreground",
      )}
      data-testid="inbox-file-status"
      data-status={status}
    >
      {inboxFileStatusLabel(status)}
    </Badge>
  );
}

/** The file a row is about, as a link names it: retention may have removed its name. */
function fileLabel(file: IngestedFileOut): string {
  return file.name || "a file whose name retention removed";
}

function FilesTable({
  files,
  labelledBy,
}: {
  files: IngestedFileOut[];
  labelledBy: string;
}) {
  return (
    <Table aria-labelledby={labelledBy} data-testid="inbox-files">
      <TableHeader>
        <TableRow>
          <TableHead>File</TableHead>
          <TableHead>Status</TableHead>
          <TableHead>Size</TableHead>
          <TableHead>First seen</TableHead>
          <TableHead>Batch</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {files.map((f) => (
          <TableRow key={f.id} data-testid="inbox-file">
            <TableHead
              scope="row"
              className="h-auto max-w-64 py-2 align-top font-normal whitespace-normal"
            >
              {f.name ? (
                <span className="font-mono text-xs break-all">{f.name}</span>
              ) : (
                <span className="text-muted-foreground">
                  Name removed by retention
                </span>
              )}
              {f.reason ? (
                <p
                  className="mt-0.5 text-xs text-muted-foreground"
                  data-testid="inbox-file-reason"
                >
                  {f.reason}
                </p>
              ) : null}
            </TableHead>
            <TableCell className="align-top">
              <FileStatus status={f.status} />
            </TableCell>
            <TableCell className="align-top tabular-nums">
              {formatFileSize(f.size)}
            </TableCell>
            <TableCell className="align-top">
              <time dateTime={f.created_at}>{formatDate(f.created_at)}</time>
            </TableCell>
            <TableCell className="align-top">
              {f.batch_id ? (
                <Link
                  className="underline underline-offset-2"
                  href={batchHref(f.batch_id)}
                >
                  Open batch <span className="sr-only">for {fileLabel(f)}</span>
                </Link>
              ) : (
                <span className="text-muted-foreground">—</span>
              )}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

"use client";

import Link from "next/link";
import { useRef } from "react";
import {
  BatchProgressCard,
  BatchSummaryCard,
} from "@/components/batches/batch-cards";
import { BatchRecordsCard } from "@/components/batches/batch-records";
import { BatchStatusPill } from "@/components/batches/batch-status-pill";
import { CancelBatchDialog } from "@/components/batches/cancel-batch-dialog";
import { RetryBatchDialog } from "@/components/batches/retry-batch-dialog";
import { useLiveBatch } from "@/components/batches/use-live-batch";
import { PageHeader } from "@/components/layout/page-header";
import { buttonVariants } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import {
  batchCommunicationsHref,
  batchCreator,
  batchName,
  counted,
  outcomeSummary,
} from "@/lib/batches";
import { formatDate } from "@/lib/format";

/**
 * One batch, full page (slice 3.1): its summary and progress, kept current
 * through the API's event stream while it is live, and its records with
 * what came of each. Any member follows a batch; `communications.ingest`
 * holders may cancel one that is open or processing, and retry the
 * failures of one that is processing or completed.
 *
 * Once the batch has been read, the page stays: a read that fails later (a
 * poll, a read on focus, a 429) is noted above the cards, and an open
 * dialog, the records' filter and their loaded pages are kept.
 */
export function BatchDetail({
  batchId,
  canIngest,
}: {
  batchId: string;
  canIngest: boolean;
}) {
  const { batch, follow } = useLiveBatch(batchId);
  // Where focus goes once the cancel dialog closes and its button has gone.
  const heading = useRef<HTMLSpanElement>(null);
  const b = batch.data?.data;

  if (batch.isPending) {
    return <Skeleton className="h-40 w-full" />;
  }
  if (!b) {
    return (
      <p className="text-sm text-destructive">
        {problemMessage(batch.error, "Batch not found")}
      </p>
    );
  }

  return (
    <div className="space-y-6" data-testid="batch-detail">
      <PageHeader
        crumbs={[{ href: "/batches", label: "Batches" }]}
        title={
          <span
            ref={heading}
            tabIndex={-1}
            className="flex flex-wrap items-center gap-3 outline-none"
            data-testid="batch-heading"
          >
            <span data-testid="batch-title">{batchName(b)}</span>
            <BatchStatusPill status={b.status} />
          </span>
        }
        description={`${counted(b.record_count, "record", "records")} · created by ${batchCreator(b)} · ${formatDate(b.created_at)}`}
        actions={
          <div className="flex flex-wrap justify-end gap-2">
            <Link
              className={buttonVariants({ variant: "outline" })}
              href={batchCommunicationsHref(b.id)}
            >
              View the batch's communications
            </Link>
            {canIngest ? (
              <>
                <RetryBatchDialog batch={b} returnFocus={heading} />
                <CancelBatchDialog batch={b} returnFocus={heading} />
              </>
            ) : null}
          </div>
        }
      />
      {/* Said once the page sees the batch settle; a settled batch opened later says nothing. */}
      <output className="sr-only" data-testid="batch-announcement">
        {follow === "none" ? outcomeSummary(b) : ""}
      </output>
      {batch.isError ? (
        <p
          className="text-sm text-muted-foreground"
          data-testid="batch-read-failed"
        >
          The batch could not be read again ({problemMessage(batch.error)});
          this page shows it as last read.
        </p>
      ) : null}
      {b.error ? (
        <p className="text-sm text-destructive" data-testid="batch-error">
          {b.error}
        </p>
      ) : null}
      <div className="grid gap-6 lg:grid-cols-2">
        <BatchSummaryCard batch={b} />
        <BatchProgressCard batch={b} follow={follow} />
      </div>
      <BatchRecordsCard batchId={b.id} />
    </div>
  );
}

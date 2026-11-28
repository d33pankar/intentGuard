"use client";

import {
  type BatchRecordOut,
  batchesRecordsListInfiniteOptions,
} from "@intentguard/api-client";
import { useInfiniteQuery } from "@tanstack/react-query";
import Link from "next/link";
import { type ReactNode, useId, useState } from "react";
import { ConflictLink } from "@/components/review/conflict-link";
import { Badge } from "@/components/ui/badge";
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
  counted,
  RECORD_OUTCOMES,
  recordOrigin,
  recordOutcomeLabel,
} from "@/lib/batches";
import { cn } from "@/lib/utils";

/**
 * How an outcome reads, in the brand tokens (the decision colours belong to
 * decision pills): a record that created a communication in mist, one still
 * waiting outlined in sky, a duplicate or a cancelled one outlined in grey,
 * and one kept out, which needs a look, in navy.
 */
const OUTCOME_CLASSES: Readonly<Record<string, string>> = {
  pending: "border-brand-sky/50 text-brand-blue",
  created: "border-transparent bg-brand-mist text-brand-navy",
  duplicate: "text-muted-foreground",
  rejected: "border-transparent bg-brand-navy text-white",
  identity_conflict: "border-transparent bg-brand-navy text-white",
  failed: "border-transparent bg-brand-navy text-white",
  cancelled: "text-muted-foreground",
};

export function RecordOutcomeBadge({ outcome }: { outcome: string }) {
  return (
    <Badge
      variant="outline"
      className={cn(
        Object.hasOwn(OUTCOME_CLASSES, outcome)
          ? OUTCOME_CLASSES[outcome]
          : "text-muted-foreground",
      )}
      data-testid="record-outcome"
      data-outcome={outcome}
    >
      {recordOutcomeLabel(outcome)}
    </Badge>
  );
}

function Quiet({ children }: { children: ReactNode }) {
  return <span className="text-muted-foreground">{children}</span>;
}

function CommunicationLink({
  communicationId,
  children,
}: {
  communicationId: string;
  children: ReactNode;
}) {
  return (
    <Link
      className="underline underline-offset-2"
      href={`/communications/${encodeURIComponent(communicationId)}`}
      data-testid="record-communication"
    >
      {children}
    </Link>
  );
}

/**
 * Why a record was kept out: the API's safe message, and each field at
 * fault with what is wrong with it. Never a value (ADR-0015): messages name
 * fields, lines and limits.
 */
function Problems({ record }: { record: BatchRecordOut }) {
  if (!record.error && record.errors.length === 0) {
    return <Quiet>—</Quiet>;
  }
  return (
    <div className="space-y-1">
      {record.error ? <p data-testid="record-error">{record.error}</p> : null}
      {record.errors.length > 0 ? (
        <ul className="space-y-0.5" data-testid="record-problems">
          {record.errors.map((p) => (
            <li key={`${p.field}:${p.message}`}>
              <span className="font-mono text-xs">{p.field}</span>: {p.message}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

/**
 * What came of a record: the communication it created, or the stored one it
 * repeats; the identity conflict it was recorded as, which a reviewer
 * decides on the review queue (ADR-0022); or what kept it out.
 */
function RecordDetails({ record }: { record: BatchRecordOut }) {
  const { outcome, communication_id, conflict_id } = record;
  if (outcome === "created" && communication_id) {
    return (
      <CommunicationLink communicationId={communication_id}>
        Open the communication
      </CommunicationLink>
    );
  }
  if (outcome === "duplicate" && communication_id) {
    return (
      <span>
        Repeats{" "}
        <CommunicationLink communicationId={communication_id}>
          a stored communication
        </CommunicationLink>
        ; nothing new was stored.
      </span>
    );
  }
  if (outcome === "identity_conflict" && conflict_id) {
    return (
      <span data-testid="record-conflict">
        Recorded for review as <ConflictLink conflictId={conflict_id} />.
      </span>
    );
  }
  if (outcome === "pending") {
    return <Quiet>Waiting to be ingested</Quiet>;
  }
  if (outcome === "failed") {
    return (
      <div className="space-y-1">
        <Problems record={record} />
        <p
          className="text-xs text-muted-foreground"
          data-testid="record-attempts"
        >
          Given up after {counted(record.attempts, "attempt", "attempts")}.
        </p>
      </div>
    );
  }
  return <Problems record={record} />;
}

/**
 * A batch's records in file order: where each started (its line, or its
 * zip member), what came of it, and the detail that outcome has.
 */
export function BatchRecordsTable({ records }: { records: BatchRecordOut[] }) {
  return (
    <Table data-testid="batch-records-table">
      <TableHeader>
        <TableRow>
          <TableHead>#</TableHead>
          <TableHead>Line or file</TableHead>
          <TableHead>Outcome</TableHead>
          <TableHead>Details</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {records.map((r) => (
          <TableRow
            key={r.id}
            data-testid="batch-record"
            data-outcome={r.outcome}
          >
            <TableCell className="align-top tabular-nums">
              {r.position.toLocaleString("en")}
            </TableCell>
            <TableCell className="max-w-48 align-top break-all whitespace-normal font-mono text-xs">
              {recordOrigin(r)}
            </TableCell>
            <TableCell className="align-top">
              <RecordOutcomeBadge outcome={r.outcome} />
            </TableCell>
            <TableCell className="align-top whitespace-normal">
              <RecordDetails record={r} />
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/**
 * The batch page's records card: the records in file order, narrowed to one
 * outcome if asked, 200 at a time (the API's largest page). While the batch
 * works, the page reads the first pages again as records settle
 * (`useLiveBatch`).
 */
export function BatchRecordsCard({ batchId }: { batchId: string }) {
  const outcomeId = useId();
  const [outcome, setOutcome] = useState("");
  const records = useInfiniteQuery({
    ...batchesRecordsListInfiniteOptions({
      path: { batch_id: batchId },
      query: {
        outcome: RECORD_OUTCOMES.find((o) => o === outcome) ?? null,
        limit: BATCH_PAGE_SIZE,
      },
    }),
    // The generated helper spreads the page param into the request, so the
    // first page is an empty override and later pages carry the cursor; its
    // type asks for the path the route needs, which is the key's own.
    initialPageParam: { path: { batch_id: batchId }, query: {} },
    getNextPageParam: (last) => last.data?.next_cursor ?? null,
  });
  const rows = records.data?.pages.flatMap((p) => p.data?.items ?? []) ?? [];

  return (
    <Card data-testid="batch-records">
      <CardHeader>
        <CardTitle>Records</CardTitle>
        <CardDescription>
          In file order, each with what came of it: the communication it created
          or repeated, the identity conflict it was recorded as, or what kept it
          out.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="space-y-1.5">
          <Label htmlFor={outcomeId}>Outcome</Label>
          <NativeSelect
            id={outcomeId}
            value={outcome}
            onChange={(e) => setOutcome(e.target.value)}
          >
            <NativeSelectOption value="">Any outcome</NativeSelectOption>
            {RECORD_OUTCOMES.map((o) => (
              <NativeSelectOption key={o} value={o}>
                {recordOutcomeLabel(o)}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </div>
        {records.isPending ? <Skeleton className="h-24 w-full" /> : null}
        {records.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(records.error)}
          </p>
        ) : null}
        {records.isSuccess && rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            {outcome
              ? "No record has this outcome."
              : "The batch holds no records."}
          </p>
        ) : null}
        {rows.length > 0 ? <BatchRecordsTable records={rows} /> : null}
        {records.hasNextPage ? (
          <Button
            variant="outline"
            onClick={() => records.fetchNextPage()}
            disabled={records.isFetchingNextPage}
          >
            {records.isFetchingNextPage ? "Loading…" : "Load more"}
          </Button>
        ) : null}
      </CardContent>
    </Card>
  );
}

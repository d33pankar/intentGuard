"use client";

import {
  type ConflictOut,
  type ConflictQueueItemOut,
  reviewsQueueConflictsInfiniteOptions,
} from "@intentguard/api-client";
import { useInfiniteQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { AssignmentControls } from "@/components/review/assignment-controls";
import { SlaBadge, WaitingBadge } from "@/components/review/queue-badges";
import {
  type Assignee,
  AssigneeFilter,
  MIN_SEARCH_CHARS,
  OverdueFilter,
  SearchFilter,
} from "@/components/review/queue-filters";
import { Button, buttonVariants } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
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
import { conflictHref, submittedText } from "@/lib/reviews";

const PAGE_SIZE = 50;
/** The submitted identifiers a row shows: the two that named different customers. */
const SUBMITTED_IDENTIFIERS = ["phone", "email"] as const;

/**
 * The identity conflicts tab (ADR-0022): submissions refused because their
 * phone and email belong to different customers, oldest first, with their
 * age, SLA standing and assignee. Any member may read it; members who may
 * decide take and release conflicts here, and resolve one on its page.
 */
export function ConflictQueue({
  canDecide,
  membershipId,
}: {
  canDecide: boolean;
  membershipId: string | null;
}) {
  const [assignee, setAssignee] = useState<Assignee>("any");
  const [overdueOnly, setOverdueOnly] = useState(false);
  const [q, setQ] = useState("");
  const queue = useInfiniteQuery({
    ...reviewsQueueConflictsInfiniteOptions({
      query: {
        assignee,
        overdue: overdueOnly ? true : null,
        q: q || null,
        limit: PAGE_SIZE,
      },
    }),
    // The generated helper spreads the page param into the request, so the
    // first page is an empty override and later pages carry the cursor.
    initialPageParam: { query: {} },
    getNextPageParam: (last) => last.data?.next_cursor ?? null,
  });
  const rows = queue.data?.pages.flatMap((p) => p.data?.items ?? []) ?? [];
  const filtered = assignee !== "any" || overdueOnly || q !== "";

  return (
    <Card data-testid="conflict-queue">
      <CardHeader>
        <CardTitle>Identity conflicts to review</CardTitle>
        <CardDescription>
          Oldest first. A submission lands here when its phone and its email
          belong to different customers; nothing was recorded for it. A verdict
          takes it out.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-col gap-3 lg:flex-row lg:flex-wrap lg:items-end">
          <AssigneeFilter
            value={assignee}
            onChange={setAssignee}
            canDecide={canDecide}
          />
          <OverdueFilter checked={overdueOnly} onChange={setOverdueOnly} />
          <SearchFilter
            placeholder={`A candidate's MID or name, ${MIN_SEARCH_CHARS}+ characters`}
            onSearch={setQ}
          />
        </div>

        {queue.isPending ? <Skeleton className="h-24 w-full" /> : null}
        {queue.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(queue.error)}
          </p>
        ) : null}
        {queue.isSuccess && rows.length === 0 ? (
          <p
            className="text-sm text-muted-foreground"
            data-testid="conflict-queue-empty"
          >
            {filtered
              ? "No identity conflict waiting for review matches these filters."
              : "No identity conflict waits for review."}
          </p>
        ) : null}
        {rows.length > 0 ? (
          <ConflictTable
            rows={rows}
            canDecide={canDecide}
            membershipId={membershipId}
          />
        ) : null}
        {queue.hasNextPage ? (
          <Button
            variant="outline"
            onClick={() => queue.fetchNextPage()}
            disabled={queue.isFetchingNextPage}
          >
            {queue.isFetchingNextPage ? "Loading…" : "Load more"}
          </Button>
        ) : null}
      </CardContent>
    </Card>
  );
}

function ConflictTable({
  rows,
  canDecide,
  membershipId,
}: {
  rows: ConflictQueueItemOut[];
  canDecide: boolean;
  membershipId: string | null;
}) {
  const now = Date.now();
  return (
    <Table data-testid="conflict-queue-table">
      <TableHeader>
        <TableRow>
          <TableHead>Submitted</TableHead>
          <TableHead>Candidates</TableHead>
          <TableHead>Waiting</TableHead>
          <TableHead>SLA</TableHead>
          <TableHead>Assignee</TableHead>
          <TableHead>
            <span className="sr-only">Actions</span>
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((item) => (
          <TableRow key={item.conflict.id}>
            <TableCell>
              <Submitted conflict={item.conflict} />
            </TableCell>
            <TableCell className="whitespace-normal">
              <Candidates conflict={item.conflict} />
            </TableCell>
            <TableCell>
              <WaitingBadge enteredAt={item.entered_at} now={now} />
            </TableCell>
            <TableCell>
              <SlaBadge item={item} now={now} />
            </TableCell>
            <TableCell>
              <AssignmentControls
                conflictId={item.conflict.id}
                assignment={item.assignment}
                membershipId={membershipId}
                canDecide={canDecide}
              />
            </TableCell>
            <TableCell className="text-right">
              <Link
                className={buttonVariants({ variant: "outline", size: "sm" })}
                href={conflictHref(item.conflict.id)}
              >
                Open
              </Link>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/** The phone and the email the refused submission gave, each on its own line. */
function Submitted({ conflict }: { conflict: ConflictOut }) {
  const values = SUBMITTED_IDENTIFIERS.map((key) => ({
    key,
    value: submittedText(conflict.submitted, key),
  })).filter((entry) => entry.value !== "");
  if (values.length === 0) {
    return <span className="text-muted-foreground">—</span>;
  }
  return (
    <span className="flex flex-col font-mono text-xs">
      {values.map(({ key, value }) => (
        <span key={key}>{value}</span>
      ))}
    </span>
  );
}

/** The customers the submission's identifiers named, each MID opening its customer. */
function Candidates({ conflict }: { conflict: ConflictOut }) {
  return (
    <ul className="space-y-0.5">
      {conflict.candidates.map((candidate) => (
        <li key={candidate.id}>
          <Link
            className="font-mono text-xs hover:underline"
            href={`/customers/${candidate.mid}`}
          >
            {candidate.mid}
          </Link>{" "}
          <span className="font-medium">{candidate.full_name || "—"}</span>
        </li>
      ))}
    </ul>
  );
}

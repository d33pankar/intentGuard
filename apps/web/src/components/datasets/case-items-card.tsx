"use client";

import {
  type AnnotationItemOut,
  type AnnotationTaskOut,
  annotationItemsListInfiniteOptions,
} from "@intentguard/api-client";
import { useInfiniteQuery } from "@tanstack/react-query";
import Link from "next/link";
import { AddCaseForm } from "@/components/datasets/add-case-form";
import { ItemStatePill } from "@/components/datasets/dataset-pills";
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
import { itemWindowText } from "@/lib/datasets/cases";
import { itemHref } from "@/lib/datasets/routes";

const PAGE_SIZE = 50;

/** Each case: its place in the annotators' order, its window, its state and readings. */
function CasesTable({
  taskId,
  items,
}: {
  taskId: string;
  items: AnnotationItemOut[];
}) {
  return (
    <Table data-testid="case-items-table">
      <TableHeader>
        <TableRow>
          <TableHead>Case</TableHead>
          <TableHead>Window</TableHead>
          <TableHead>State</TableHead>
          <TableHead>Added by</TableHead>
          <TableHead className="text-right">Readings</TableHead>
          <TableHead>
            <span className="sr-only">Actions</span>
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {items.map((item, index) => (
          <TableRow key={item.id} data-testid="case-item-row">
            {/* Its place in the reading order: a case's position is a seeded rank. */}
            <TableCell className="tabular-nums">{index + 1}</TableCell>
            <TableCell data-testid="case-item-window">
              {itemWindowText(item) ?? "—"}
            </TableCell>
            <TableCell>
              <ItemStatePill state={item.state} />
            </TableCell>
            <TableCell
              className="text-muted-foreground"
              data-testid="case-item-added-by"
            >
              {item.added_by_display ?? "—"}
            </TableCell>
            <TableCell className="text-right tabular-nums">
              {item.annotation_count} of 2
            </TableCell>
            <TableCell className="text-right">
              <Link
                className={buttonVariants({ variant: "outline", size: "sm" })}
                href={itemHref(taskId, item.id)}
              >
                Open <span className="sr-only">case {index + 1}</span>
              </Link>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/**
 * A case task's cases (slice 4.9, `research.manage`), in the order
 * annotators read them (seeded, never the order they were added), each by
 * its window and state: never its customer or campaign, which lead to the
 * decision (ADR-0029), and who added it, who never labels it. While the
 * task is open, a case is added here by
 * customer, campaign and window, or from a windowed decision's page.
 */
export function CaseItemsCard({ task }: { task: AnnotationTaskOut }) {
  const items = useInfiniteQuery({
    ...annotationItemsListInfiniteOptions({
      path: { task_id: task.id },
      query: { limit: PAGE_SIZE },
    }),
    // The generated helper spreads the page param into the request, so the
    // first page is an empty override and later pages carry the cursor.
    initialPageParam: { path: { task_id: task.id }, query: {} },
    getNextPageParam: (last) => last.data?.next_cursor ?? null,
  });
  const rows = items.data?.pages.flatMap((p) => p.data?.items ?? []) ?? [];
  const open = task.status === "open";

  return (
    <Card data-testid="case-items">
      <CardHeader>
        <CardTitle>Cases</CardTitle>
        <CardDescription>
          Each case is one customer in one campaign over one window, read across
          its communications in time order. Annotators read them in a seeded
          order, and never see the customer, the campaign or a decision.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {open ? (
          <section className="space-y-2" aria-label="Add a case">
            <h3 className="text-sm font-medium">Add a case</h3>
            <AddCaseForm taskId={task.id} />
          </section>
        ) : null}
        {items.isPending ? <Skeleton className="h-16 w-full" /> : null}
        {items.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(items.error)}
          </p>
        ) : null}
        {items.isSuccess && rows.length === 0 ? (
          <p
            className="text-sm text-muted-foreground"
            data-testid="case-items-empty"
          >
            No case yet: add one here, or from a windowed decision&apos;s page
            (&ldquo;Add to a case task&rdquo;).
          </p>
        ) : null}
        {rows.length > 0 ? <CasesTable taskId={task.id} items={rows} /> : null}
        {items.hasNextPage ? (
          <Button
            variant="outline"
            onClick={() => items.fetchNextPage()}
            disabled={items.isFetchingNextPage}
          >
            {items.isFetchingNextPage ? "Loading…" : "Load more"}
          </Button>
        ) : null}
      </CardContent>
    </Card>
  );
}

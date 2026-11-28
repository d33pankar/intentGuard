"use client";

import {
  type AnnotationItemOut,
  annotationItemsListInfiniteOptions,
} from "@intentguard/api-client";
import { useInfiniteQuery } from "@tanstack/react-query";
import Link from "next/link";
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
import { annotationLabelName } from "@/lib/datasets/vocabulary";

const PAGE_SIZE = 50;

/** The two readings of a disputed item, in the order they were recorded. */
function Readings({ item }: { item: AnnotationItemOut }) {
  return (
    <ul className="space-y-0.5">
      {item.annotations.map((annotation) => (
        <li key={annotation.id}>
          <span className="font-medium">
            {annotationLabelName(annotation.label)}
          </span>{" "}
          <span className="text-xs text-muted-foreground">
            {annotation.annotator_display}
          </span>
        </li>
      ))}
    </ul>
  );
}

/**
 * What names a disputed item in the table: a communication's place in its
 * task; a case's row in the list and its window, since a case's position is
 * a rank in a server-keyed order, never a number to show (slice 4.9).
 */
function itemName(
  item: AnnotationItemOut,
  row: number,
): {
  label: string;
  window: string | null;
} {
  return item.kind === "case"
    ? { label: `Case ${row}`, window: itemWindowText(item) }
    : { label: String(item.position), window: null };
}

/** Each disputed item: its place, both readings, and the way to settle it. */
function DisputedTable({
  taskId,
  items,
}: {
  taskId: string;
  items: AnnotationItemOut[];
}) {
  return (
    <Table data-testid="disputed-items-table">
      <TableHeader>
        <TableRow>
          <TableHead>Item</TableHead>
          <TableHead>Readings</TableHead>
          <TableHead>
            <span className="sr-only">Actions</span>
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {items.map((item, index) => {
          const name = itemName(item, index + 1);
          return (
            <TableRow key={item.id} data-testid="disputed-item-row">
              <TableCell
                className="align-top tabular-nums"
                data-testid="disputed-item-name"
              >
                {name.label}
                {name.window ? (
                  <span className="block text-xs text-muted-foreground">
                    {name.window}
                  </span>
                ) : null}
              </TableCell>
              <TableCell className="align-top whitespace-normal">
                <Readings item={item} />
              </TableCell>
              <TableCell className="text-right align-top">
                <Link
                  className={buttonVariants({
                    variant: "outline",
                    size: "sm",
                  })}
                  href={itemHref(taskId, item.id)}
                >
                  Adjudicate{" "}
                  <span className="sr-only">
                    {item.kind === "case"
                      ? name.label.toLowerCase()
                      : `item ${name.label}`}
                  </span>
                </Link>
              </TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}

/**
 * A task's disputed items, in the task's order (ADR-0029): two people gave
 * them different labels, and each waits for an adjudication before the task
 * can close. Both readings show: an item is disputed only once it has two.
 */
export function DisputedItemsCard({ taskId }: { taskId: string }) {
  const items = useInfiniteQuery({
    ...annotationItemsListInfiniteOptions({
      path: { task_id: taskId },
      query: { state: "disputed", limit: PAGE_SIZE },
    }),
    // The generated helper spreads the page param into the request, so the
    // first page is an empty override and later pages carry the cursor; its
    // type asks for the path the route needs, which is the key's own.
    initialPageParam: { path: { task_id: taskId }, query: {} },
    getNextPageParam: (last) => last.data?.next_cursor ?? null,
  });
  const rows = items.data?.pages.flatMap((p) => p.data?.items ?? []) ?? [];

  return (
    <Card data-testid="disputed-items">
      <CardHeader>
        <CardTitle>Disputed items</CardTitle>
        <CardDescription>
          Two people gave these items different labels. Settle each one with a
          final label before the task closes.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {items.isPending ? <Skeleton className="h-16 w-full" /> : null}
        {items.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(items.error)}
          </p>
        ) : null}
        {items.isSuccess && rows.length === 0 ? (
          <p
            className="text-sm text-muted-foreground"
            data-testid="disputed-items-empty"
          >
            No item is disputed.
          </p>
        ) : null}
        {rows.length > 0 ? (
          <DisputedTable taskId={taskId} items={rows} />
        ) : null}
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

"use client";

import {
  type AnnotationItemDetailOut,
  type AnnotationTaskOut,
  annotationItemsNextOptions,
  annotationTasksGetOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { AnnotateForm } from "@/components/datasets/annotate-form";
import { CaseRuleNote } from "@/components/datasets/annotation-case-card";
import { ItemReading } from "@/components/datasets/item-reading";
import { useFocusOnMount } from "@/components/datasets/use-focus-on-mount";
import { PageHeader } from "@/components/layout/page-header";
import { Button, buttonVariants } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import { DATASETS_HREF, taskHref } from "@/lib/datasets/routes";
import { nextItemOf } from "@/lib/datasets/tasks";

/**
 * Annotating a task, one item at a time (ADR-0029): the next item the
 * member has not read that still needs a reading, its text, and the form.
 * Annotation is blind: the page reads only the task (its name and
 * instructions) and the next item, which carries the text, its channel and
 * its day, or a case's texts in time order (slice 4.9), never another
 * person's label or the model's.
 *
 * The item stays on screen until the member saves it or the API sends them
 * on: it is not read again on focus, so it never changes under a reading.
 * Once the member has acted, focus follows them to the next item's labels,
 * or to the notice that nothing is left (`annotation_items_next`'s 204).
 */
export function AnnotatePanel({
  taskId,
  canAnnotate,
}: {
  taskId: string;
  canAnnotate: boolean;
}) {
  const [notice, setNotice] = useState<string | null>(null);
  // Set once a reading was saved or refused: from then on, focus follows.
  const [advanced, setAdvanced] = useState(false);
  const task = useQuery({
    ...annotationTasksGetOptions({ path: { task_id: taskId } }),
    enabled: canAnnotate,
  });
  const next = useQuery({
    ...annotationItemsNextOptions({ path: { task_id: taskId } }),
    enabled: canAnnotate,
    // A fresh item whenever the page opens, then the same one until it is saved.
    staleTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });

  if (!canAnnotate) {
    return (
      <p
        className="text-sm text-muted-foreground"
        data-testid="annotate-denied"
      >
        Owners, admins, reviewers and researchers annotate.
      </p>
    );
  }
  const current = task.data?.data ?? null;
  const item = nextItemOf(next.data);
  const acted = (message: string) => {
    setNotice(message);
    setAdvanced(true);
  };

  return (
    <div className="space-y-6" data-testid="annotate-panel">
      <PageHeader
        crumbs={[
          { href: DATASETS_HREF, label: "Datasets" },
          { href: taskHref(taskId), label: current?.name ?? "Task" },
        ]}
        title="Annotate"
        description={current?.name}
      />
      <Instructions task={current} />
      <output
        className="block min-h-5 text-sm text-muted-foreground"
        data-testid="annotate-notice"
      >
        {notice}
      </output>
      {item && next.isError ? (
        <p className="text-sm text-destructive">
          The next item could not be read ({problemMessage(next.error)}); this
          page shows the item as last read.
        </p>
      ) : null}
      {next.isPending ? (
        <Skeleton className="h-64 w-full" />
      ) : item ? (
        <ItemToRead
          taskId={taskId}
          item={item}
          total={current?.progress.total}
          advanced={advanced}
          onSaved={() =>
            acted(
              // A case's position is a seeded place, never a count to name.
              item.case ? "Saved the case." : `Saved item ${item.position}.`,
            )
          }
          onMoveOn={acted}
        />
      ) : next.isError ? (
        <ReadFailed error={next.error} onRetry={() => void next.refetch()} />
      ) : (
        <NothingLeft
          taskId={taskId}
          closed={current?.status === "closed"}
          focusOnMount={advanced}
        />
      )}
    </div>
  );
}

/** The task's instructions, above every item, when it has any. */
function Instructions({ task }: { task: AnnotationTaskOut | null }) {
  if (!task?.instructions) {
    return null;
  }
  return (
    <Card data-testid="annotate-instructions">
      <CardHeader>
        <CardTitle>Instructions</CardTitle>
      </CardHeader>
      <CardContent>
        <p className="whitespace-pre-wrap text-sm">{task.instructions}</p>
      </CardContent>
    </Card>
  );
}

/**
 * The item's text, or its case's texts, beside the form; the form is keyed
 * by the item, so each starts blank. A case gets one label, under the case
 * rule shown above the form.
 */
function ItemToRead({
  taskId,
  item,
  total,
  advanced,
  onSaved,
  onMoveOn,
}: {
  taskId: string;
  item: AnnotationItemDetailOut;
  total: number | undefined;
  advanced: boolean;
  onSaved: () => void;
  onMoveOn: (notice: string) => void;
}) {
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <ItemReading item={item} total={total} />
      <Card>
        <CardHeader>
          <CardTitle>Your reading</CardTitle>
          <CardDescription>
            {item.case
              ? "Read the case alone: nobody else's label is shown, and no model's."
              : "Read the text alone: nobody else's label is shown, and no model's."}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {item.added_by_you ? <AddedByYou /> : null}
          {item.case ? <CaseRuleNote /> : null}
          <AnnotateForm
            // A case read again with other texts starts blank: it is a new reading.
            key={`${item.id}:${item.case?.texts_digest ?? ""}`}
            taskId={taskId}
            itemId={item.id}
            kind={item.kind}
            textsDigest={item.case?.texts_digest}
            onSaved={onSaved}
            onMoveOn={onMoveOn}
            focusLabel={advanced}
          />
        </CardContent>
      </Card>
    </div>
  );
}

/**
 * Said before the reader tries (slice 4.9): the API refuses a case's reading
 * from the member who added it (409 `adder_not_blind`), who saw its decision.
 */
export function AddedByYou() {
  return (
    <p
      className="rounded-md border bg-muted/40 px-3 py-2 text-sm"
      data-testid="added-by-you"
    >
      You added this case, so another person labels it.
    </p>
  );
}

/** The first read of the next item failed: nothing reads it again on its own. */
function ReadFailed({
  error,
  onRetry,
}: {
  error: unknown;
  onRetry: () => void;
}) {
  return (
    <div className="space-y-3 text-sm" data-testid="annotate-error">
      <p className="text-destructive">
        {problemMessage(error, "The next item could not be read")}
      </p>
      <Button type="button" variant="outline" size="sm" onClick={onRetry}>
        Try again
      </Button>
    </div>
  );
}

/** No item is left for the member: every item still open has their reading, or the task closed. */
function NothingLeft({
  taskId,
  closed,
  focusOnMount,
}: {
  taskId: string;
  closed: boolean;
  focusOnMount: boolean;
}) {
  const box = useFocusOnMount<HTMLDivElement>(focusOnMount);
  return (
    <div
      ref={box}
      tabIndex={-1}
      className="space-y-3 rounded-lg border bg-muted/40 px-4 py-6 text-sm outline-none"
      data-testid="annotate-done"
    >
      <p className="font-medium">Nothing left for you.</p>
      <p className="text-muted-foreground">
        {closed
          ? "The task is closed: no more readings are recorded."
          : "You have read every item that still needs a reading; the items that wait for a second reading wait for someone else."}
      </p>
      <Link
        className={buttonVariants({ variant: "outline", size: "sm" })}
        href={taskHref(taskId)}
      >
        Back to the task
      </Link>
    </div>
  );
}

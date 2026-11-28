"use client";

import {
  type AnnotationItemDetailOut,
  annotationItemsGetOptions,
  annotationTasksGetOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { AdjudicationForm } from "@/components/datasets/adjudication-form";
import { CaseRuleNote } from "@/components/datasets/annotation-case-card";
import { ItemStatePill } from "@/components/datasets/dataset-pills";
import { ItemReading } from "@/components/datasets/item-reading";
import { Readings, Settled } from "@/components/datasets/item-readings";
import { useFocusOnMount } from "@/components/datasets/use-focus-on-mount";
import { PageHeader } from "@/components/layout/page-header";
import { buttonVariants } from "@/components/ui/button";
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
import { windowText } from "@/lib/windows";

const STATE_NOTES: Readonly<Record<string, string>> = {
  agreed: "Both readings gave the same label: there is nothing to settle.",
  unavailable:
    "The text was removed by retention before the item was settled: it can no longer be read.",
};

/** A case's state notes: the same states, read across the case's texts (slice 4.9). */
const CASE_STATE_NOTES: Readonly<Record<string, string>> = {
  agreed: STATE_NOTES.agreed,
  unavailable:
    "A text of this case was removed by retention before the case was settled: it can no longer be read whole.",
};

/** What an item that takes no adjudication says about itself; labels stay hidden below two. */
function stateNote(item: AnnotationItemDetailOut): string {
  if (item.state === "open" && item.added_by_you) {
    // The adder saw the case's decision: others read it, the adder may settle it.
    return "You added this case, so another person labels it. Its labels show here once two people have read it.";
  }
  if (item.state === "open") {
    return item.annotation_count === 0
      ? "Nobody has read this item yet. Its labels show here once two people have."
      : "This item waits for its second reading. Until it has two, nobody is shown its labels.";
  }
  const notes = item.case ? CASE_STATE_NOTES : STATE_NOTES;
  return notes[item.state] ?? "This item takes no adjudication.";
}

function StateNote({
  item,
  focusOnMount,
}: {
  item: AnnotationItemDetailOut;
  focusOnMount: boolean;
}) {
  const note = useFocusOnMount<HTMLParagraphElement>(focusOnMount);
  return (
    <p
      ref={note}
      tabIndex={-1}
      className="rounded-lg border bg-muted/40 px-4 py-3 text-sm outline-none"
      data-testid="adjudication-state"
    >
      {stateNote(item)}
    </p>
  );
}

/**
 * What the page offers for the item's state, beyond its readings: the form
 * for a dispute, else the outcome, which takes focus when it replaced the
 * form (`acted`).
 */
function Outcome({
  taskId,
  item,
  acted,
  onSettled,
  onChanged,
}: {
  taskId: string;
  item: AnnotationItemDetailOut;
  acted: boolean;
  onSettled: () => void;
  onChanged: (notice: string) => void;
}) {
  if (item.state === "disputed") {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Settle the dispute</CardTitle>
          <CardDescription>
            The two readings disagree. Your final label becomes the item&apos;s
            labelled example.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {item.case ? <CaseRuleNote /> : null}
          <AdjudicationForm
            key={item.case?.texts_digest ?? item.id}
            taskId={taskId}
            itemId={item.id}
            kind={item.kind}
            textsDigest={item.case?.texts_digest}
            onSettled={onSettled}
            onChanged={onChanged}
          />
        </CardContent>
      </Card>
    );
  }
  if (item.adjudication) {
    return <Settled adjudication={item.adjudication} focusOnMount={acted} />;
  }
  return <StateNote item={item} focusOnMount={acted} />;
}

/** The item's place and state, under its task, with the way back to the task. */
function ItemHeader({
  taskId,
  taskName,
  item,
}: {
  taskId: string;
  taskName: string;
  item: AnnotationItemDetailOut;
}) {
  return (
    <PageHeader
      crumbs={[
        { href: DATASETS_HREF, label: "Datasets" },
        { href: taskHref(taskId), label: taskName },
      ]}
      title={
        <span className="flex flex-wrap items-center gap-3">
          <span data-testid="item-title">
            {item.case
              ? `Case, ${windowText(item.case)}`
              : `Item ${item.position}`}
          </span>
          <ItemStatePill state={item.state} />
        </span>
      }
      description={taskName}
      actions={
        <Link
          className={buttonVariants({ variant: "outline" })}
          href={taskHref(taskId)}
        >
          Back to the task
        </Link>
      }
    />
  );
}

/**
 * One item of a task, for adjudication (ADR-0029, `research.manage`): its
 * text, or its case's texts in time order (slice 4.9), both annotations side by side once it has two, and for a disputed
 * item the form that records the final label. Before an item has two
 * readings the API shows nobody its labels, and neither does the page.
 */
export function AdjudicationPanel({
  taskId,
  itemId,
  canManage,
}: {
  taskId: string;
  itemId: string;
  canManage: boolean;
}) {
  const [acted, setActed] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const task = useQuery({
    ...annotationTasksGetOptions({ path: { task_id: taskId } }),
    enabled: canManage,
  });
  const item = useQuery({
    ...annotationItemsGetOptions({
      path: { task_id: taskId, item_id: itemId },
    }),
    enabled: canManage,
  });

  if (!canManage) {
    return (
      <p
        className="text-sm text-muted-foreground"
        data-testid="adjudication-denied"
      >
        Owners, admins and researchers settle disputed items.
      </p>
    );
  }
  if (item.isPending) {
    return <Skeleton className="h-40 w-full" />;
  }
  const detail = item.data?.data;
  if (!detail) {
    return (
      <p className="text-sm text-destructive">
        {problemMessage(item.error, "Item not found")}
      </p>
    );
  }
  const taskName = task.data?.data?.name ?? "Task";

  return (
    <div className="space-y-6" data-testid="adjudication-panel">
      <ItemHeader taskId={taskId} taskName={taskName} item={detail} />
      <ItemReading item={detail} />
      {detail.annotations.length > 0 ? (
        <Readings annotations={detail.annotations} />
      ) : detail.mine ? (
        <Readings annotations={[detail.mine]} own />
      ) : null}
      <output
        className="block min-h-5 text-sm text-muted-foreground"
        data-testid="adjudication-notice"
      >
        {notice}
      </output>
      <Outcome
        taskId={taskId}
        item={detail}
        acted={acted}
        onSettled={() => setActed(true)}
        onChanged={(message) => {
          setNotice(message);
          setActed(true);
        }}
      />
    </div>
  );
}

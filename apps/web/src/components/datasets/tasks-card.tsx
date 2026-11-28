"use client";

import {
  type AnnotationTaskOut,
  annotationTasksListInfiniteOptions,
} from "@intentguard/api-client";
import { useInfiniteQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useId, useState } from "react";
import { TaskStatusPill } from "@/components/datasets/dataset-pills";
import { NewTaskDialog } from "@/components/datasets/new-task-dialog";
import {
  ReadProgressBar,
  readTwiceText,
} from "@/components/datasets/task-progress-card";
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
import { counted } from "@/lib/batches";
import { formatShare, NOT_DEFINED } from "@/lib/datasets/figures";
import { annotateHref, taskHref } from "@/lib/datasets/routes";
import { TASK_STATUSES, taskStatusLabel } from "@/lib/datasets/vocabulary";
import { formatDate } from "@/lib/format";
import { cn } from "@/lib/utils";

const PAGE_SIZE = 50;

/**
 * The organization's annotation tasks, newest first, with their progress and
 * raw agreement, narrowed by status; the open ones offer annotation.
 * Research managers also start tasks here.
 */
export function TasksCard({ canManage }: { canManage: boolean }) {
  const statusId = useId();
  const [status, setStatus] = useState("");
  const list = useInfiniteQuery({
    ...annotationTasksListInfiniteOptions({
      query: {
        status: TASK_STATUSES.find((s) => s === status) ?? null,
        limit: PAGE_SIZE,
      },
    }),
    // The generated helper spreads the page param into the request, so the
    // first page is an empty override and later pages carry the cursor.
    initialPageParam: { query: {} },
    getNextPageParam: (last) => last.data?.next_cursor ?? null,
  });
  const rows = list.data?.pages.flatMap((p) => p.data?.items ?? []) ?? [];

  return (
    <Card data-testid="tasks-card">
      <CardHeader>
        <CardTitle>Annotation tasks</CardTitle>
        <CardDescription>
          Newest first. Two people read each item without seeing each
          other&apos;s label or the model&apos;s; the agreement is the share of
          items read twice whose labels match.
        </CardDescription>
        {canManage ? (
          <CardAction>
            <NewTaskDialog />
          </CardAction>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="space-y-1.5">
          <Label htmlFor={statusId}>Status</Label>
          <NativeSelect
            id={statusId}
            value={status}
            onChange={(e) => setStatus(e.target.value)}
          >
            <NativeSelectOption value="">Any status</NativeSelectOption>
            {TASK_STATUSES.map((s) => (
              <NativeSelectOption key={s} value={s}>
                {taskStatusLabel(s)}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </div>
        {list.isPending ? <Skeleton className="h-24 w-full" /> : null}
        {list.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(list.error)}
          </p>
        ) : null}
        {list.isSuccess && rows.length === 0 ? (
          <p
            className="text-sm text-muted-foreground"
            data-testid="tasks-empty"
          >
            {status
              ? "No tasks match this status."
              : "No annotation tasks yet."}
          </p>
        ) : null}
        {rows.length > 0 ? <TasksTable tasks={rows} /> : null}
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

/** A task's raw agreement and the items it is over, or "not defined" before any. */
function RawAgreement({ task }: { task: AnnotationTaskOut }) {
  const { value, n } = task.raw_agreement;
  return (
    <span className="flex flex-col" data-testid="task-agreement">
      <span
        className={cn(
          "tabular-nums",
          value === null ? "text-muted-foreground" : "font-medium",
        )}
      >
        {value === null ? NOT_DEFINED : formatShare(value)}
      </span>
      <span className="text-xs text-muted-foreground tabular-nums">
        n = {n.toLocaleString("en")}
      </span>
    </span>
  );
}

function TasksTable({ tasks }: { tasks: AnnotationTaskOut[] }) {
  return (
    <Table data-testid="tasks-table">
      <TableHeader>
        <TableRow>
          <TableHead>Task</TableHead>
          <TableHead>Status</TableHead>
          <TableHead>Progress</TableHead>
          <TableHead>Agreement</TableHead>
          <TableHead>Created</TableHead>
          <TableHead>
            <span className="sr-only">Actions</span>
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {tasks.map((task) => (
          <TableRow key={task.id} data-testid="task-row">
            <TableCell className="align-top">
              <span className="flex flex-col">
                <Link
                  className="font-medium hover:underline"
                  href={taskHref(task.id)}
                >
                  {task.name}
                </Link>
                <span className="text-xs text-muted-foreground">
                  {task.kind === "case"
                    ? counted(task.progress.total, "case", "cases")
                    : counted(task.progress.total, "item", "items")}
                </span>
              </span>
            </TableCell>
            <TableCell className="align-top">
              <TaskStatusPill status={task.status} />
            </TableCell>
            <TableCell className="min-w-32 align-top">
              <ReadProgressBar
                progress={task.progress}
                label={`Items read twice, ${task.name}`}
              />
              <span className="mt-1 block text-xs text-muted-foreground tabular-nums">
                {readTwiceText(task.progress)}
              </span>
            </TableCell>
            <TableCell className="align-top">
              <RawAgreement task={task} />
            </TableCell>
            <TableCell className="align-top">
              <span className="flex flex-col">
                <time dateTime={task.created_at}>
                  {formatDate(task.created_at)}
                </time>
                <span className="text-xs text-muted-foreground">
                  {task.created_by_display}
                </span>
              </span>
            </TableCell>
            <TableCell className="text-right align-top">
              {task.status === "open" ? (
                <Link
                  className={buttonVariants({ variant: "outline", size: "sm" })}
                  href={annotateHref(task.id)}
                >
                  Annotate <span className="sr-only">{task.name}</span>
                </Link>
              ) : null}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

"use client";

import {
  type AnnotationTaskOut,
  annotationTasksAgreementOptions,
  annotationTasksGetOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { type RefObject, useRef } from "react";
import { AgreementCard } from "@/components/datasets/agreement-card";
import { CaseItemsCard } from "@/components/datasets/case-items-card";
import { CloseTaskDialog } from "@/components/datasets/close-task-dialog";
import { TaskStatusPill } from "@/components/datasets/dataset-pills";
import { DisputedItemsCard } from "@/components/datasets/disputed-items-card";
import { TaskProgressCard } from "@/components/datasets/task-progress-card";
import { TaskSummaryCard } from "@/components/datasets/task-summary-card";
import { VersionDialog } from "@/components/datasets/version-dialog";
import { PageHeader } from "@/components/layout/page-header";
import { buttonVariants } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import { counted } from "@/lib/batches";
import { annotateHref, DATASETS_HREF } from "@/lib/datasets/routes";
import { formatDate } from "@/lib/format";

/**
 * One annotation task, full page (ADR-0029): its items by state and how they
 * were chosen. Annotators get the way to annotate while it is open.
 * Research managers also get a case task's cases, with the way to add one
 * (slice 4.9), the agreement figures, the disputed items to settle, and the
 * actions: close the open task, then cut a dataset version
 * from it.
 */
export function TaskDetail({
  taskId,
  canAnnotate,
  canManage,
}: {
  taskId: string;
  /** `datasets.annotate`: read the task and annotate it. */
  canAnnotate: boolean;
  /** `research.manage`: agreement, disputes, close and cut. */
  canManage: boolean;
}) {
  // Where focus goes once the close dialog has closed and its button has gone.
  const heading = useRef<HTMLSpanElement>(null);
  const task = useQuery({
    ...annotationTasksGetOptions({ path: { task_id: taskId } }),
    enabled: canAnnotate,
  });

  if (!canAnnotate) {
    return (
      <p className="text-sm text-muted-foreground" data-testid="task-denied">
        Owners, admins, reviewers and researchers work on annotation tasks.
      </p>
    );
  }
  if (task.isPending) {
    return <Skeleton className="h-40 w-full" />;
  }
  const t = task.data?.data;
  if (!t) {
    return (
      <p className="text-sm text-destructive">
        {problemMessage(task.error, "Annotation task not found")}
      </p>
    );
  }

  return (
    <div className="space-y-6" data-testid="task-detail">
      <TaskHeader task={t} canManage={canManage} heading={heading} />
      {task.isError ? (
        <p className="text-sm text-muted-foreground">
          The task could not be read again ({problemMessage(task.error)}); this
          page shows it as last read.
        </p>
      ) : null}
      <div className="grid gap-6 lg:grid-cols-2">
        <TaskProgressCard progress={t.progress} />
        <TaskSummaryCard task={t} />
      </div>
      {canManage && t.kind === "case" ? <CaseItemsCard task={t} /> : null}
      {canManage ? <TaskAgreement taskId={taskId} /> : null}
      {canManage ? <DisputedItemsCard taskId={taskId} /> : null}
    </div>
  );
}

/**
 * The task's name and status, its size and creator, and what may be done:
 * annotate an open task; for research managers, close it, then cut a
 * version from it. `heading` takes focus once the close dialog has gone.
 */
function TaskHeader({
  task,
  canManage,
  heading,
}: {
  task: AnnotationTaskOut;
  canManage: boolean;
  heading: RefObject<HTMLSpanElement | null>;
}) {
  const open = task.status === "open";
  return (
    <PageHeader
      crumbs={[{ href: DATASETS_HREF, label: "Datasets" }]}
      title={
        <span
          ref={heading}
          tabIndex={-1}
          className="flex flex-wrap items-center gap-3 outline-none"
        >
          <span data-testid="task-title">{task.name}</span>
          <TaskStatusPill status={task.status} />
        </span>
      }
      description={`${task.kind === "case" ? counted(task.progress.total, "case", "cases") : counted(task.progress.total, "item", "items")} · created by ${task.created_by_display} · ${formatDate(task.created_at)}`}
      actions={
        <div className="flex flex-wrap justify-end gap-2">
          {open ? (
            <Link className={buttonVariants()} href={annotateHref(task.id)}>
              Annotate
            </Link>
          ) : null}
          {canManage ? (
            <>
              <CloseTaskDialog task={task} returnFocus={heading} />
              {open ? null : <VersionDialog task={task} />}
            </>
          ) : null}
        </div>
      }
    />
  );
}

/** The task's agreement figures, once read (`research.manage`). */
function TaskAgreement({ taskId }: { taskId: string }) {
  const agreement = useQuery(
    annotationTasksAgreementOptions({ path: { task_id: taskId } }),
  );
  if (agreement.isPending) {
    return <Skeleton className="h-40 w-full" />;
  }
  const figures = agreement.data?.data;
  if (!figures) {
    return (
      <p className="text-sm text-destructive">
        {problemMessage(agreement.error, "The agreement could not be read")}
      </p>
    );
  }
  return <AgreementCard agreement={figures} />;
}

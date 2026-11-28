"use client";

import { DatasetsCard } from "@/components/datasets/datasets-card";
import { TasksCard } from "@/components/datasets/tasks-card";

/**
 * Annotation and its datasets (ADR-0029). Annotators see the tasks, with
 * their progress and raw agreement, and annotate the open ones. Research
 * managers also start tasks, and see the datasets with their versions: the
 * project's, registered from the repository, and the organization's own,
 * cut from closed tasks.
 */
export function DatasetsPanel({
  canAnnotate,
  canManage,
}: {
  canAnnotate: boolean;
  canManage: boolean;
}) {
  if (!canAnnotate) {
    return (
      <p
        className="text-sm text-muted-foreground"
        data-testid="datasets-denied"
      >
        Owners, admins, reviewers and researchers annotate; owners, admins and
        researchers also manage the datasets.
      </p>
    );
  }
  return (
    <div className="space-y-6">
      <TasksCard canManage={canManage} />
      {canManage ? <DatasetsCard /> : null}
    </div>
  );
}

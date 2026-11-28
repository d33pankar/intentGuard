import type { Metadata } from "next";
import { Suspense } from "react";
import { TaskDetail } from "@/components/datasets/task-detail";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Annotation task" };

type Params = Promise<{ taskId: string }>;

/**
 * The route names the task, request data read inside the page's Suspense
 * boundary. Annotators read it; research managers also see its agreement
 * and disputes, close it and cut versions. Keyed by the task, so another
 * task's page starts afresh.
 */
async function Task({ params }: { params: Params }) {
  const { taskId } = await params;
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return (
    <TaskDetail
      key={taskId}
      taskId={taskId}
      canAnnotate={can(role, "datasets.annotate")}
      canManage={can(role, "research.manage")}
    />
  );
}

export default function TaskPage({ params }: { params: Params }) {
  return (
    <div className="mx-auto w-full max-w-5xl">
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Task params={params} />
      </Suspense>
    </div>
  );
}

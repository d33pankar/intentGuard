import type { Metadata } from "next";
import { Suspense } from "react";
import { AnnotatePanel } from "@/components/datasets/annotate-panel";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Annotate" };

type Params = Promise<{ taskId: string }>;

/**
 * The route names the task, request data read inside the page's Suspense
 * boundary. Keyed by the task, so another task's items start afresh.
 */
async function Annotate({ params }: { params: Params }) {
  const { taskId } = await params;
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return (
    <AnnotatePanel
      key={taskId}
      taskId={taskId}
      canAnnotate={can(role, "datasets.annotate")}
    />
  );
}

export default function AnnotatePage({ params }: { params: Params }) {
  return (
    <div className="mx-auto w-full max-w-5xl">
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Annotate params={params} />
      </Suspense>
    </div>
  );
}

import type { Metadata } from "next";
import { Suspense } from "react";
import { AdjudicationPanel } from "@/components/datasets/adjudication-panel";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Annotation item" };

type Params = Promise<{ taskId: string; itemId: string }>;

/**
 * The route names the task and the item, request data read inside the
 * page's Suspense boundary. Research managers settle disputes here. Keyed by
 * the item, so another item's page starts afresh.
 */
async function Item({ params }: { params: Params }) {
  const { taskId, itemId } = await params;
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return (
    <AdjudicationPanel
      key={itemId}
      taskId={taskId}
      itemId={itemId}
      canManage={can(role, "research.manage")}
    />
  );
}

export default function ItemPage({ params }: { params: Params }) {
  return (
    <div className="mx-auto w-full max-w-5xl">
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Item params={params} />
      </Suspense>
    </div>
  );
}

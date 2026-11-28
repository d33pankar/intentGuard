import type { Metadata } from "next";
import { Suspense } from "react";
import { ExperimentsDenied } from "@/components/experiments/experiments-denied";
import { RunDetail } from "@/components/experiments/run-detail";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Experiment run" };

type Params = Promise<{ runId: string }>;

/**
 * The route names the run, request data read inside the page's Suspense
 * boundary. Research managers read runs (`research.manage`); the run's
 * model links to its page, and every member reads models. Keyed by the run.
 */
async function Run({ params }: { params: Params }) {
  const { runId } = await params;
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  if (!can(role, "research.manage")) {
    return <ExperimentsDenied />;
  }
  return <RunDetail key={runId} runId={runId} />;
}

export default function RunPage({ params }: { params: Params }) {
  return (
    <div className="mx-auto w-full max-w-6xl">
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Run params={params} />
      </Suspense>
    </div>
  );
}

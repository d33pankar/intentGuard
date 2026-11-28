import type { Metadata } from "next";
import { Suspense } from "react";
import { ExperimentsDenied } from "@/components/experiments/experiments-denied";
import { HypothesesPanel } from "@/components/experiments/hypotheses-panel";
import { RunsPanel } from "@/components/experiments/runs-panel";
import { PageHeader } from "@/components/layout/page-header";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Experiments" };

/**
 * Research managers read the hypotheses' verdicts and the runs behind them
 * (`research.manage`); everyone else is told who does.
 */
async function Experiments() {
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return can(role, "research.manage") ? (
    <>
      <HypothesesPanel />
      <RunsPanel />
    </>
  ) : (
    <ExperimentsDenied />
  );
}

export default function ExperimentsPage() {
  return (
    <div className="mx-auto w-full max-w-6xl space-y-6">
      <PageHeader
        title="Experiments"
        description="The hypotheses' verdicts and the research runs behind every reported number: what was scored, with which model, on which dataset version, at which commit."
      />
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Experiments />
      </Suspense>
    </div>
  );
}

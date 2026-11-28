import type { Metadata } from "next";
import { Suspense } from "react";
import { BatchesPanel } from "@/components/batches/batches-panel";
import { PageHeader } from "@/components/layout/page-header";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Batches" };

async function Batches() {
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return <BatchesPanel canIngest={can(role, "communications.ingest")} />;
}

export default function BatchesPage() {
  return (
    <div className="mx-auto w-full max-w-5xl space-y-6">
      <PageHeader
        title="Batches"
        description="Communications submitted together, from a file or the API, and what came of each one."
      />
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Batches />
      </Suspense>
    </div>
  );
}

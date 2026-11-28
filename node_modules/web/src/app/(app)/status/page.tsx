import type { Metadata } from "next";
import { Suspense } from "react";
import { PageHeader } from "@/components/layout/page-header";
import { StatusPanel } from "@/components/status/status-panel";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Customer status" };

/** Any member reads the statuses; `data.export` holders also download them. */
async function Status() {
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return <StatusPanel canExport={can(role, "data.export")} />;
}

export default function StatusPage() {
  return (
    <div className="mx-auto w-full max-w-5xl space-y-6">
      <PageHeader
        title="Customer status"
        description="Where each customer stands in each campaign, from the attempts to reach them, their calls and the decisions."
      />
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Status />
      </Suspense>
    </div>
  );
}

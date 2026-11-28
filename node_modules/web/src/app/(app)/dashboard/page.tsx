import type { Metadata } from "next";
import { Suspense } from "react";
import { DashboardPanel } from "@/components/dashboard/dashboard-panel";
import { PageHeader } from "@/components/layout/page-header";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Dashboard" };

async function Overview() {
  const me = await requireSession();
  const active = activeMembership(me);
  return (
    <DashboardPanel
      orgName={active?.org.name ?? ""}
      canExport={can(active?.role, "data.export")}
    />
  );
}

export default function DashboardPage() {
  return (
    <div className="mx-auto w-full max-w-6xl space-y-6">
      <PageHeader
        title="Dashboard"
        description="Decisions, activity and score distribution for the organization."
      />
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Overview />
      </Suspense>
    </div>
  );
}

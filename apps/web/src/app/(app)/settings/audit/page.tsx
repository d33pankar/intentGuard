import type { Metadata } from "next";
import { Suspense } from "react";
import { AuditLogPanel } from "@/components/settings/audit-log-panel";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Audit log" };

async function Audit() {
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return <AuditLogPanel canView={can(role, "audit.view")} />;
}

export default function AuditLogPage() {
  return (
    <Suspense
      fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
    >
      <Audit />
    </Suspense>
  );
}

import type { Metadata } from "next";
import { Suspense } from "react";
import { CustomersPanel } from "@/components/customers/customers-panel";
import { PageHeader } from "@/components/layout/page-header";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Customers" };

async function Customers() {
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return <CustomersPanel canIngest={can(role, "communications.ingest")} />;
}

export default function CustomersPage() {
  return (
    <div className="mx-auto w-full max-w-5xl space-y-6">
      <PageHeader
        title="Customers"
        description="Every customer is keyed by a system-assigned MID and resolved from phone or email."
      />
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Customers />
      </Suspense>
    </div>
  );
}

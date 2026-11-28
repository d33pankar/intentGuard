import type { Metadata } from "next";
import { Suspense } from "react";
import { CustomerDetail } from "@/components/customers/customer-detail";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Customer" };

async function Customer({ params }: { params: Promise<{ mid: string }> }) {
  const { mid } = await params;
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return (
    <CustomerDetail
      mid={mid}
      canIngest={can(role, "communications.ingest")}
      canViewAudit={can(role, "audit.view")}
    />
  );
}

export default function CustomerPage({
  params,
}: {
  params: Promise<{ mid: string }>;
}) {
  return (
    <div className="mx-auto w-full max-w-5xl">
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Customer params={params} />
      </Suspense>
    </div>
  );
}

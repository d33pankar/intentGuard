import type { Metadata } from "next";
import { Suspense } from "react";
import { ContactsPanel } from "@/components/contacts/contacts-panel";
import { PageHeader } from "@/components/layout/page-header";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Contacts" };

async function Contacts() {
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return (
    <ContactsPanel
      canIngest={can(role, "communications.ingest")}
      canExport={can(role, "data.export")}
    />
  );
}

export default function ContactsPage() {
  return (
    <div className="mx-auto w-full max-w-5xl space-y-6">
      <PageHeader
        title="Contacts"
        description="Every attempt to reach a customer, from a dialer, a CRM or a file."
      />
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Contacts />
      </Suspense>
    </div>
  );
}

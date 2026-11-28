import type { Metadata } from "next";
import { Suspense } from "react";
import { ContactImportForm } from "@/components/contacts/contact-import-form";
import { PageHeader } from "@/components/layout/page-header";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Import contact attempts" };

async function Import() {
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return <ContactImportForm canIngest={can(role, "communications.ingest")} />;
}

export default function ContactImportPage() {
  return (
    <div className="mx-auto w-full max-w-5xl space-y-6">
      <PageHeader
        crumbs={[{ href: "/contacts", label: "Contacts" }]}
        title="Import contact attempts"
        description="A file of attempts, recorded row by row. A known event id changes nothing, so a file can be imported again safely."
      />
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Import />
      </Suspense>
    </div>
  );
}

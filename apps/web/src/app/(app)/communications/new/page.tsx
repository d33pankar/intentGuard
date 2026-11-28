import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { IngestForm } from "@/components/communications/ingest-form";
import { PageHeader } from "@/components/layout/page-header";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Score a communication" };

async function Ingest() {
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  if (!can(role, "communications.ingest")) {
    redirect("/communications");
  }
  return <IngestForm />;
}

export default function NewCommunicationPage() {
  return (
    <div className="mx-auto w-full max-w-5xl space-y-6">
      <PageHeader
        title="Score a communication"
        description="A call's transcript, a customer's email or a feedback form; the result arrives within seconds."
      />
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Ingest />
      </Suspense>
    </div>
  );
}

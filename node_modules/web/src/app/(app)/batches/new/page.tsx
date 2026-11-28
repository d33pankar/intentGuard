import type { Metadata } from "next";
import { Suspense } from "react";
import { BatchUploadForm } from "@/components/batches/batch-upload-form";
import { PageHeader } from "@/components/layout/page-header";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Upload a batch" };

async function Upload() {
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return <BatchUploadForm canIngest={can(role, "communications.ingest")} />;
}

export default function BatchUploadPage() {
  return (
    <div className="mx-auto w-full max-w-5xl space-y-6">
      <PageHeader
        crumbs={[{ href: "/batches", label: "Batches" }]}
        title="Upload a batch"
        description="A file of communications, each checked and stored as a single upload is. The batch's page follows them as they are ingested."
      />
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Upload />
      </Suspense>
    </div>
  );
}

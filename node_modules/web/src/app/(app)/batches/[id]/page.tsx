import type { Metadata } from "next";
import { Suspense } from "react";
import { BatchDetail } from "@/components/batches/batch-detail";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Batch" };

type Params = Promise<{ id: string }>;

/**
 * The route names the batch, request data read inside the page's Suspense
 * boundary. Every member follows a batch; ingest holders may cancel one.
 * The detail is keyed by the batch, so another batch's page starts afresh.
 */
async function Batch({ params }: { params: Params }) {
  const { id } = await params;
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return (
    <BatchDetail
      key={id}
      batchId={id}
      canIngest={can(role, "communications.ingest")}
    />
  );
}

export default function BatchPage({ params }: { params: Params }) {
  return (
    <div className="mx-auto w-full max-w-5xl">
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Batch params={params} />
      </Suspense>
    </div>
  );
}

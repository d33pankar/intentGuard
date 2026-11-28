import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { CommunicationsPanel } from "@/components/communications/communications-panel";
import { PageHeader } from "@/components/layout/page-header";
import { Button } from "@/components/ui/button";
import { batchParam } from "@/lib/batches";
import { requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Communications" };

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

/**
 * A batch's page links here with `?batch=<id>` to list the communications
 * it created: request data, read inside the page's Suspense boundary.
 */
async function Communications({
  searchParams,
}: {
  searchParams: SearchParams;
}) {
  const query = await searchParams;
  await requireSession();
  return <CommunicationsPanel batchId={batchParam(query.batch)} />;
}

export default function CommunicationsPage({
  searchParams,
}: {
  searchParams: SearchParams;
}) {
  return (
    <div className="mx-auto w-full max-w-5xl space-y-6">
      <PageHeader
        title="Communications"
        description="Scored calls, emails and feedback forms, and their decisions."
        actions={
          <Button
            nativeButton={false}
            render={<Link href="/communications/new" />}
          >
            Score a communication
          </Button>
        }
      />
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Communications searchParams={searchParams} />
      </Suspense>
    </div>
  );
}

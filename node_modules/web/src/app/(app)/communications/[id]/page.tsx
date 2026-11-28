import type { Metadata } from "next";
import { Suspense } from "react";
import { CommunicationDetail } from "@/components/communications/communication-detail";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Communication" };

async function Communication({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return (
    <CommunicationDetail
      communicationId={id}
      canReview={can(role, "reviews.decide")}
      canManage={can(role, "catalog.manage")}
      canResearch={can(role, "research.manage")}
    />
  );
}

export default function CommunicationPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  return (
    <div className="mx-auto w-full max-w-5xl">
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Communication params={params} />
      </Suspense>
    </div>
  );
}

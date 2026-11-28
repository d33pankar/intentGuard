import type { Metadata } from "next";
import { Suspense } from "react";
import { CampaignDetail } from "@/components/catalog/campaign-detail";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Campaign" };

async function Campaign({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return (
    <CampaignDetail
      campaignId={id}
      canManage={can(role, "catalog.manage")}
      canViewAudit={can(role, "audit.view")}
      canResearch={can(role, "research.manage")}
    />
  );
}

export default function CampaignPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  return (
    <div className="mx-auto w-full max-w-5xl">
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Campaign params={params} />
      </Suspense>
    </div>
  );
}

import type { Metadata } from "next";
import { Suspense } from "react";
import { ModelDetail } from "@/components/models/model-detail";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";
import { modelTab, searchParam } from "@/lib/shadow";

export const metadata: Metadata = { title: "Model" };

type Params = Promise<{ modelId: string }>;
type SearchParams = Promise<Record<string, string | string[] | undefined>>;

/**
 * The route names the version, request data read inside the page's Suspense
 * boundary. Every member reads it; owners and admins promote and demote
 * (`models.promote`), reading the runs that evaluated it
 * (`research.manage`), with which the page also compares it with the model
 * that decided the calls it shadowed (ADR-0032). A link may open that tab on
 * a campaign and a prompt style (`?tab=comparison&campaign=<id>&style=`).
 * Keyed by the version.
 */
async function Model({
  params,
  searchParams,
}: {
  params: Params;
  searchParams?: SearchParams;
}) {
  const { modelId } = await params;
  const query = (await searchParams) ?? {};
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  const canReadRuns = can(role, "research.manage");
  return (
    <ModelDetail
      key={modelId}
      modelId={modelId}
      canPromote={can(role, "models.promote")}
      canReadRuns={canReadRuns}
      canViewAudit={can(role, "audit.view")}
      initialTab={canReadRuns ? modelTab(query.tab) : "overview"}
      initialCampaignId={searchParam(query.campaign)}
      initialStyle={searchParam(query.style)}
    />
  );
}

export default function ModelPage({
  params,
  searchParams,
}: {
  params: Params;
  searchParams?: SearchParams;
}) {
  return (
    <div className="mx-auto w-full max-w-5xl">
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Model params={params} searchParams={searchParams} />
      </Suspense>
    </div>
  );
}

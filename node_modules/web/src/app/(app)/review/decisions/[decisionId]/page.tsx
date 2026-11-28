import type { Metadata } from "next";
import { Suspense } from "react";
import { ReviewDecisionDetail } from "@/components/review/review-decision-detail";
import { can } from "@/lib/permissions";
import { idFromSearchParam } from "@/lib/reviews";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Review a decision" };

type Params = Promise<{ decisionId: string }>;
type SearchParams = Promise<Record<string, string | string[] | undefined>>;

/**
 * The route names the decision; the queue link adds the communication behind
 * it (`?communication=<id>`, an id, not a secret) so the page can show the
 * transcript. Both are request data, read inside the page's Suspense boundary.
 */
async function ReviewDecision({
  params,
  searchParams,
}: {
  params: Params;
  searchParams: SearchParams;
}) {
  const [{ decisionId }, query] = await Promise.all([params, searchParams]);
  const me = await requireSession();
  const active = activeMembership(me);
  return (
    <ReviewDecisionDetail
      decisionId={decisionId}
      communicationId={idFromSearchParam(query.communication)}
      membershipId={active?.id ?? null}
      canDecide={can(active?.role, "reviews.decide")}
      canManage={can(active?.role, "catalog.manage")}
    />
  );
}

export default function ReviewDecisionPage({
  params,
  searchParams,
}: {
  params: Params;
  searchParams: SearchParams;
}) {
  return (
    <div className="mx-auto w-full max-w-5xl">
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <ReviewDecision params={params} searchParams={searchParams} />
      </Suspense>
    </div>
  );
}

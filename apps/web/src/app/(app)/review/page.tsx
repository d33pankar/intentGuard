import type { Metadata } from "next";
import { Suspense } from "react";
import { PageHeader } from "@/components/layout/page-header";
import { ReviewQueue } from "@/components/review/review-queue";
import { can } from "@/lib/permissions";
import { queueTab } from "@/lib/reviews";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Review" };

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

/**
 * A link may open the identity conflicts tab (`?tab=conflicts`): request
 * data, read inside the page's Suspense boundary with the session.
 */
async function Review({ searchParams }: { searchParams: SearchParams }) {
  const query = await searchParams;
  const me = await requireSession();
  const active = activeMembership(me);
  return (
    <ReviewQueue
      canDecide={can(active?.role, "reviews.decide")}
      membershipId={active?.id ?? null}
      initialTab={queueTab(query.tab)}
    />
  );
}

export default function ReviewPage({
  searchParams,
}: {
  searchParams: SearchParams;
}) {
  return (
    <div className="mx-auto w-full max-w-5xl space-y-6">
      <PageHeader
        title="Review"
        description="Decisions and identity conflicts waiting for a person's verdict."
      />
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Review searchParams={searchParams} />
      </Suspense>
    </div>
  );
}

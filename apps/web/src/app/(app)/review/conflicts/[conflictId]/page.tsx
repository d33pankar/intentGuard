import type { Metadata } from "next";
import { Suspense } from "react";
import { ConflictDetail } from "@/components/review/conflict-detail";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Review an identity conflict" };

type Params = Promise<{ conflictId: string }>;

/**
 * The route names the conflict, request data read inside the page's
 * Suspense boundary. Reviewers decide it (`reviews.decide`); owners and
 * admins merge after a same-customer verdict (`customers.merge`).
 */
async function ReviewConflict({ params }: { params: Params }) {
  const { conflictId } = await params;
  const me = await requireSession();
  const active = activeMembership(me);
  return (
    <ConflictDetail
      conflictId={conflictId}
      membershipId={active?.id ?? null}
      canDecide={can(active?.role, "reviews.decide")}
      canMerge={can(active?.role, "customers.merge")}
    />
  );
}

export default function ReviewConflictPage({ params }: { params: Params }) {
  return (
    <div className="mx-auto w-full max-w-5xl">
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <ReviewConflict params={params} />
      </Suspense>
    </div>
  );
}

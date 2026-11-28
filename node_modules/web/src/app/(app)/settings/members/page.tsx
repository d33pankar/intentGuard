import type { Metadata } from "next";
import { Suspense } from "react";
import { MembersPanel } from "@/components/settings/members-panel";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Members" };

async function Members() {
  const me = await requireSession();
  const membership = activeMembership(me);
  return (
    <MembersPanel
      canManage={can(membership?.role, "members.manage")}
      viewerMembershipId={membership?.id ?? null}
    />
  );
}

export default function MembersPage() {
  return (
    <Suspense
      fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
    >
      <Members />
    </Suspense>
  );
}

import type { Metadata } from "next";
import { Suspense } from "react";
import { VersionDetail } from "@/components/datasets/version-detail";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Dataset version" };

type Params = Promise<{ versionId: string }>;

/**
 * The route names the version, request data read inside the page's Suspense
 * boundary. Research managers read versions. Keyed by the version.
 */
async function Version({ params }: { params: Params }) {
  const { versionId } = await params;
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return (
    <VersionDetail
      key={versionId}
      versionId={versionId}
      canManage={can(role, "research.manage")}
    />
  );
}

export default function VersionPage({ params }: { params: Params }) {
  return (
    <div className="mx-auto w-full max-w-5xl">
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Version params={params} />
      </Suspense>
    </div>
  );
}

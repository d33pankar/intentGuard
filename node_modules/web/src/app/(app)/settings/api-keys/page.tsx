import type { Metadata } from "next";
import { Suspense } from "react";
import { ApiKeysPanel } from "@/components/settings/api-keys-panel";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "API keys" };

async function Keys() {
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return <ApiKeysPanel canManage={can(role, "api_keys.manage")} />;
}

export default function ApiKeysPage() {
  return (
    <Suspense
      fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
    >
      <Keys />
    </Suspense>
  );
}

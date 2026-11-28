import { type ReactNode, Suspense } from "react";
import { SettingsTabs } from "@/components/settings/settings-tabs";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

/** The tabs the signed-in member's role opens: the audit log and the LLM providers need theirs. */
async function Tabs() {
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return (
    <SettingsTabs
      canViewAudit={can(role, "audit.view")}
      canManageCredentials={can(role, "credentials.manage")}
    />
  );
}

export default function SettingsLayout({ children }: { children: ReactNode }) {
  return (
    <div className="mx-auto w-full max-w-5xl space-y-6">
      <div>
        <h1 className="font-heading text-2xl font-semibold tracking-tight">
          Settings
        </h1>
        {/* Until the session is read, the tabs every member has. */}
        <Suspense fallback={<SettingsTabs canViewAudit={false} />}>
          <Tabs />
        </Suspense>
      </div>
      {children}
    </div>
  );
}

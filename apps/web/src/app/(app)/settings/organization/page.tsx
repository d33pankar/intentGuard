import type { Metadata } from "next";
import { Suspense } from "react";
import { InboxSetting } from "@/components/settings/inbox-setting";
import { MaskingSetting } from "@/components/settings/masking-setting";
import { OrganizationForm } from "@/components/settings/organization-form";
import { RetentionForm } from "@/components/settings/retention-form";
import { ReviewSettingsForm } from "@/components/settings/review-settings-form";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Organization" };

async function Organization() {
  const me = await requireSession();
  const active = activeMembership(me);
  if (!active) {
    return null;
  }
  const canManage = can(active.role, "org.update");
  return (
    <div className="space-y-6">
      <OrganizationForm
        name={active.org.name}
        slug={active.org.slug}
        defaultRegion={active.org.default_region}
        canManage={canManage}
      />
      <ReviewSettingsForm
        reviewSlaHours={active.org.review_sla_hours}
        trainingConsent={active.org.training_consent}
        dataOrigin={active.org.data_origin}
        canManage={canManage}
      />
      <RetentionForm
        retentionDays={active.org.retention_days}
        canManage={canManage}
      />
      <MaskingSetting maskPii={active.org.mask_pii} canManage={canManage} />
      <InboxSetting
        inboxEnabled={active.org.inbox_enabled}
        inboxPrefix={active.org.inbox_prefix}
        inboxScannedAt={active.org.inbox_scanned_at}
        canManage={canManage}
      />
    </div>
  );
}

export default function OrganizationPage() {
  return (
    <Suspense
      fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
    >
      <Organization />
    </Suspense>
  );
}

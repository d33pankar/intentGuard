import type { MeOut } from "@intentguard/api-client";
import { Children, type ReactElement, type ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { InboxSetting } from "@/components/settings/inbox-setting";
import { MaskingSetting } from "@/components/settings/masking-setting";
import { OrganizationForm } from "@/components/settings/organization-form";
import { RetentionForm } from "@/components/settings/retention-form";
import { ReviewSettingsForm } from "@/components/settings/review-settings-form";
import { signedInAs } from "@/test/session";

const mocks = vi.hoisted(() => ({ requireSession: vi.fn() }));

vi.mock("@/lib/session", () => ({
  requireSession: mocks.requireSession,
  activeMembership: (me: MeOut) =>
    me.memberships.find((m) => m.id === me.active_membership_id) ?? null,
}));
// The real table, watched: the page asks it instead of naming roles itself.
vi.mock("@/lib/permissions", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/permissions")>();
  return { ...actual, can: vi.fn(actual.can) };
});

import { can } from "@/lib/permissions";
import OrganizationPage from "./page";

type Forms = ReactElement<{ children: ReactNode }>;

/** The cards the page renders inside its Suspense boundary for `role`, by component. */
async function formsFor(role: string, me: MeOut = signedInAs(role)) {
  mocks.requireSession.mockResolvedValue(me);
  const page = OrganizationPage() as ReactElement<{ children: ReactElement }>;
  const organization = page.props.children.type as () => Promise<Forms>;
  const cards = Children.toArray(
    (await organization()).props.children,
  ) as ReactElement[];
  const find = <P,>(component: unknown) =>
    cards.find((card) => card.type === component) as ReactElement<P>;
  return {
    organization: find<{ name: string; canManage: boolean }>(OrganizationForm),
    reviews: find<{
      reviewSlaHours: number | null;
      trainingConsent: boolean;
      dataOrigin: string;
      canManage: boolean;
    }>(ReviewSettingsForm),
    retention: find<{ retentionDays: number | null; canManage: boolean }>(
      RetentionForm,
    ),
    masking: find<{ maskPii: boolean; canManage: boolean }>(MaskingSetting),
    inbox: find<{
      inboxEnabled: boolean;
      inboxPrefix: string;
      inboxScannedAt: string | null;
      canManage: boolean;
    }>(InboxSetting),
    order: cards.map((card) => card.type),
  };
}

describe("OrganizationPage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each([
    ["owner", true],
    ["admin", true],
    ["analyst", false],
    ["reviewer", false],
    ["researcher", false],
  ])("asks the permissions table whether the %s role may update the organization", async (role, manages) => {
    const { organization, reviews, retention, masking, inbox } =
      await formsFor(role);

    expect(can).toHaveBeenCalledWith(role, "org.update");
    expect(organization.props.canManage).toBe(manages);
    expect(organization.props.name).toBe("Lab");
    expect(reviews.props.canManage).toBe(manages);
    expect(retention.props.canManage).toBe(manages);
    expect(masking.props.canManage).toBe(manages);
    expect(inbox.props.canManage).toBe(manages);
  });

  it("puts the inbox card after masking, with the organization's inbox", async () => {
    const me = signedInAs("owner");
    const org = {
      ...me.memberships[0].org,
      inbox_enabled: true,
      inbox_prefix: "inbox/o-1/",
      inbox_scanned_at: "2026-11-21T10:00:00Z",
    };
    const { inbox, order } = await formsFor("owner", {
      ...me,
      memberships: [{ ...me.memberships[0], org }],
    });

    expect(order.at(-1)).toBe(InboxSetting);
    expect(order.at(-2)).toBe(MaskingSetting);
    expect(inbox.props).toMatchObject({
      inboxEnabled: true,
      inboxPrefix: "inbox/o-1/",
      inboxScannedAt: "2026-11-21T10:00:00Z",
    });
  });

  it("hands the review settings card the organization's current values", async () => {
    const me = signedInAs("owner");
    const org = {
      ...me.memberships[0].org,
      review_sla_hours: null,
      training_consent: true,
      data_origin: "synthetic",
    };
    const { reviews } = await formsFor("owner", {
      ...me,
      memberships: [{ ...me.memberships[0], org }],
    });

    expect(reviews.props).toMatchObject({
      reviewSlaHours: null,
      trainingConsent: true,
      dataOrigin: "synthetic",
    });
  });

  it.each([
    [90, false],
    [null, true],
  ])("hands the retention and masking cards the organization's window (%s days) and masking (%s)", async (retentionDays, maskPii) => {
    const me = signedInAs("owner");
    const org = {
      ...me.memberships[0].org,
      retention_days: retentionDays,
      mask_pii: maskPii,
    };
    const { retention, masking } = await formsFor("owner", {
      ...me,
      memberships: [{ ...me.memberships[0], org }],
    });

    expect(retention.props.retentionDays).toBe(retentionDays);
    expect(masking.props.maskPii).toBe(maskPii);
  });
});

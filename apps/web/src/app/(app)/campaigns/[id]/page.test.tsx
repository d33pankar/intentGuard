import type { MeOut } from "@intentguard/api-client";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AUDIT_VIEWERS, RESEARCHERS, signedInAs } from "@/test/session";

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
import CampaignPage from "./page";

type Params = Promise<{ id: string }>;
type Detail = ReactElement<{
  campaignId: string;
  canViewAudit: boolean;
  canResearch: boolean;
}>;
type Campaign = ReactElement<{ params: Params }>;

/** The detail the page renders inside its Suspense boundary for `role`. */
async function detailFor(role: string): Promise<Detail> {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const page = CampaignPage({ params: Promise.resolve({ id: "c1" }) });
  const boundary = (page as ReactElement<{ children: ReactElement }>).props
    .children as ReactElement<{ children: Campaign }>;
  const campaign = boundary.props.children;
  const render = campaign.type as (props: {
    params: Params;
  }) => Promise<Detail>;
  return render(campaign.props);
}

describe("CampaignPage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each(
    AUDIT_VIEWERS,
  )("asks the permissions table whether the %s role sees the campaign's history", async (role, views) => {
    const detail = await detailFor(role);

    expect(can).toHaveBeenCalledWith(role, "audit.view");
    expect(detail.props.canViewAudit).toBe(views);
    expect(detail.props.campaignId).toBe("c1");
  });

  it.each(
    RESEARCHERS,
  )("asks whether the %s role sees the campaign's shadow models: %s", async (role, researches) => {
    const detail = await detailFor(role);

    expect(can).toHaveBeenCalledWith(role, "research.manage");
    expect(detail.props.canResearch).toBe(researches);
  });
});

import type { MeOut } from "@intentguard/api-client";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  AUDIT_VIEWERS,
  PROMOTERS,
  RESEARCHERS,
  signedInAs,
} from "@/test/session";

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
import ModelPage from "./page";

type Params = Promise<{ modelId: string }>;
type Query = Record<string, string | string[] | undefined>;
type Detail = ReactElement<{
  modelId: string;
  canPromote: boolean;
  canReadRuns: boolean;
  canViewAudit: boolean;
  initialTab: string;
  initialCampaignId: string;
  initialStyle: string;
}>;
type Model = ReactElement<{ params: Params; searchParams?: Promise<Query> }>;

async function detailFor(
  role: string,
  modelId = "m1",
  query: Query = {},
): Promise<Detail> {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const page = ModelPage({
    params: Promise.resolve({ modelId }),
    searchParams: Promise.resolve(query),
  });
  const boundary = (page as ReactElement<{ children: ReactElement }>).props
    .children as ReactElement<{ children: Model }>;
  const inner = boundary.props.children;
  const render = inner.type as (props: Model["props"]) => Promise<Detail>;
  return render(inner.props);
}

describe("ModelPage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each(
    PROMOTERS,
  )("asks the permissions table whether the %s role promotes models: %s", async (role, promotes) => {
    const detail = await detailFor(role);

    expect(can).toHaveBeenCalledWith(role, "models.promote");
    expect(detail.props.canPromote).toBe(promotes);
    expect(detail.props.modelId).toBe("m1");
  });

  it.each(
    RESEARCHERS,
  )("asks whether the %s role reads the runs that evaluated it: %s", async (role, reads) => {
    expect((await detailFor(role)).props.canReadRuns).toBe(reads);
    expect(can).toHaveBeenCalledWith(role, "research.manage");
  });

  it.each(
    AUDIT_VIEWERS,
  )("asks whether the %s role sees its history: %s", async (role, views) => {
    expect((await detailFor(role)).props.canViewAudit).toBe(views);
  });

  it("opens the comparison on the campaign and style a link names (ADR-0032)", async () => {
    const detail = await detailFor("researcher", "m1", {
      tab: "comparison",
      campaign: " c1 ",
      style: ["role", "direct"],
    });

    expect(detail.props.initialTab).toBe("comparison");
    expect(detail.props.initialCampaignId).toBe("c1");
    expect(detail.props.initialStyle).toBe("role");
  });

  it("opens on the overview for any other tab, and for a role that reads no comparison", async () => {
    expect(
      (await detailFor("owner", "m1", { tab: "nonsense" })).props.initialTab,
    ).toBe("overview");
    expect(
      (await detailFor("reviewer", "m1", { tab: "comparison" })).props
        .initialTab,
    ).toBe("overview");
    expect((await detailFor("owner")).props.initialCampaignId).toBe("");
  });

  it("keys the detail by its version", async () => {
    expect((await detailFor("owner", "m2")).key).toBe("m2");
  });
});

import type { MeOut } from "@intentguard/api-client";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { RESEARCHERS, signedInAs } from "@/test/session";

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
import VersionPage from "./page";

type Params = Promise<{ versionId: string }>;
type Detail = ReactElement<{ versionId: string; canManage: boolean }>;
type Version = ReactElement<{ params: Params }>;

async function detailFor(role: string, versionId = "v1"): Promise<Detail> {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const page = VersionPage({ params: Promise.resolve({ versionId }) });
  const boundary = (page as ReactElement<{ children: ReactElement }>).props
    .children as ReactElement<{ children: Version }>;
  const inner = boundary.props.children;
  const render = inner.type as (props: { params: Params }) => Promise<Detail>;
  return render(inner.props);
}

describe("VersionPage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each(
    RESEARCHERS,
  )("asks the permissions table whether the %s role reads versions: %s", async (role, manages) => {
    const detail = await detailFor(role);

    expect(can).toHaveBeenCalledWith(role, "research.manage");
    expect(detail.props).toEqual({ versionId: "v1", canManage: manages });
  });

  it("keys the detail by its version", async () => {
    expect((await detailFor("owner", "v2")).key).toBe("v2");
  });
});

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
import ItemPage from "./page";

type Params = Promise<{ taskId: string; itemId: string }>;
type Panel = ReactElement<{
  taskId: string;
  itemId: string;
  canManage: boolean;
}>;
type Item = ReactElement<{ params: Params }>;

async function panelFor(role: string, itemId = "i1"): Promise<Panel> {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const page = ItemPage({ params: Promise.resolve({ taskId: "t1", itemId }) });
  const boundary = (page as ReactElement<{ children: ReactElement }>).props
    .children as ReactElement<{ children: Item }>;
  const inner = boundary.props.children;
  const render = inner.type as (props: { params: Params }) => Promise<Panel>;
  return render(inner.props);
}

describe("ItemPage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each(
    RESEARCHERS,
  )("asks the permissions table whether the %s role settles disputes: %s", async (role, manages) => {
    const panel = await panelFor(role);

    expect(can).toHaveBeenCalledWith(role, "research.manage");
    expect(panel.props).toEqual({
      taskId: "t1",
      itemId: "i1",
      canManage: manages,
    });
  });

  it("keys the panel by its item", async () => {
    expect((await panelFor("owner", "i2")).key).toBe("i2");
  });
});

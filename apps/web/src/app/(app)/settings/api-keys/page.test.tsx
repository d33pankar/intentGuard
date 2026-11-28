import type { MeOut } from "@intentguard/api-client";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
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
import ApiKeysPage from "./page";

/** The panel the page renders inside its Suspense boundary for `role`. */
async function panelFor(role: string) {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const page = ApiKeysPage() as ReactElement<{ children: ReactElement }>;
  const keys = page.props.children.type as () => Promise<
    ReactElement<{ canManage: boolean }>
  >;
  return keys();
}

describe("ApiKeysPage", () => {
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
  ])("asks the permissions table whether the %s role manages API keys", async (role, manages) => {
    const panel = await panelFor(role);

    expect(can).toHaveBeenCalledWith(role, "api_keys.manage");
    expect(panel.props.canManage).toBe(manages);
  });
});

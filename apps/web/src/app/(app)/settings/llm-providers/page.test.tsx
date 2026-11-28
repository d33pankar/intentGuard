import type { MeOut } from "@intentguard/api-client";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  CONSENTERS,
  CREDENTIAL_MANAGERS,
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
import LlmProvidersPage from "./page";

interface PanelProps {
  canManage: boolean;
  canConsent: boolean;
  canRegisterScorer: boolean;
  slug: string;
}

/** The panel the page renders inside its Suspense boundary for `role`. */
async function panelFor(role: string) {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const page = LlmProvidersPage() as ReactElement<{ children: ReactElement }>;
  const providers = page.props.children.type as () => Promise<
    ReactElement<PanelProps>
  >;
  return providers();
}

function rightsOf(table: readonly [string, boolean][], role: string): boolean {
  return table.find(([name]) => name === role)?.[1] ?? false;
}

describe("LlmProvidersPage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each(
    CREDENTIAL_MANAGERS.map(([role]) => role),
  )("asks the permissions table what the %s role may do here", async (role) => {
    const panel = await panelFor(role);

    expect(can).toHaveBeenCalledWith(role, "credentials.manage");
    expect(can).toHaveBeenCalledWith(role, "egress.consent");
    expect(can).toHaveBeenCalledWith(role, "research.manage");
    expect(panel.props).toEqual({
      canManage: rightsOf(CREDENTIAL_MANAGERS, role),
      canConsent: rightsOf(CONSENTERS, role),
      canRegisterScorer: rightsOf(RESEARCHERS, role),
      slug: "lab",
    });
  });
});

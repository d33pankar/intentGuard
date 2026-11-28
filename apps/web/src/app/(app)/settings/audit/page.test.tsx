import type { MeOut } from "@intentguard/api-client";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AUDIT_VIEWERS, signedInAs } from "@/test/session";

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
import AuditLogPage from "./page";

/** The panel the page renders inside its Suspense boundary for `role`. */
async function panelFor(role: string) {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const page = AuditLogPage() as ReactElement<{ children: ReactElement }>;
  const audit = page.props.children.type as () => Promise<
    ReactElement<{ canView: boolean }>
  >;
  return audit();
}

describe("AuditLogPage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each(
    AUDIT_VIEWERS,
  )("asks the permissions table whether the %s role reads the audit log", async (role, views) => {
    const panel = await panelFor(role);

    expect(can).toHaveBeenCalledWith(role, "audit.view");
    // Without audit.view the panel says who may read the log and asks for nothing.
    expect(panel.props.canView).toBe(views);
  });
});

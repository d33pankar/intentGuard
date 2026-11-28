import type { MeOut } from "@intentguard/api-client";
import {
  Children,
  isValidElement,
  type ReactElement,
  type ReactNode,
  Suspense,
} from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AUDIT_VIEWERS, CREDENTIAL_MANAGERS, signedInAs } from "@/test/session";

const mocks = vi.hoisted(() => ({ requireSession: vi.fn() }));

vi.mock("@/lib/session", () => ({
  requireSession: mocks.requireSession,
  activeMembership: (me: MeOut) =>
    me.memberships.find((m) => m.id === me.active_membership_id) ?? null,
}));
// The real table, watched: the layout asks it instead of naming roles itself.
vi.mock("@/lib/permissions", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/permissions")>();
  return { ...actual, can: vi.fn(actual.can) };
});

import { can } from "@/lib/permissions";
import SettingsLayout from "./layout";

type Tabs = ReactElement<{
  canViewAudit: boolean;
  canManageCredentials?: boolean;
}>;
type Boundary = ReactElement<{ children: ReactElement; fallback: Tabs }>;

function boundaryIn(node: ReactNode): Boundary | null {
  if (!isValidElement<{ children?: ReactNode }>(node)) {
    return null;
  }
  if (node.type === Suspense) {
    return node as Boundary;
  }
  for (const child of Children.toArray(node.props.children)) {
    const found = boundaryIn(child);
    if (found) {
      return found;
    }
  }
  return null;
}

/** The Suspense boundary the layout renders its tabs in. */
function tabsBoundary(): Boundary {
  const boundary = boundaryIn(SettingsLayout({ children: <p>page</p> }));
  if (!boundary) {
    throw new Error("the layout renders no Suspense boundary");
  }
  return boundary;
}

/** The tabs the layout renders inside that boundary for `role`. */
async function tabsFor(role: string): Promise<Tabs> {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const tabs = tabsBoundary().props.children.type as () => Promise<Tabs>;
  return tabs();
}

describe("SettingsLayout", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each(
    AUDIT_VIEWERS,
  )("asks the permissions table whether the %s role gets the audit log tab", async (role, views) => {
    const tabs = await tabsFor(role);

    expect(can).toHaveBeenCalledWith(role, "audit.view");
    expect(tabs.props.canViewAudit).toBe(views);
  });

  it.each(
    CREDENTIAL_MANAGERS,
  )("asks the permissions table whether the %s role gets the LLM providers tab", async (role, manages) => {
    const tabs = await tabsFor(role);

    expect(can).toHaveBeenCalledWith(role, "credentials.manage");
    expect(tabs.props.canManageCredentials).toBe(manages);
  });

  it("shows the tabs every member has until the session is read", () => {
    expect(tabsBoundary().props.fallback.props.canViewAudit).toBe(false);
    expect(
      tabsBoundary().props.fallback.props.canManageCredentials ?? false,
    ).toBe(false);
    expect(mocks.requireSession).not.toHaveBeenCalled();
  });
});

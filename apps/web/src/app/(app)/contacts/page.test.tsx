import type { MeOut } from "@intentguard/api-client";
import { Children, type ReactElement, type ReactNode, Suspense } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { EXPORTERS, INGESTERS, signedInAs } from "@/test/session";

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
import ContactsPage from "./page";

/** The panel the page renders inside its Suspense boundary for `role`. */
async function panelFor(role: string) {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const page = ContactsPage() as ReactElement<{ children: ReactNode }>;
  const boundary = (
    Children.toArray(page.props.children) as ReactElement[]
  ).find((child) => child.type === Suspense) as ReactElement<{
    children: ReactElement;
  }>;
  const contacts = boundary.props.children.type as () => Promise<
    ReactElement<{ canIngest: boolean; canExport: boolean }>
  >;
  return contacts();
}

describe("ContactsPage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each(
    INGESTERS,
  )("asks the permissions table whether the %s role may import attempts", async (role, ingests) => {
    const panel = await panelFor(role);

    expect(can).toHaveBeenCalledWith(role, "communications.ingest");
    expect(panel.props.canIngest).toBe(ingests);
  });

  it.each(
    EXPORTERS,
  )("asks the permissions table whether the %s role may export attempts", async (role, exports) => {
    const panel = await panelFor(role);

    expect(can).toHaveBeenCalledWith(role, "data.export");
    expect(panel.props.canExport).toBe(exports);
  });
});

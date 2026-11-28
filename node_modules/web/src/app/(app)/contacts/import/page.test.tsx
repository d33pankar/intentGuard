import type { MeOut } from "@intentguard/api-client";
import { Children, type ReactElement, type ReactNode, Suspense } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { INGESTERS, signedInAs } from "@/test/session";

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
import ContactImportPage from "./page";

/** The form the page renders inside its Suspense boundary for `role`. */
async function formFor(role: string) {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const page = ContactImportPage() as ReactElement<{ children: ReactNode }>;
  const boundary = (
    Children.toArray(page.props.children) as ReactElement[]
  ).find((child) => child.type === Suspense) as ReactElement<{
    children: ReactElement;
  }>;
  const form = boundary.props.children.type as () => Promise<
    ReactElement<{ canIngest: boolean }>
  >;
  return form();
}

describe("ContactImportPage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each(
    INGESTERS,
  )("asks the permissions table whether the %s role may import attempts", async (role, ingests) => {
    const form = await formFor(role);

    expect(can).toHaveBeenCalledWith(role, "communications.ingest");
    // Everyone else gets the page with a notice of who imports, not the form.
    expect(form.props.canIngest).toBe(ingests);
  });
});

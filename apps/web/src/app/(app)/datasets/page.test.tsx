import type { MeOut } from "@intentguard/api-client";
import { Children, type ReactElement, type ReactNode, Suspense } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ANNOTATORS, RESEARCHERS, signedInAs } from "@/test/session";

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
import DatasetsPage from "./page";

type Panel = ReactElement<{ canAnnotate: boolean; canManage: boolean }>;

/** The panel the page renders inside its Suspense boundary for `role`. */
async function panelFor(role: string): Promise<Panel> {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const page = DatasetsPage() as ReactElement<{ children: ReactNode }>;
  const boundary = (
    Children.toArray(page.props.children) as ReactElement[]
  ).find((child) => child.type === Suspense) as ReactElement<{
    children: ReactElement;
  }>;
  const datasets = boundary.props.children.type as () => Promise<Panel>;
  return datasets();
}

describe("DatasetsPage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each(
    ANNOTATORS,
  )("asks the permissions table whether the %s role annotates: %s", async (role, annotates) => {
    const panel = await panelFor(role);

    expect(can).toHaveBeenCalledWith(role, "datasets.annotate");
    expect(panel.props.canAnnotate).toBe(annotates);
  });

  it.each(
    RESEARCHERS,
  )("asks the permissions table whether the %s role manages research: %s", async (role, manages) => {
    const panel = await panelFor(role);

    expect(can).toHaveBeenCalledWith(role, "research.manage");
    expect(panel.props.canManage).toBe(manages);
  });
});

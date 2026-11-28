import type { MeOut } from "@intentguard/api-client";
import { Children, type ReactElement, type ReactNode, Suspense } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ExperimentsDenied } from "@/components/experiments/experiments-denied";
import { HypothesesPanel } from "@/components/experiments/hypotheses-panel";
import { RunsPanel } from "@/components/experiments/runs-panel";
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
import ExperimentsPage from "./page";

/** What the page renders inside its Suspense boundary for `role`. */
async function contentFor(role: string): Promise<ReactElement> {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const page = ExperimentsPage() as ReactElement<{ children: ReactNode }>;
  const boundary = (
    Children.toArray(page.props.children) as ReactElement[]
  ).find((child) => child.type === Suspense) as ReactElement<{
    children: ReactElement;
  }>;
  const experiments = boundary.props.children
    .type as () => Promise<ReactElement>;
  return experiments();
}

describe("ExperimentsPage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each(
    RESEARCHERS,
  )("asks the permissions table whether the %s role reads the runs: %s", async (role, manages) => {
    const content = await contentFor(role);

    expect(can).toHaveBeenCalledWith(role, "research.manage");
    if (!manages) {
      expect(content.type).toBe(ExperimentsDenied);
      return;
    }
    // The hypotheses' verdicts come first, then the runs they read.
    const shown = Children.toArray(
      (content as ReactElement<{ children: ReactNode }>).props.children,
    ) as ReactElement[];
    expect(shown.map((child) => child.type)).toEqual([
      HypothesesPanel,
      RunsPanel,
    ]);
  });
});

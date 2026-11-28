import type { MeOut } from "@intentguard/api-client";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ExperimentsDenied } from "@/components/experiments/experiments-denied";
import { RunDetail } from "@/components/experiments/run-detail";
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
import RunPage from "./page";

type Params = Promise<{ runId: string }>;
type Run = ReactElement<{ params: Params }>;

async function contentFor(role: string, runId = "r1"): Promise<ReactElement> {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const page = RunPage({ params: Promise.resolve({ runId }) });
  const boundary = (page as ReactElement<{ children: ReactElement }>).props
    .children as ReactElement<{ children: Run }>;
  const inner = boundary.props.children;
  const render = inner.type as (props: {
    params: Params;
  }) => Promise<ReactElement>;
  return render(inner.props);
}

describe("RunPage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each(
    RESEARCHERS,
  )("asks the permissions table whether the %s role reads runs: %s", async (role, manages) => {
    const content = await contentFor(role);

    expect(can).toHaveBeenCalledWith(role, "research.manage");
    expect(content.type).toBe(manages ? RunDetail : ExperimentsDenied);
  });

  it("keys the detail by its run", async () => {
    const content = await contentFor("researcher", "r7");

    expect(content.key).toBe("r7");
    expect((content as ReactElement<{ runId: string }>).props.runId).toBe("r7");
  });
});

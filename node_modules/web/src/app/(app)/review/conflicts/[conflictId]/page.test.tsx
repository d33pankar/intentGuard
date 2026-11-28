import type { MeOut } from "@intentguard/api-client";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MERGERS, REVIEWERS, signedInAs } from "@/test/session";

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
import ReviewConflictPage from "./page";

type Props = { params: Promise<{ conflictId: string }> };
type Detail = ReactElement<{
  conflictId: string;
  membershipId: string | null;
  canDecide: boolean;
  canMerge: boolean;
}>;

/** The detail the page renders inside its Suspense boundary. */
async function detailFor(role: string): Promise<Detail> {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const page = ReviewConflictPage({
    params: Promise.resolve({ conflictId: "f1" }),
  });
  const boundary = (page as ReactElement<{ children: ReactElement }>).props
    .children as ReactElement<{ children: ReactElement<Props> }>;
  const inner = boundary.props.children;
  const render = inner.type as (props: Props) => Promise<Detail>;
  return render(inner.props);
}

describe("ReviewConflictPage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each(
    REVIEWERS,
  )("asks the permissions table whether the %s role may decide the conflict", async (role, decides) => {
    const detail = await detailFor(role);

    expect(can).toHaveBeenCalledWith(role, "reviews.decide");
    expect(detail.props).toMatchObject({
      conflictId: "f1",
      // The signed-in member's membership tells their own assignments apart.
      membershipId: "m-1",
      canDecide: decides,
    });
  });

  it.each(
    MERGERS,
  )("asks the permissions table whether the %s role may merge its customers", async (role, merges) => {
    const detail = await detailFor(role);

    expect(can).toHaveBeenCalledWith(role, "customers.merge");
    expect(detail.props.canMerge).toBe(merges);
  });
});

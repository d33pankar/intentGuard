import type { MeOut } from "@intentguard/api-client";
import { Children, type ReactElement, type ReactNode, Suspense } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { REVIEWERS, signedInAs } from "@/test/session";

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
import ReviewPage from "./page";

type Query = Record<string, string | string[] | undefined>;
type Queue = ReactElement<{
  canDecide: boolean;
  membershipId: string | null;
  initialTab: string;
}>;

/** The queue the page renders inside its Suspense boundary for `role`. */
async function queueFor(role: string, query: Query = {}): Promise<Queue> {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const page = ReviewPage({
    searchParams: Promise.resolve(query),
  }) as ReactElement<{ children: ReactNode }>;
  const boundary = (
    Children.toArray(page.props.children) as ReactElement[]
  ).find((child) => child.type === Suspense) as ReactElement<{
    children: ReactElement<{ searchParams: Promise<Query> }>;
  }>;
  const inner = boundary.props.children;
  const review = inner.type as (props: {
    searchParams: Promise<Query>;
  }) => Promise<Queue>;
  return review(inner.props);
}

describe("ReviewPage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each(
    REVIEWERS,
  )("asks the permissions table whether the %s role may decide queue items", async (role, decides) => {
    const queue = await queueFor(role);

    expect(can).toHaveBeenCalledWith(role, "reviews.decide");
    expect(queue.props.canDecide).toBe(decides);
    // The signed-in member's membership tells their own assignments apart.
    expect(queue.props.membershipId).toBe("m-1");
  });

  it("opens the identity conflicts tab when a link asks for it, else the decisions", async () => {
    expect((await queueFor("reviewer")).props.initialTab).toBe("decisions");
    expect(
      (await queueFor("reviewer", { tab: "conflicts" })).props.initialTab,
    ).toBe("conflicts");
    expect(
      (await queueFor("reviewer", { tab: "../../x" })).props.initialTab,
    ).toBe("decisions");
  });
});

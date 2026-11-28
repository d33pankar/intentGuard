import type { MeOut } from "@intentguard/api-client";
import type { ReactElement } from "react";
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
import ReviewDecisionPage from "./page";

const COMMUNICATION = "0193a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";

type Props = {
  params: Promise<{ decisionId: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
};
type Detail = ReactElement<{
  decisionId: string;
  communicationId: string | null;
  membershipId: string | null;
  canDecide: boolean;
}>;

/** The detail the page renders inside its Suspense boundary. */
async function detailFor(
  role: string,
  query: Record<string, string | string[] | undefined>,
): Promise<Detail> {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const page = ReviewDecisionPage({
    params: Promise.resolve({ decisionId: "d1" }),
    searchParams: Promise.resolve(query),
  });
  const boundary = (page as ReactElement<{ children: ReactElement }>).props
    .children as ReactElement<{ children: ReactElement<Props> }>;
  const inner = boundary.props.children;
  const render = inner.type as (props: Props) => Promise<Detail>;
  return render(inner.props);
}

describe("ReviewDecisionPage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each(
    REVIEWERS,
  )("asks the permissions table whether the %s role may decide", async (role, decides) => {
    const detail = await detailFor(role, { communication: COMMUNICATION });

    expect(can).toHaveBeenCalledWith(role, "reviews.decide");
    expect(detail.props).toMatchObject({
      decisionId: "d1",
      communicationId: COMMUNICATION,
      // The signed-in member's membership tells their own assignments apart.
      membershipId: "m-1",
      canDecide: decides,
    });
  });

  it("hands down no communication when the link carries none, or not an id", async () => {
    expect((await detailFor("reviewer", {})).props.communicationId).toBeNull();
    expect(
      (await detailFor("reviewer", { communication: "../../x" })).props
        .communicationId,
    ).toBeNull();
  });
});

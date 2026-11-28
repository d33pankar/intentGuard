import type { MeOut } from "@intentguard/api-client";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { RESEARCHERS, REVIEWERS, signedInAs } from "@/test/session";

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
import CommunicationPage from "./page";

type Params = Promise<{ id: string }>;
type Detail = ReactElement<{
  communicationId: string;
  canReview: boolean;
  canResearch: boolean;
}>;
type Communication = ReactElement<{ params: Params }>;

/** The detail the page renders inside its Suspense boundary for `role`. */
async function detailFor(role: string): Promise<Detail> {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const page = CommunicationPage({ params: Promise.resolve({ id: "k1" }) });
  const boundary = (page as ReactElement<{ children: ReactElement }>).props
    .children as ReactElement<{ children: Communication }>;
  const communication = boundary.props.children;
  const render = communication.type as (props: {
    params: Params;
  }) => Promise<Detail>;
  return render(communication.props);
}

describe("CommunicationPage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each(
    REVIEWERS,
  )("asks the permissions table whether the %s role may override the decision", async (role, reviews) => {
    const detail = await detailFor(role);

    expect(can).toHaveBeenCalledWith(role, "reviews.decide");
    expect(detail.props.canReview).toBe(reviews);
    expect(detail.props.communicationId).toBe("k1");
  });

  it.each(
    RESEARCHERS,
  )("asks whether the %s role reads the shadow models' rows: %s", async (role, researches) => {
    const detail = await detailFor(role);

    expect(can).toHaveBeenCalledWith(role, "research.manage");
    expect(detail.props.canResearch).toBe(researches);
  });
});

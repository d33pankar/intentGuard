import type { MeOut } from "@intentguard/api-client";
import type { ReactElement } from "react";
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
import BatchPage from "./page";

type Params = Promise<{ id: string }>;
type Detail = ReactElement<{ batchId: string; canIngest: boolean }>;
type Batch = ReactElement<{ params: Params }>;

/** The detail the page renders inside its Suspense boundary for `role`. */
async function detailFor(role: string, id = "b1"): Promise<Detail> {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const page = BatchPage({ params: Promise.resolve({ id }) });
  const boundary = (page as ReactElement<{ children: ReactElement }>).props
    .children as ReactElement<{ children: Batch }>;
  const inner = boundary.props.children;
  const render = inner.type as (props: { params: Params }) => Promise<Detail>;
  return render(inner.props);
}

describe("BatchPage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each(
    INGESTERS,
  )("asks the permissions table whether the %s role may cancel the batch", async (role, ingests) => {
    const detail = await detailFor(role);

    expect(can).toHaveBeenCalledWith(role, "communications.ingest");
    expect(detail.props).toEqual({ batchId: "b1", canIngest: ingests });
  });

  it("keys the detail by its batch, so another batch's page starts afresh", async () => {
    expect((await detailFor("owner", "b1")).key).toBe("b1");
    expect((await detailFor("owner", "b2")).key).toBe("b2");
  });
});

import type { MeOut } from "@intentguard/api-client";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AUDIT_VIEWERS, signedInAs } from "@/test/session";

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
import ProductPage from "./page";

type Params = Promise<{ id: string }>;
type Detail = ReactElement<{ productId: string; canViewAudit: boolean }>;
type Product = ReactElement<{ params: Params }>;

/** The detail the page renders inside its Suspense boundary for `role`. */
async function detailFor(role: string): Promise<Detail> {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const page = ProductPage({ params: Promise.resolve({ id: "p1" }) });
  const boundary = (page as ReactElement<{ children: ReactElement }>).props
    .children as ReactElement<{ children: Product }>;
  const product = boundary.props.children;
  const render = product.type as (props: { params: Params }) => Promise<Detail>;
  return render(product.props);
}

describe("ProductPage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each(
    AUDIT_VIEWERS,
  )("asks the permissions table whether the %s role sees the product's history", async (role, views) => {
    const detail = await detailFor(role);

    expect(can).toHaveBeenCalledWith(role, "audit.view");
    expect(detail.props.canViewAudit).toBe(views);
    expect(detail.props.productId).toBe("p1");
  });
});

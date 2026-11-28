import type { MeOut } from "@intentguard/api-client";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ANNOTATORS, signedInAs } from "@/test/session";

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
import AnnotatePage from "./page";

type Params = Promise<{ taskId: string }>;
type Panel = ReactElement<{ taskId: string; canAnnotate: boolean }>;
type Annotate = ReactElement<{ params: Params }>;

async function panelFor(role: string, taskId = "t1"): Promise<Panel> {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const page = AnnotatePage({ params: Promise.resolve({ taskId }) });
  const boundary = (page as ReactElement<{ children: ReactElement }>).props
    .children as ReactElement<{ children: Annotate }>;
  const inner = boundary.props.children;
  const render = inner.type as (props: { params: Params }) => Promise<Panel>;
  return render(inner.props);
}

describe("AnnotatePage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each(
    ANNOTATORS,
  )("asks the permissions table whether the %s role annotates: %s", async (role, annotates) => {
    const panel = await panelFor(role);

    expect(can).toHaveBeenCalledWith(role, "datasets.annotate");
    expect(panel.props).toEqual({ taskId: "t1", canAnnotate: annotates });
  });

  it("keys the panel by its task", async () => {
    expect((await panelFor("reviewer", "t2")).key).toBe("t2");
  });
});

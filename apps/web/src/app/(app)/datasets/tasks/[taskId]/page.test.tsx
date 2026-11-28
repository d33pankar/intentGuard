import type { MeOut } from "@intentguard/api-client";
import type { ReactElement } from "react";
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
import TaskPage from "./page";

type Params = Promise<{ taskId: string }>;
type Detail = ReactElement<{
  taskId: string;
  canAnnotate: boolean;
  canManage: boolean;
}>;
type Task = ReactElement<{ params: Params }>;

/** The detail the page renders inside its Suspense boundary for `role`. */
async function detailFor(role: string, taskId = "t1"): Promise<Detail> {
  mocks.requireSession.mockResolvedValue(signedInAs(role));
  const page = TaskPage({ params: Promise.resolve({ taskId }) });
  const boundary = (page as ReactElement<{ children: ReactElement }>).props
    .children as ReactElement<{ children: Task }>;
  const inner = boundary.props.children;
  const render = inner.type as (props: { params: Params }) => Promise<Detail>;
  return render(inner.props);
}

describe("TaskPage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    vi.mocked(can).mockClear();
  });

  it.each(
    ANNOTATORS,
  )("asks whether the %s role reads the task: %s", async (role, annotates) => {
    const detail = await detailFor(role);

    expect(can).toHaveBeenCalledWith(role, "datasets.annotate");
    expect(detail.props.canAnnotate).toBe(annotates);
    expect(detail.props.taskId).toBe("t1");
  });

  it.each(
    RESEARCHERS,
  )("asks whether the %s role manages the task: %s", async (role, manages) => {
    const detail = await detailFor(role);

    expect(can).toHaveBeenCalledWith(role, "research.manage");
    expect(detail.props.canManage).toBe(manages);
  });

  it("keys the detail by its task, so another task's page starts afresh", async () => {
    expect((await detailFor("owner", "t1")).key).toBe("t1");
    expect((await detailFor("owner", "t2")).key).toBe("t2");
  });
});

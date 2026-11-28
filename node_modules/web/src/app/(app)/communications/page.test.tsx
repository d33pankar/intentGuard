import { Children, type ReactElement, type ReactNode, Suspense } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { signedInAs } from "@/test/session";

const mocks = vi.hoisted(() => ({ requireSession: vi.fn() }));

vi.mock("@/lib/session", () => ({ requireSession: mocks.requireSession }));

import CommunicationsPage from "./page";

type Query = Record<string, string | string[] | undefined>;
type Panel = ReactElement<{ batchId: string | null }>;

/** The panel the page renders inside its Suspense boundary for `query`. */
async function panelFor(query: Query = {}): Promise<Panel> {
  mocks.requireSession.mockResolvedValue(signedInAs("reviewer"));
  const page = CommunicationsPage({
    searchParams: Promise.resolve(query),
  }) as ReactElement<{ children: ReactNode }>;
  const boundary = (
    Children.toArray(page.props.children) as ReactElement[]
  ).find((child) => child.type === Suspense) as ReactElement<{
    children: ReactElement<{ searchParams: Promise<Query> }>;
  }>;
  const inner = boundary.props.children;
  const communications = inner.type as (props: {
    searchParams: Promise<Query>;
  }) => Promise<Panel>;
  return communications(inner.props);
}

describe("CommunicationsPage", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
  });

  it("lists every communication, for a signed-in member", async () => {
    const panel = await panelFor();

    expect(mocks.requireSession).toHaveBeenCalled();
    expect(panel.props.batchId).toBeNull();
  });

  it("narrows the list to the batch a link names", async () => {
    expect((await panelFor({ batch: "b1" })).props.batchId).toBe("b1");
    expect((await panelFor({ batch: ["b1", "b2"] })).props.batchId).toBe("b1");
    expect((await panelFor({ batch: "" })).props.batchId).toBeNull();
  });
});

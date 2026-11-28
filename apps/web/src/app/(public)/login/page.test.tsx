import { render, screen } from "@testing-library/react";
import {
  isValidElement,
  type ReactElement,
  type ReactNode,
  Suspense,
} from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ getSession: vi.fn(), redirect: vi.fn() }));

vi.mock("@/lib/session", () => ({ getSession: mocks.getSession }));
// Next's redirect throws to stop rendering; the mock does the same, by URL.
vi.mock("next/navigation", () => ({ redirect: mocks.redirect }));
// The form has its own tests; here only whether the page shows it matters.
vi.mock("@/components/auth/login-form", () => ({
  LoginForm: () => <form aria-label="Sign in" />,
}));
vi.mock("@/components/system/api-status", () => ({ ApiStatus: () => null }));

import LoginPage from "./page";

const ME = { id: "u1", email: "owner@lab.test", memberships: [] };

/** The element the page renders inside its first Suspense boundary: the form's. */
function suspended(node: ReactNode): ReactElement | null {
  if (Array.isArray(node)) {
    for (const child of node) {
      const found = suspended(child);
      if (found) {
        return found;
      }
    }
    return null;
  }
  if (!isValidElement<{ children?: ReactNode }>(node)) {
    return null;
  }
  if (node.type === Suspense) {
    return node.props.children as ReactElement;
  }
  return suspended(node.props.children);
}

/** Renders what the page shows for `query`, as Next hands it over. */
async function visit(query: { next?: string | string[] }) {
  const page = LoginPage({
    params: Promise.resolve({}),
    searchParams: Promise.resolve(query),
  });
  const gate = suspended(page);
  if (!gate) {
    throw new Error("The page renders no Suspense boundary");
  }
  const Gate = gate.type as (props: unknown) => Promise<ReactElement>;
  render(await Gate(gate.props));
}

describe("LoginPage", () => {
  beforeEach(() => {
    mocks.getSession.mockReset();
    mocks.redirect.mockReset();
    mocks.redirect.mockImplementation((url: string) => {
      throw new Error(`redirect:${url}`);
    });
  });

  it("shows the form to a signed-out visitor", async () => {
    mocks.getSession.mockResolvedValue(null);

    await visit({ next: "/settings/members" });

    expect(screen.getByRole("form", { name: "Sign in" })).toBeInTheDocument();
    expect(mocks.redirect).not.toHaveBeenCalled();
  });

  it("sends a signed-in visitor on to where sign-in would have taken them", async () => {
    mocks.getSession.mockResolvedValue(ME);

    await expect(visit({ next: "/settings/api-keys" })).rejects.toThrow(
      "redirect:/settings/api-keys",
    );
    expect(screen.queryByRole("form")).not.toBeInTheDocument();
  });

  const TO_THE_DASHBOARD: [
    label: string,
    query: { next?: string | string[] },
  ][] = [
    ["no next", {}],
    ["a next on another origin", { next: "//evil.example/" }],
    ["a repeated next", { next: ["/a", "/b"] }],
  ];

  it.each(
    TO_THE_DASHBOARD,
  )("sends a signed-in visitor to the dashboard with %s", async (_label, query) => {
    mocks.getSession.mockResolvedValue(ME);

    await expect(visit(query)).rejects.toThrow("redirect:/dashboard");
  });
});

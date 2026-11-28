import type { InvitationPublicOut } from "@intentguard/api-client";
import { render, screen } from "@testing-library/react";
import {
  isValidElement,
  type ReactElement,
  type ReactNode,
  Suspense,
} from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ lookupInvitation: vi.fn() }));

vi.mock("@/lib/api/invitations", () => ({
  lookupInvitation: mocks.lookupInvitation,
}));
// The form has its own tests; here it only shows what the page hands it.
vi.mock("@/components/auth/accept-invitation-form", () => ({
  AcceptInvitationForm: (props: { token: string; email: string }) => (
    <form aria-label="Accept the invitation" data-token={props.token}>
      <output>{props.email}</output>
    </form>
  ),
}));

import SignupPage from "./page";

/** Shaped like a real token (URL-safe), so a URL would carry it verbatim. */
const TOKEN = "Zq3vT8xLk2-Nw_R5sYb7Hc"; // gitleaks:allow (made up)
const INVITATION: InvitationPublicOut = {
  email: "invitee@example.com",
  org_name: "Lab",
  role: "analyst",
  expires_at: "2026-11-07T10:00:00Z",
};
const REFUSED = "This invitation is invalid, expired or already used.";
const UNAVAILABLE = /we could not check this invitation just now/i;

/** The element the page renders inside its Suspense boundary. */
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

/**
 * Renders what the page shows, once its lookup answered, for `query`, given
 * as Next hands it over: a repeated parameter is an array.
 */
async function visit(query: { token?: string | string[] }) {
  const page = SignupPage({
    params: Promise.resolve({}),
    searchParams: Promise.resolve(query),
  });
  const invitation = suspended(page);
  if (!invitation) {
    throw new Error("The page renders no Suspense boundary");
  }
  const Invitation = invitation.type as (
    props: unknown,
  ) => Promise<ReactElement>;
  render(await Invitation(invitation.props));
}

describe("SignupPage", () => {
  beforeEach(() => {
    mocks.lookupInvitation.mockReset();
  });

  it("offers the invitation it found to the invitee", async () => {
    mocks.lookupInvitation.mockResolvedValue({
      status: "found",
      invitation: INVITATION,
    });

    await visit({ token: TOKEN });

    expect(mocks.lookupInvitation).toHaveBeenCalledWith(TOKEN);
    expect(screen.getByText(/^Join/)).toHaveTextContent("Join Lab as analyst.");
    const form = screen.getByRole("form", { name: "Accept the invitation" });
    expect(form).toHaveAttribute("data-token", TOKEN);
    expect(form).toHaveTextContent(INVITATION.email);
    expect(screen.queryByText(REFUSED)).not.toBeInTheDocument();
    expect(screen.queryByText(UNAVAILABLE)).not.toBeInTheDocument();
  });

  it("says the invitation is no longer valid when the API refused its token", async () => {
    mocks.lookupInvitation.mockResolvedValue({ status: "refused" });

    await visit({ token: TOKEN });

    expect(screen.getByText(REFUSED)).toBeInTheDocument();
    expect(screen.queryByText(UNAVAILABLE)).not.toBeInTheDocument();
    expect(screen.queryByRole("form")).not.toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("asks the invitee to retry, not to give up, when the API could not answer", async () => {
    mocks.lookupInvitation.mockResolvedValue({ status: "unavailable" });

    await visit({ token: TOKEN });

    expect(screen.getByText(UNAVAILABLE)).toHaveTextContent(
      "We could not check this invitation just now. Try again in a moment.",
    );
    // Retrying loads the same link again, which checks the invitation anew.
    expect(screen.getByRole("link", { name: "Try again" })).toHaveAttribute(
      "href",
      `/signup?token=${TOKEN}`,
    );
    expect(screen.queryByText(REFUSED)).not.toBeInTheDocument();
    expect(screen.queryByRole("form")).not.toBeInTheDocument();
  });

  it("explains that accounts are created by invitation when the link has no token", async () => {
    await visit({});

    expect(
      screen.getByText(/accounts are created by invitation/i),
    ).toBeInTheDocument();
    expect(mocks.lookupInvitation).not.toHaveBeenCalled();
  });

  it("treats a repeated token as no token, and looks nothing up", async () => {
    // What the API answers for a token that is not a string (422).
    mocks.lookupInvitation.mockResolvedValue({ status: "refused" });

    // ?token=…&token=…: no invitation email links to that.
    await visit({ token: [TOKEN, "Xc9pW2mRt4-Lb_Q7vHn3Ks"] }); // gitleaks:allow (made up)

    expect(
      screen.getByText(/accounts are created by invitation/i),
    ).toBeInTheDocument();
    expect(mocks.lookupInvitation).not.toHaveBeenCalled();
    expect(screen.queryByText(REFUSED)).not.toBeInTheDocument();
    expect(screen.queryByRole("form")).not.toBeInTheDocument();
  });
});

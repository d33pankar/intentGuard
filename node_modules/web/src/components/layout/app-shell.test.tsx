import type { MembershipOut, MeOut } from "@intentguard/api-client";
import { Fragment, type ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  getSession: vi.fn(),
  requireSession: vi.fn(),
  // Like the real redirect(), interrupts the caller by throwing.
  redirect: vi.fn((url: string): never => {
    throw new Error(`NEXT_REDIRECT ${url}`);
  }),
}));

vi.mock("@/lib/session", () => ({
  getSession: mocks.getSession,
  requireSession: mocks.requireSession,
  activeMembership: (me: MeOut) =>
    me.memberships.find((m) => m.id === me.active_membership_id) ?? null,
}));
vi.mock("next/navigation", () => ({
  redirect: mocks.redirect,
  usePathname: () => "/dashboard",
  useRouter: () => ({}),
}));

import { ANNOTATORS, RESEARCHERS, signedInAs } from "@/test/session";
import { MemberSidebarNav, RequireMembership } from "./app-shell";

function membership(id: string, orgId: string): MembershipOut {
  return {
    id,
    role: "owner",
    org: {
      id: orgId,
      name: orgId,
      slug: orgId,
      default_region: "IN",
      validation_policy: "lenient",
      retention_days: null,
      review_sla_hours: 48,
      training_consent: false,
      data_origin: "real",
      mask_pii: false,
      inbox_enabled: false,
      inbox_prefix: `inbox/${orgId}/`,
      inbox_scanned_at: null,
      created_at: "2026-10-30T10:00:00Z",
    },
  };
}

function signedIn(activeId: string | null): MeOut {
  return {
    user: { id: "u1", email: "a@example.com", display_name: "" },
    memberships: activeId
      ? [membership("m1", "o1"), membership("m2", "o2")]
      : [],
    active_membership_id: activeId,
  } as MeOut;
}

describe("RequireMembership", () => {
  beforeEach(() => {
    mocks.requireSession.mockReset();
    mocks.redirect.mockClear();
  });

  it("keys the page by the active membership, so an org switch remounts it", async () => {
    // router.refresh() keeps client state; a new key starts the page over, so
    // no filter or typed value chosen in one organization reaches another.
    mocks.requireSession.mockResolvedValue(signedIn("m2"));
    const page = <p>page</p>;

    const element = (await RequireMembership({
      children: page,
    })) as ReactElement<{ children: unknown }>;

    expect(element.type).toBe(Fragment);
    expect(element.key).toBe("m2");
    expect(element.props.children).toBe(page);
  });

  it("sends a signed-in user without an organization to create one", async () => {
    mocks.requireSession.mockResolvedValue(signedIn(null));

    await expect(RequireMembership({ children: <p>page</p> })).rejects.toThrow(
      "NEXT_REDIRECT /orgs/new",
    );
  });
});

describe("MemberSidebarNav", () => {
  beforeEach(() => {
    mocks.getSession.mockReset();
  });

  it.each(
    ANNOTATORS,
  )("offers the datasets to the %s role: %s", async (role, annotates) => {
    // Every role that may manage research also annotates (ADR-0029).
    mocks.getSession.mockResolvedValue(signedInAs(role));

    const nav = (await MemberSidebarNav()) as ReactElement<{
      showDatasets: boolean;
    }>;

    expect(nav.props.showDatasets).toBe(annotates);
  });

  it.each(
    RESEARCHERS,
  )("offers the experiments to the %s role: %s", async (role, manages) => {
    mocks.getSession.mockResolvedValue(signedInAs(role));

    const nav = (await MemberSidebarNav()) as ReactElement<{
      showExperiments: boolean;
    }>;

    expect(nav.props.showExperiments).toBe(manages);
  });

  it("shows only every member's links without a session; the page guard redirects", async () => {
    mocks.getSession.mockResolvedValue(null);

    const nav = (await MemberSidebarNav()) as ReactElement<{
      showDatasets: boolean;
      showExperiments: boolean;
    }>;

    expect(nav.props.showDatasets).toBe(false);
    expect(nav.props.showExperiments).toBe(false);
    expect(mocks.redirect).not.toHaveBeenCalled();
  });
});

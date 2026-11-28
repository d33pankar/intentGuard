import {
  auditEventsListInfiniteQueryKey,
  customersListInfiniteQueryKey,
  type InvitationOut,
  type MemberOut,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const push = vi.fn();
const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, refresh }) }));
const listMembers = vi.fn();
const listInvitations = vi.fn();
const setRole = vi.fn();
const removeMember = vi.fn();
const invite = vi.fn();
const revokeInvitation = vi.fn();
// The real query keys stay: the panel invalidates its lists by key.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    membersListOptions: () => ({
      queryKey: actual.membersListQueryKey(),
      queryFn: () => listMembers(),
    }),
    invitationsListOptions: () => ({
      queryKey: actual.invitationsListQueryKey(),
      queryFn: () => listInvitations(),
    }),
    membersSetRoleMutation: () => ({
      mutationFn: (options: unknown) => setRole(options),
    }),
    membersRemoveMutation: () => ({
      mutationFn: (options: unknown) => removeMember(options),
    }),
    invitationsCreateMutation: () => ({
      mutationFn: (options: unknown) => invite(options),
    }),
    invitationsRevokeMutation: () => ({
      mutationFn: (options: unknown) => revokeInvitation(options),
    }),
  };
});

import { MembersPanel } from "./members-panel";

function member(id: string, email: string, role: string): MemberOut {
  return {
    id,
    role,
    user: { id: `user-${id}`, email, display_name: "", is_staff: false },
    created_at: "2026-10-30T10:00:00Z",
  };
}

/** The signed-in viewer, an admin, and a colleague in the same organization. */
const ME = member("m1", "me@lab.test", "admin");
const COLLEAGUE = member("m2", "colleague@lab.test", "analyst");
const INVITATION: InvitationOut = {
  id: "i1",
  email: "newcomer@lab.test",
  role: "analyst",
  invited_by: null,
  created_at: "2026-10-30T10:00:00Z",
  expires_at: "2026-11-06T10:00:00Z",
};

/** Another screen's list, cached while browsing this organization. */
const CUSTOMERS = customersListInfiniteQueryKey({
  query: { q: null, limit: 50 },
});
/** The settings audit log, which records every change to a membership. */
const AUDIT_LOG = auditEventsListInfiniteQueryKey({
  query: { action: null, subject_type: null, limit: 50 },
});

function cachedClient(): QueryClient {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  client.setQueryData(CUSTOMERS, { pages: [], pageParams: [] });
  client.setQueryData(AUDIT_LOG, { pages: [], pageParams: [] });
  return client;
}

function auditLogStale(client: QueryClient): boolean | undefined {
  return client.getQueryState(AUDIT_LOG)?.isInvalidated;
}

function renderPanel(client: QueryClient, { canManage = true } = {}) {
  render(
    <QueryClientProvider client={client}>
      <MembersPanel canManage={canManage} viewerMembershipId={ME.id} />
    </QueryClientProvider>,
  );
}

/** The controls in the members-list row of `who`. */
async function rowOf(who: MemberOut) {
  const list = await screen.findByTestId("members-list");
  const row = (await within(list).findByText(who.user.email)).closest("li");
  if (!row) {
    throw new Error(`no row for ${who.id}`);
  }
  return within(row);
}

describe("MembersPanel", () => {
  beforeEach(() => {
    for (const mock of [
      push,
      refresh,
      setRole,
      removeMember,
      invite,
      revokeInvitation,
    ]) {
      mock.mockReset();
    }
    listMembers.mockReset();
    listMembers.mockResolvedValue({ success: true, data: [ME, COLLEAGUE] });
    listInvitations.mockReset();
    listInvitations.mockResolvedValue({ success: true, data: [] });
    vi.spyOn(window, "confirm").mockReturnValue(true);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("refreshes the page's permissions after changing one's own role", async () => {
    setRole.mockResolvedValue({
      success: true,
      data: { ...ME, role: "analyst" },
    });
    const client = cachedClient();
    const user = userEvent.setup();
    renderPanel(client);

    await user.selectOptions(
      await screen.findByLabelText(`Role for ${ME.user.email}`),
      "analyst",
    );

    await vi.waitFor(() => expect(refresh).toHaveBeenCalledTimes(1));
    expect(setRole).toHaveBeenCalledWith(
      expect.objectContaining({
        path: { membership_id: ME.id },
        body: { role: "analyst" },
      }),
    );
    // Still a member of this organization: its data stays, the lists refetch.
    await vi.waitFor(() => expect(listMembers).toHaveBeenCalledTimes(2));
    expect(push).not.toHaveBeenCalled();
    expect(client.getQueryData(CUSTOMERS)).toBeDefined();
    expect(auditLogStale(client)).toBe(true);
  });

  it("never asks for invitations without members.manage", async () => {
    const client = cachedClient();
    renderPanel(client, { canManage: false });

    expect(await screen.findByText(COLLEAGUE.user.email)).toBeInTheDocument();
    // Listing invitations needs members.manage: the request could only be refused.
    expect(listInvitations).not.toHaveBeenCalled();
    expect(screen.queryByTestId("invitations-list")).toBeNull();
    expect(
      screen.queryByRole("button", { name: /send invitation/i }),
    ).toBeNull();
  });

  it("stops asking for invitations once one's own new role cannot manage members", async () => {
    setRole.mockResolvedValue({
      success: true,
      data: { ...ME, role: "analyst" },
    });
    const client = cachedClient();
    const user = userEvent.setup();
    renderPanel(client);
    await vi.waitFor(() => expect(listInvitations).toHaveBeenCalledTimes(1));

    await user.selectOptions(
      await screen.findByLabelText(`Role for ${ME.user.email}`),
      "analyst",
    );

    await vi.waitFor(() => expect(refresh).toHaveBeenCalledTimes(1));
    await vi.waitFor(() => expect(listMembers).toHaveBeenCalledTimes(2));
    // The page's flag still says "manages" until the refresh lands; asking for
    // invitations meanwhile could only be refused, and so could any control.
    expect(listInvitations).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("invitations-list")).toBeNull();
    expect(
      screen.queryByLabelText(`Role for ${COLLEAGUE.user.email}`),
    ).toBeNull();
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
  });

  it("refetches the invitations when one's own new role still manages members", async () => {
    setRole.mockResolvedValue({
      success: true,
      data: { ...ME, role: "owner" },
    });
    const client = cachedClient();
    const user = userEvent.setup();
    renderPanel(client);

    await user.selectOptions(
      await screen.findByLabelText(`Role for ${ME.user.email}`),
      "owner",
    );

    await vi.waitFor(() => expect(refresh).toHaveBeenCalledTimes(1));
    await vi.waitFor(() => expect(listInvitations).toHaveBeenCalledTimes(2));
    expect(screen.getByTestId("invitations-list")).toBeInTheDocument();
  });

  it("clears the cache and leaves for the dashboard after removing oneself", async () => {
    removeMember.mockResolvedValue(undefined);
    const client = cachedClient();
    let cachedWhenLeaving: number | null = null;
    push.mockImplementation(() => {
      cachedWhenLeaving = client.getQueryCache().getAll().length;
    });
    const user = userEvent.setup();
    renderPanel(client);

    await user.click((await rowOf(ME)).getByRole("button", { name: "Remove" }));

    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/dashboard"));
    expect(removeMember).toHaveBeenCalledWith(
      expect.objectContaining({ path: { membership_id: ME.id } }),
    );
    expect(refresh).toHaveBeenCalledTimes(1);
    // Query keys carry no organization: nothing of this one may reach the next page.
    expect(cachedWhenLeaving).toBe(0);
    expect(
      await screen.findByText(/no longer a member of this organization/i),
    ).toBeInTheDocument();
    // The panel asks for nothing more: the session now points at another
    // organization, or at none.
    expect(listMembers).toHaveBeenCalledTimes(1);
    expect(listInvitations).toHaveBeenCalledTimes(1);
    expect(client.getQueryData(CUSTOMERS)).toBeUndefined();
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
  });

  it("keeps the organization's data and says why when leaving is refused", async () => {
    listMembers.mockResolvedValue({
      success: true,
      data: [{ ...ME, role: "owner" }, COLLEAGUE],
    });
    removeMember.mockRejectedValue({
      success: false,
      error: {
        code: "conflict",
        title: "Conflict",
        detail: "An organization must keep at least one owner",
      },
    });
    const client = cachedClient();
    const user = userEvent.setup();
    renderPanel(client);

    await user.click((await rowOf(ME)).getByRole("button", { name: "Remove" }));

    await vi.waitFor(() =>
      expect(screen.getByTestId("members-notice")).toHaveTextContent(
        /at least one owner/i,
      ),
    );
    expect(push).not.toHaveBeenCalled();
    expect(refresh).not.toHaveBeenCalled();
    expect(client.getQueryData(CUSTOMERS)).toBeDefined();
    // A refused write records nothing: the log stays as it was.
    expect(auditLogStale(client)).toBe(false);
  });

  it("changes someone else's role without refreshing the page", async () => {
    setRole.mockResolvedValue({
      success: true,
      data: { ...COLLEAGUE, role: "reviewer" },
    });
    const client = cachedClient();
    const user = userEvent.setup();
    renderPanel(client);

    await user.selectOptions(
      await screen.findByLabelText(`Role for ${COLLEAGUE.user.email}`),
      "reviewer",
    );

    await vi.waitFor(() => expect(listMembers).toHaveBeenCalledTimes(2));
    await vi.waitFor(() => expect(listInvitations).toHaveBeenCalledTimes(2));
    expect(setRole).toHaveBeenCalledWith(
      expect.objectContaining({
        path: { membership_id: COLLEAGUE.id },
        body: { role: "reviewer" },
      }),
    );
    expect(refresh).not.toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();
    expect(client.getQueryData(CUSTOMERS)).toBeDefined();
    expect(auditLogStale(client)).toBe(true);
  });

  it("refetches the invitations and marks the audit log stale after inviting someone", async () => {
    invite.mockResolvedValue({ success: true, data: INVITATION });
    const client = cachedClient();
    const user = userEvent.setup();
    renderPanel(client);

    await user.type(await screen.findByLabelText(/^email/i), INVITATION.email);
    await user.click(screen.getByRole("button", { name: /send invitation/i }));

    await vi.waitFor(() =>
      expect(screen.getByTestId("members-notice")).toHaveTextContent(
        "Invitation sent.",
      ),
    );
    await vi.waitFor(() => expect(listInvitations).toHaveBeenCalledTimes(2));
    expect(auditLogStale(client)).toBe(true);
  });

  it("marks the audit log stale after revoking an invitation", async () => {
    listInvitations.mockResolvedValue({ success: true, data: [INVITATION] });
    revokeInvitation.mockResolvedValue(undefined);
    const client = cachedClient();
    const user = userEvent.setup();
    renderPanel(client);

    const invitations = await screen.findByTestId("invitations-list");
    await user.click(
      await within(invitations).findByRole("button", { name: "Revoke" }),
    );

    await vi.waitFor(() => expect(auditLogStale(client)).toBe(true));
    expect(revokeInvitation).toHaveBeenCalledWith(
      expect.objectContaining({ path: { invitation_id: INVITATION.id } }),
    );
  });

  it("removes someone else and stays, refetching the lists", async () => {
    removeMember.mockResolvedValue(undefined);
    const client = cachedClient();
    const user = userEvent.setup();
    renderPanel(client);

    await user.click(
      (await rowOf(COLLEAGUE)).getByRole("button", { name: "Remove" }),
    );

    await vi.waitFor(() => expect(listMembers).toHaveBeenCalledTimes(2));
    await vi.waitFor(() => expect(listInvitations).toHaveBeenCalledTimes(2));
    expect(removeMember).toHaveBeenCalledWith(
      expect.objectContaining({ path: { membership_id: COLLEAGUE.id } }),
    );
    expect(push).not.toHaveBeenCalled();
    expect(refresh).not.toHaveBeenCalled();
    expect(client.getQueryData(CUSTOMERS)).toBeDefined();
    expect(auditLogStale(client)).toBe(true);
  });
});

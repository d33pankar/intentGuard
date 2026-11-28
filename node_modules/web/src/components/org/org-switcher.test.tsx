import type { MembershipOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));
const setActiveOrg = vi.fn();
vi.mock("@intentguard/api-client", () => ({
  meSetActiveOrgMutation: () => ({
    mutationFn: (options: unknown) => setActiveOrg(options),
  }),
}));

import { OrgSwitcher } from "./org-switcher";

function membership(id: string, orgId: string, name: string): MembershipOut {
  return {
    id,
    role: "owner",
    org: {
      id: orgId,
      name,
      slug: name.toLowerCase(),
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

const MEMBERSHIPS = [
  membership("m1", "o1", "Lab"),
  membership("m2", "o2", "Acme"),
];

/** A client holding one organization's customers, as after browsing its lists. */
function cachedClient(): QueryClient {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: 0 } },
  });
  client.setQueryData([{ _id: "customersList", query: { q: null } }], {
    data: { items: [{ mid: "MID-000001" }], next_cursor: null },
  });
  return client;
}

describe("OrgSwitcher", () => {
  beforeEach(() => {
    refresh.mockReset();
    setActiveOrg.mockReset();
  });

  it("clears the cache before refreshing into the other organization", async () => {
    setActiveOrg.mockResolvedValue({ success: true, data: {} });
    const client = cachedClient();
    let cachedWhenRefreshed: number | null = null;
    refresh.mockImplementation(() => {
      cachedWhenRefreshed = client.getQueryCache().getAll().length;
    });
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={client}>
        <OrgSwitcher memberships={MEMBERSHIPS} activeId="m1" />
      </QueryClientProvider>,
    );

    await user.selectOptions(screen.getByTestId("active-org"), "o2");

    await vi.waitFor(() => expect(refresh).toHaveBeenCalledTimes(1));
    expect(setActiveOrg).toHaveBeenCalledWith(
      expect.objectContaining({ body: { org_id: "o2" } }),
    );
    expect(cachedWhenRefreshed).toBe(0);
    expect(client.getQueryCache().getAll()).toHaveLength(0);
  });

  it("keeps the cache and says why when the switch fails", async () => {
    setActiveOrg.mockRejectedValue({
      success: false,
      error: {
        code: "not_found",
        title: "Not found",
        detail: "You are not a member of that organization",
      },
    });
    const client = cachedClient();
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={client}>
        <OrgSwitcher memberships={MEMBERSHIPS} activeId="m1" />
      </QueryClientProvider>,
    );

    await user.selectOptions(screen.getByTestId("active-org"), "o2");

    expect(await screen.findByRole("alert")).toHaveTextContent(
      /not a member of that organization/i,
    );
    expect(refresh).not.toHaveBeenCalled();
    expect(client.getQueryCache().getAll()).toHaveLength(1);
  });

  it("names the only organization without offering a switch", () => {
    render(
      <QueryClientProvider client={cachedClient()}>
        <OrgSwitcher memberships={[MEMBERSHIPS[0]]} activeId="m1" />
      </QueryClientProvider>,
    );
    expect(screen.getByTestId("active-org")).toHaveTextContent("Lab");
    expect(screen.queryByRole("combobox")).toBeNull();
  });
});

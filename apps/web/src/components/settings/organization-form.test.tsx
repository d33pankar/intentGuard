import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));
const updateOrganization = vi.fn();
vi.mock("@intentguard/api-client", () => ({
  orgsUpdateMutation: () => ({
    mutationFn: (options: unknown) => updateOrganization(options),
  }),
}));

import { OrganizationForm } from "./organization-form";

/** The settings audit log, cached under the trail's operation id. */
const AUDIT_LOG = [{ _id: "auditEventsList", query: { limit: 50 } }];

function renderForm() {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: 0 } },
  });
  client.setQueryData(AUDIT_LOG, { pages: [], pageParams: [] });
  render(
    <QueryClientProvider client={client}>
      <OrganizationForm name="Lab" slug="lab" defaultRegion="IN" canManage />
    </QueryClientProvider>,
  );
  return client;
}

describe("OrganizationForm", () => {
  beforeEach(() => {
    refresh.mockReset();
    updateOrganization.mockReset();
  });

  it("saves, renders the page again and marks the audit log stale", async () => {
    updateOrganization.mockResolvedValue({ success: true, data: null });
    const user = userEvent.setup();
    const client = renderForm();

    await user.clear(screen.getByLabelText(/^name/i));
    await user.type(screen.getByLabelText(/^name/i), "Lab two");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText("Saved.")).toBeInTheDocument();
    expect(updateOrganization).toHaveBeenCalledWith(
      expect.objectContaining({
        body: { name: "Lab two", default_region: "IN" },
      }),
    );
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(client.getQueryState(AUDIT_LOG)?.isInvalidated).toBe(true);
  });

  it("says why a save was refused and leaves the audit log as it was", async () => {
    updateOrganization.mockRejectedValue({
      success: false,
      error: {
        code: "forbidden",
        title: "Forbidden",
        detail: "Only owners and admins can change the organization",
      },
    });
    const user = userEvent.setup();
    const client = renderForm();

    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(
      await screen.findByText(
        "Only owners and admins can change the organization",
      ),
    ).toBeInTheDocument();
    expect(refresh).not.toHaveBeenCalled();
    expect(client.getQueryState(AUDIT_LOG)?.isInvalidated).toBe(false);
  });
});

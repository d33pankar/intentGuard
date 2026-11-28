import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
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

import { RetentionForm } from "./retention-form";

/** The settings audit log, cached under the trail's operation id. */
const AUDIT_LOG = [{ _id: "auditEventsList", query: { limit: 50 } }];

function renderForm({
  retentionDays = 90 as number | null,
  canManage = true,
} = {}) {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: 0 } },
  });
  client.setQueryData(AUDIT_LOG, { pages: [], pageParams: [] });
  render(
    <QueryClientProvider client={client}>
      <RetentionForm retentionDays={retentionDays} canManage={canManage} />
    </QueryClientProvider>,
  );
  return client;
}

const days = () => screen.getByLabelText("Retention (days)");
const save = () => screen.getByRole("button", { name: "Save retention" });
const daysError = () =>
  within(days().closest('[data-slot="field"]') as HTMLElement).findByRole(
    "alert",
  );

/** The items of the list headed `name`, in order. */
function listed(name: string): (string | null)[] {
  return within(screen.getByRole("list", { name }))
    .getAllByRole("listitem")
    .map((item) => item.textContent);
}

describe("RetentionForm", () => {
  beforeEach(() => {
    refresh.mockReset();
    updateOrganization.mockReset();
    updateOrganization.mockResolvedValue({ success: true, data: null });
  });

  it("starts from the organization's window and says what a purge removes and what it keeps", () => {
    renderForm();

    expect(days()).toHaveValue(90);
    expect(listed("A purge removes")).toEqual([
      "Transcript text",
      "Evidence quotes",
      "Raw files",
    ]);
    expect(listed("It keeps")).toEqual([
      "Hashes and metadata",
      "Assessments",
      "Decisions",
      "Reviews and notes",
      "Labelled examples",
      "Contact history",
    ]);
    // What 0 means, and the window new organizations start with.
    expect(
      screen.getByText(
        "Counted from receipt. 0 keeps transcripts forever; new organizations start at 90 days.",
      ),
    ).toBeInTheDocument();
  });

  it("shows an organization that keeps transcripts forever as 0", () => {
    renderForm({ retentionDays: null });

    expect(days()).toHaveValue(0);
  });

  it("saves retention_days only, renders the page again and marks the audit log stale", async () => {
    const user = userEvent.setup();
    const client = renderForm();

    await user.clear(days());
    await user.type(days(), "30");
    await user.click(save());

    expect(await screen.findByText("Saved.")).toBeInTheDocument();
    expect(updateOrganization).toHaveBeenCalledTimes(1);
    expect(updateOrganization.mock.calls[0][0].body).toEqual({
      retention_days: 30,
    });
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(client.getQueryState(AUDIT_LOG)?.isInvalidated).toBe(true);
  });

  it.each([
    ["0", "0"],
    ["an empty field", ""],
  ])("sends 0 for %s: transcripts are kept forever", async (_, typed) => {
    const user = userEvent.setup();
    renderForm();

    await user.clear(days());
    if (typed) {
      await user.type(days(), typed);
    }
    await user.click(save());

    await vi.waitFor(() => expect(updateOrganization).toHaveBeenCalled());
    expect(updateOrganization.mock.calls[0][0].body).toEqual({
      retention_days: 0,
    });
  });

  it("refuses more days than the API allows before asking it", async () => {
    const user = userEvent.setup();
    renderForm();

    await user.clear(days());
    await user.type(days(), "3651");
    await user.click(save());

    expect(await daysError()).toHaveTextContent("At most 3650 days (10 years)");
    expect(updateOrganization).not.toHaveBeenCalled();
  });

  it("shows the API's field error under its field and leaves the audit log as it was", async () => {
    updateOrganization.mockRejectedValue({
      success: false,
      error: {
        code: "invalid_input",
        title: "Invalid input",
        detail: "Invalid input",
        fields: [
          {
            field: "body.payload.retention_days",
            message: "Input should be less than or equal to 3650",
          },
        ],
      },
    });
    const user = userEvent.setup();
    const client = renderForm();

    await user.click(save());

    expect(await daysError()).toHaveTextContent(
      "Input should be less than or equal to 3650",
    );
    expect(refresh).not.toHaveBeenCalled();
    expect(client.getQueryState(AUDIT_LOG)?.isInvalidated).toBe(false);
  });

  it("says why a save was refused", async () => {
    updateOrganization.mockRejectedValue({
      success: false,
      error: {
        code: "forbidden",
        title: "Forbidden",
        detail: "Only owners and admins can change the organization",
      },
    });
    const user = userEvent.setup();
    renderForm();

    await user.click(save());

    expect(
      await screen.findByText(
        "Only owners and admins can change the organization",
      ),
    ).toBeInTheDocument();
  });

  it("shows a member who may not change the organization its window, read only", () => {
    renderForm({ canManage: false });

    expect(days()).toBeDisabled();
    expect(save()).toBeDisabled();
  });
});

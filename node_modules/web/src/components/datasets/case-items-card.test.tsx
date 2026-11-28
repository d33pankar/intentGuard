import type { CampaignOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { caseItem, caseTask, refused } from "@/test/datasets";

const api = vi.hoisted(() => ({
  listItems: vi.fn(),
  listCampaigns: vi.fn(),
  getCustomer: vi.fn(),
  addCase: vi.fn(),
}));
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    annotationItemsListInfiniteOptions: (
      options: Parameters<typeof actual.annotationItemsListQueryKey>[0],
    ) => ({
      queryKey: actual.annotationItemsListInfiniteQueryKey(options),
      queryFn: () => api.listItems(options),
    }),
    campaignsListOptions: (
      options: Parameters<typeof actual.campaignsListQueryKey>[0],
    ) => ({
      queryKey: actual.campaignsListQueryKey(options),
      queryFn: () => api.listCampaigns(),
    }),
    customersGetOptions: (
      options: Parameters<typeof actual.customersGetQueryKey>[0],
    ) => ({
      queryKey: actual.customersGetQueryKey(options),
      queryFn: () => api.getCustomer(options.path),
    }),
    annotationItemsCreateMutation: () => ({
      mutationFn: (options: unknown) => api.addCase(options),
    }),
  };
});

import { CaseItemsCard } from "./case-items-card";

function campaign(fields: Partial<CampaignOut>): CampaignOut {
  return {
    id: "camp",
    product_id: "p1",
    product_name: "Gold Card",
    name: "Default",
    status: "active",
    is_default: false,
    window_policy: "per_communication",
    model_version: null,
    created_at: "2026-10-01T00:00:00Z",
    ...fields,
  };
}

const MONTHLY = campaign({
  id: "camp-m",
  name: "Monthly",
  window_policy: "monthly",
});
const ROLLING = campaign({
  id: "camp-r",
  name: "Rolling",
  window_policy: "rolling_30d",
});
const DEFAULT = campaign({ id: "camp-d", name: "Default" });

function renderCard(status = "open") {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  render(
    <QueryClientProvider client={client}>
      <CaseItemsCard task={caseTask({ status })} />
    </QueryClientProvider>,
  );
}

describe("CaseItemsCard", () => {
  beforeEach(() => {
    for (const fn of Object.values(api)) {
      fn.mockReset();
    }
    api.listItems.mockResolvedValue({
      success: true,
      data: {
        items: [
          caseItem(),
          caseItem({
            id: "ci2",
            position: 2,
            state: "agreed",
            annotation_count: 2,
            window_id: "rolling_30d",
            window_start: "2026-10-16T09:00:00Z",
            window_end: "2026-11-15T09:00:00Z",
          }),
        ],
        next_cursor: null,
      },
    });
    api.listCampaigns.mockResolvedValue({
      success: true,
      data: [DEFAULT, MONTHLY, ROLLING],
    });
    api.getCustomer.mockResolvedValue({
      success: true,
      data: { id: "cust-42", mid: "MID-000042" },
    });
    api.addCase.mockResolvedValue({ success: true, data: caseItem() });
  });

  it("lists the cases by window and state, never a customer or campaign", async () => {
    renderCard();

    const rows = await screen.findAllByTestId("case-item-row");
    expect(
      rows.map(
        (row) => within(row).getByTestId("case-item-window").textContent,
      ),
    ).toEqual(["October 2026", "30 days to 15 Nov 2026, 09:00 UTC"]);
    expect(rows[1]).toHaveTextContent("2 of 2");
    expect(within(rows[0]).getByTestId("case-item-added-by")).toHaveTextContent(
      "owner@lab.test",
    );
    expect(
      within(rows[0]).getByRole("link", { name: "Open case 1" }),
    ).toHaveAttribute("href", "/datasets/tasks/t-case/items/ci1");
  });

  it("adds a monthly campaign's case by MID and month", async () => {
    const user = userEvent.setup();
    renderCard();
    const form = await screen.findByTestId("add-case-form");
    const campaignSelect = within(form).getByLabelText("Campaign");
    await within(campaignSelect).findByRole("option", { name: /Monthly/ });
    // A campaign that decides per communication has no cases.
    expect(
      within(campaignSelect).queryByRole("option", { name: /Default/ }),
    ).toBeNull();

    await user.type(within(form).getByLabelText("Customer MID"), "mid-000042");
    await user.selectOptions(campaignSelect, "camp-m");
    await user.type(within(form).getByLabelText("Month"), "2026-10");
    await user.click(
      within(form).getByRole("button", { name: "Add the case" }),
    );

    await vi.waitFor(() => expect(api.addCase).toHaveBeenCalled());
    expect(api.getCustomer).toHaveBeenCalledWith({ mid: "MID-000042" });
    expect(api.addCase).toHaveBeenCalledWith({
      path: { task_id: "t-case" },
      body: {
        kind: "case",
        customer_id: "cust-42",
        campaign_id: "camp-m",
        window_id: "2026-10",
        window_end: null,
      },
    });
    expect(
      await within(form).findByTestId("add-case-form-added"),
    ).toBeVisible();
  });

  it("looks the MID up and adds the case once, however fast the button is clicked twice", async () => {
    let found: (value: unknown) => void = () => {};
    api.getCustomer.mockReturnValue(
      new Promise((resolve) => {
        found = resolve;
      }),
    );
    const user = userEvent.setup();
    renderCard();
    const form = await screen.findByTestId("add-case-form");
    const campaignSelect = within(form).getByLabelText("Campaign");
    await within(campaignSelect).findByRole("option", { name: /Monthly/ });
    await user.type(within(form).getByLabelText("Customer MID"), "MID-000042");
    await user.selectOptions(campaignSelect, "camp-m");
    await user.type(within(form).getByLabelText("Month"), "2026-10");

    const button = within(form).getByRole("button", { name: "Add the case" });
    await user.click(button);
    // While the MID is looked up, the button is busy.
    expect(
      await within(form).findByRole("button", { name: "Adding…" }),
    ).toBeDisabled();
    await user.click(within(form).getByRole("button", { name: "Adding…" }));
    found({ success: true, data: { id: "cust-42", mid: "MID-000042" } });

    await vi.waitFor(() => expect(api.addCase).toHaveBeenCalledTimes(1));
    expect(api.getCustomer).toHaveBeenCalledTimes(1);
  });

  it("adds a rolling campaign's case by the window's end, in UTC", async () => {
    const user = userEvent.setup();
    renderCard();
    const form = await screen.findByTestId("add-case-form");
    const campaignSelect = within(form).getByLabelText("Campaign");
    await within(campaignSelect).findByRole("option", { name: /Rolling/ });

    await user.type(within(form).getByLabelText("Customer MID"), "MID-000042");
    await user.selectOptions(campaignSelect, "camp-r");
    expect(within(form).queryByLabelText("Month")).toBeNull();
    await user.type(
      within(form).getByLabelText("Window end (UTC)"),
      "2026-11-15T09:00",
    );
    await user.click(
      within(form).getByRole("button", { name: "Add the case" }),
    );

    await vi.waitFor(() => expect(api.addCase).toHaveBeenCalled());
    expect(api.addCase.mock.calls[0][0].body).toEqual({
      kind: "case",
      customer_id: "cust-42",
      campaign_id: "camp-r",
      window_id: "rolling_30d",
      window_end: "2026-11-15T09:00:00Z",
    });
  });

  it("says no customer has the MID, and adds nothing", async () => {
    api.getCustomer.mockRejectedValue(refused("not_found", "Not found"));
    const user = userEvent.setup();
    renderCard();
    const form = await screen.findByTestId("add-case-form");
    await within(within(form).getByLabelText("Campaign")).findByRole("option", {
      name: /Monthly/,
    });

    await user.type(within(form).getByLabelText("Customer MID"), "MID-999999");
    await user.selectOptions(within(form).getByLabelText("Campaign"), "camp-m");
    await user.type(within(form).getByLabelText("Month"), "2026-10");
    await user.click(
      within(form).getByRole("button", { name: "Add the case" }),
    );

    expect(
      await within(form).findByText(
        "No customer of this organization has this MID.",
      ),
    ).toBeVisible();
    expect(api.addCase).not.toHaveBeenCalled();
  });

  it("says why the API refused the case", async () => {
    api.addCase.mockRejectedValue(refused("case_empty", "Empty"));
    const user = userEvent.setup();
    renderCard();
    const form = await screen.findByTestId("add-case-form");
    await within(within(form).getByLabelText("Campaign")).findByRole("option", {
      name: /Monthly/,
    });

    await user.type(within(form).getByLabelText("Customer MID"), "MID-000042");
    await user.selectOptions(within(form).getByLabelText("Campaign"), "camp-m");
    await user.type(within(form).getByLabelText("Month"), "2026-09");
    await user.click(
      within(form).getByRole("button", { name: "Add the case" }),
    );

    expect(
      await within(form).findByTestId("add-case-form-refused"),
    ).toHaveTextContent("holds no communication");
  });

  it("takes no case once the task is closed", async () => {
    renderCard("closed");

    await screen.findAllByTestId("case-item-row");
    expect(screen.queryByTestId("add-case-form")).toBeNull();
  });
});

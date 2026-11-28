import {
  campaignsListQueryKey,
  productsListQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const createCampaign = vi.fn();
// The real query-key helpers stay: the cache is seeded with the keys other screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@intentguard/api-client")>()),
  campaignsCreateMutation: () => ({
    mutationFn: (options: unknown) => createCampaign(options),
  }),
}));

import { CampaignForm } from "./campaign-form";

/** The product page's campaign table and the dashboard's campaign filter. */
const CAMPAIGN_LISTS = [
  campaignsListQueryKey({ query: { product_id: "p1" } }),
  campaignsListQueryKey({ query: {} }),
];
const PRODUCTS = productsListQueryKey({ query: { include_archived: false } });

describe("CampaignForm", () => {
  beforeEach(() => {
    createCampaign.mockReset();
  });

  it("marks every campaign list stale, the dashboard filter's included", async () => {
    createCampaign.mockResolvedValue({
      success: true,
      data: { id: "c2", name: "Q4 push", product_id: "p1" },
    });
    const client = new QueryClient({
      defaultOptions: { mutations: { retry: 0 } },
    });
    for (const key of [...CAMPAIGN_LISTS, PRODUCTS]) {
      client.setQueryData(key, { data: [] });
    }
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={client}>
        <CampaignForm productId="p1" />
      </QueryClientProvider>,
    );

    await user.type(screen.getByLabelText(/campaign name/i), "Q4 push");
    await user.selectOptions(screen.getByLabelText(/window/i), "monthly");
    await user.click(screen.getByRole("button", { name: /add campaign/i }));

    // The form resets once the campaign exists.
    await vi.waitFor(() =>
      expect(screen.getByLabelText(/campaign name/i)).toHaveValue(""),
    );
    expect(createCampaign).toHaveBeenCalledWith(
      expect.objectContaining({
        body: { product_id: "p1", name: "Q4 push", window_policy: "monthly" },
      }),
    );
    for (const key of CAMPAIGN_LISTS) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
    expect(client.getQueryState(PRODUCTS)?.isInvalidated).toBe(false);
  });

  it("says what the chosen window policy does, and that it cannot change", async () => {
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={new QueryClient()}>
        <CampaignForm productId="p1" />
      </QueryClientProvider>,
    );
    const description = screen.getByTestId("campaign-window-description");

    expect(description).toHaveTextContent(
      "Every scored communication decides on its own",
    );
    // No window, so no opt-out rule for one.
    expect(screen.queryByTestId("campaign-window-opt-out")).toBeNull();
    expect(description).toHaveTextContent(
      "Set when the campaign is created; it cannot change later.",
    );

    await user.selectOptions(screen.getByLabelText(/window/i), "monthly");
    expect(description).toHaveTextContent(
      "One decision per calendar month of the event time, in UTC, fused over the channels heard from that month",
    );
    expect(description).toHaveTextContent("it cannot change later");
    expect(screen.getByTestId("campaign-window-opt-out")).toHaveTextContent(
      "An opt-out stops its own window and, in a monthly campaign, also the month it was received; a later window starts again. This rule awaits the product owner's decision.",
    );

    await user.selectOptions(screen.getByLabelText(/window/i), "rolling_30d");
    expect(description).toHaveTextContent(
      "One decision over the 30 days up to the customer's newest communication, by its event time (never today's date",
    );
  });
});

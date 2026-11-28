import {
  campaignsListQueryKey,
  customersListInfiniteQueryKey,
  productsListQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
const createProduct = vi.fn();
// The real query-key helpers stay: the cache is seeded with the keys other screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@intentguard/api-client")>()),
  productsCreateMutation: () => ({
    mutationFn: (options: unknown) => createProduct(options),
  }),
}));

import { ProductForm } from "./product-form";

/**
 * The product lists (the scoring form reads the active ones) and the
 * dashboard's campaign filter, which must offer the new default campaign.
 */
const CHANGED = [
  productsListQueryKey({ query: { include_archived: false } }),
  productsListQueryKey({ query: { include_archived: true } }),
  campaignsListQueryKey({ query: {} }),
];
const CUSTOMERS = customersListInfiniteQueryKey({
  query: { q: null, limit: 50 },
});

describe("ProductForm", () => {
  beforeEach(() => {
    push.mockReset();
    createProduct.mockReset();
  });

  it("marks the product lists and the campaign filter stale before opening the product", async () => {
    createProduct.mockResolvedValue({
      success: true,
      data: { id: "p9", code: "gold-card", name: "Gold Card" },
    });
    const client = new QueryClient({
      defaultOptions: { mutations: { retry: 0 } },
    });
    for (const key of [...CHANGED, CUSTOMERS]) {
      client.setQueryData(key, { data: [] });
    }
    let staleWhenLeaving: (boolean | undefined)[] = [];
    push.mockImplementation(() => {
      staleWhenLeaving = CHANGED.map(
        (key) => client.getQueryState(key)?.isInvalidated,
      );
    });
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={client}>
        <ProductForm />
      </QueryClientProvider>,
    );

    await user.type(screen.getByLabelText(/^code/i), "gold-card");
    await user.type(screen.getByLabelText(/^name/i), "Gold Card");
    await user.click(screen.getByRole("button", { name: /create product/i }));

    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/products/p9"));
    expect(staleWhenLeaving).toEqual([true, true, true]);
    expect(client.getQueryState(CUSTOMERS)?.isInvalidated).toBe(false);
  });
});

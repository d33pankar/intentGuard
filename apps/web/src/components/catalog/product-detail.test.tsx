import {
  type AuditEventOut,
  campaignsListQueryKey,
  customersListInfiniteQueryKey,
  type ProductOut,
  productsListQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const PRODUCT: ProductOut = {
  id: "p1",
  code: "gold-card",
  name: "Gold Card",
  description: "",
  is_archived: false,
  metadata: {},
  created_at: "2026-10-30T10:00:00Z",
};

const CREATED: AuditEventOut = {
  id: "e1",
  created_at: "2026-10-30T10:00:00Z",
  action: "product.created",
  subject_type: "product",
  subject_id: "p1",
  subject_label: "gold-card",
  actor_kind: "member",
  actor_user_id: "user-1",
  actor_api_key_id: null,
  actor_display: "owner@lab.test",
  actor_role: "owner",
  changes: {},
  context: {},
  request_id: "",
};

const fetchProduct = vi.fn();
const updateProduct = vi.fn();
const fetchHistory = vi.fn();
// The real query-key helpers stay: the cache is seeded with the keys other screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    productsGetOptions: (
      options: Parameters<typeof actual.productsGetQueryKey>[0],
    ) => ({
      queryKey: actual.productsGetQueryKey(options),
      queryFn: () => fetchProduct(),
    }),
    campaignsListOptions: (
      options: Parameters<typeof actual.campaignsListQueryKey>[0],
    ) => ({
      queryKey: actual.campaignsListQueryKey(options),
      queryFn: async () => ({ success: true, data: [] }),
    }),
    productsUpdateMutation: () => ({
      mutationFn: (options: unknown) => updateProduct(options),
    }),
    auditEventsListOptions: (
      options: Parameters<typeof actual.auditEventsListQueryKey>[0],
    ) => ({
      queryKey: actual.auditEventsListQueryKey(options),
      queryFn: () => fetchHistory(options?.query),
    }),
  };
});

import { ProductDetail } from "./product-detail";

/** The product lists (the scoring form reads the active ones) and the dashboard's campaign filter. */
const CHANGED = [
  productsListQueryKey({ query: { include_archived: false } }),
  productsListQueryKey({ query: { include_archived: true } }),
  campaignsListQueryKey({ query: {} }),
];
const CUSTOMERS = customersListInfiniteQueryKey({
  query: { q: null, limit: 50 },
});

function newClient(): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
}

describe("ProductDetail", () => {
  beforeEach(() => {
    fetchProduct.mockReset();
    fetchProduct.mockResolvedValue({ success: true, data: PRODUCT });
    updateProduct.mockReset();
    fetchHistory.mockReset();
    fetchHistory.mockResolvedValue({
      success: true,
      data: { items: [CREATED], next_cursor: null },
    });
  });

  it("shows the product's history to an audit.view holder and asks again after a change", async () => {
    updateProduct.mockResolvedValue({
      success: true,
      data: { ...PRODUCT, is_archived: true },
    });
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={newClient()}>
        <ProductDetail productId="p1" canManage canViewAudit />
      </QueryClientProvider>,
    );

    expect(await screen.findByTestId("subject-history")).toHaveTextContent(
      "product.created",
    );
    expect(fetchHistory).toHaveBeenCalledWith(
      expect.objectContaining({ subject_type: "product", subject_id: "p1" }),
    );

    await user.click(screen.getByRole("button", { name: /^archive$/i }));

    // Archiving is an audited write: the history on screen is fetched again.
    await vi.waitFor(() => expect(fetchHistory).toHaveBeenCalledTimes(2));
  });

  it("never asks for the history without audit.view", async () => {
    render(
      <QueryClientProvider client={newClient()}>
        <ProductDetail productId="p1" canManage canViewAudit={false} />
      </QueryClientProvider>,
    );

    expect(await screen.findByTestId("product-title")).toBeInTheDocument();
    expect(screen.queryByText("History")).toBeNull();
    expect(fetchHistory).not.toHaveBeenCalled();
  });

  it("marks the product lists and the campaign filter stale after archiving", async () => {
    updateProduct.mockResolvedValue({
      success: true,
      data: { ...PRODUCT, is_archived: true },
    });
    const client = newClient();
    for (const key of [...CHANGED, CUSTOMERS]) {
      client.setQueryData(key, { data: [] });
    }
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={client}>
        <ProductDetail productId="p1" canManage canViewAudit={false} />
      </QueryClientProvider>,
    );

    await user.click(await screen.findByRole("button", { name: /^archive$/i }));

    await vi.waitFor(() =>
      expect(updateProduct).toHaveBeenCalledWith(
        expect.objectContaining({
          path: { product_id: "p1" },
          body: { is_archived: true },
        }),
      ),
    );
    await vi.waitFor(() => {
      for (const key of CHANGED) {
        expect(client.getQueryState(key)?.isInvalidated).toBe(true);
      }
    });
    expect(client.getQueryState(CUSTOMERS)?.isInvalidated).toBe(false);
    // The product itself is fetched again.
    await vi.waitFor(() => expect(fetchProduct).toHaveBeenCalledTimes(2));
  });
});

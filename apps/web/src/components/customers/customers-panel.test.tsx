import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ASHA, ASHA_K, conflict } from "@/test/conflicts";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
const fetchConflicts = vi.fn();
// The real key helpers stay; the lists answer from the mocks.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    customersListInfiniteOptions: (
      options: Parameters<typeof actual.customersListInfiniteQueryKey>[0],
    ) => ({
      queryKey: actual.customersListInfiniteQueryKey(options),
      queryFn: async () => ({
        success: true,
        data: { items: [], next_cursor: null },
      }),
    }),
    identityConflictsListOptions: (
      options: Parameters<typeof actual.identityConflictsListQueryKey>[0],
    ) => ({
      queryKey: actual.identityConflictsListQueryKey(options),
      queryFn: () => fetchConflicts(options?.query),
    }),
  };
});

import { CustomersPanel } from "./customers-panel";

function renderPanel(canIngest = true) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <CustomersPanel canIngest={canIngest} />
    </QueryClientProvider>,
  );
}

describe("CustomersPanel", () => {
  beforeEach(() => {
    fetchConflicts.mockReset();
    fetchConflicts.mockResolvedValue({ success: true, data: [conflict()] });
  });

  it("links each open identity conflict to its page, and the card to the queue's conflicts tab", async () => {
    renderPanel();

    const card = await screen.findByTestId("conflicts-card");
    expect(fetchConflicts).toHaveBeenCalledWith({ status: "open" });
    expect(
      within(card).getByRole("link", { name: "Identity conflicts" }),
    ).toHaveAttribute("href", "/review?tab=conflicts");
    const [row] = within(
      within(card).getByTestId("conflicts-list"),
    ).getAllByRole("listitem");
    expect(row).toHaveTextContent("+91 98765 43210 asha.k@example.com");
    expect(within(row).getByRole("link", { name: "Open" })).toHaveAttribute(
      "href",
      "/review/conflicts/f1",
    );
    for (const mid of [ASHA.mid, ASHA_K.mid]) {
      expect(within(row).getByRole("link", { name: mid })).toHaveAttribute(
        "href",
        `/customers/${mid}`,
      );
    }
  });

  it("shows no conflicts card when none is open", async () => {
    fetchConflicts.mockResolvedValue({ success: true, data: [] });
    renderPanel();

    await vi.waitFor(() => expect(fetchConflicts).toHaveBeenCalled());
    expect(screen.queryByTestId("conflicts-card")).toBeNull();
  });
});

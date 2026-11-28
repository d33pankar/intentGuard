import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { caseItem, disputedItem } from "@/test/datasets";

const api = vi.hoisted(() => ({ listItems: vi.fn() }));
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    annotationItemsListInfiniteOptions: (
      options: Parameters<typeof actual.annotationItemsListQueryKey>[0],
    ) => ({
      queryKey: actual.annotationItemsListInfiniteQueryKey(options),
      queryFn: ({ pageParam }: { pageParam: unknown }) =>
        api.listItems(options.path, options.query, pageParam),
    }),
  };
});

import { DisputedItemsCard } from "./disputed-items-card";

function renderCard() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <DisputedItemsCard taskId="t1" />
    </QueryClientProvider>,
  );
}

describe("DisputedItemsCard", () => {
  beforeEach(() => {
    api.listItems.mockReset();
  });

  it("says when no item is disputed", async () => {
    api.listItems.mockResolvedValue({
      success: true,
      data: { items: [], next_cursor: null },
    });
    renderCard();

    expect(await screen.findByTestId("disputed-items-empty")).toHaveTextContent(
      "No item is disputed.",
    );
    expect(api.listItems).toHaveBeenCalledWith(
      { task_id: "t1" },
      { state: "disputed", limit: 50 },
      { path: { task_id: "t1" }, query: {} },
    );
  });

  it("loads the next page of disputes from the cursor", async () => {
    api.listItems
      .mockResolvedValueOnce({
        success: true,
        data: { items: [disputedItem()], next_cursor: "c2" },
      })
      .mockResolvedValueOnce({
        success: true,
        data: {
          items: [disputedItem({ id: "i5", position: 5 })],
          next_cursor: null,
        },
      });
    const user = userEvent.setup();
    renderCard();
    expect(await screen.findAllByTestId("disputed-item-row")).toHaveLength(1);

    await user.click(screen.getByRole("button", { name: "Load more" }));

    expect(await screen.findAllByTestId("disputed-item-row")).toHaveLength(2);
    expect(api.listItems).toHaveBeenLastCalledWith(
      { task_id: "t1" },
      { state: "disputed", limit: 50 },
      "c2",
    );
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });
  it("names a disputed case by its row and window, never its position (slice 4.9)", async () => {
    const readings = disputedItem().annotations;
    api.listItems.mockResolvedValue({
      success: true,
      data: {
        items: [
          caseItem({
            id: "ci3",
            // A rank in a server-keyed order, hash-sized here: never shown.
            position: 2093847561,
            state: "disputed",
            annotation_count: 2,
            annotations: readings,
          }),
        ],
        next_cursor: null,
      },
    });
    renderCard();

    const row = await screen.findByTestId("disputed-item-row");
    expect(within(row).getByTestId("disputed-item-name")).toHaveTextContent(
      "Case 1October 2026",
    );
    expect(row).not.toHaveTextContent("2093847561");
    expect(
      within(row).getByRole("link", { name: "Adjudicate case 1" }),
    ).toHaveAttribute("href", "/datasets/tasks/t1/items/ci3");
  });
});

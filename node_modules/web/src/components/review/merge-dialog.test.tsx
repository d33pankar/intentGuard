import {
  communicationsListInfiniteQueryKey,
  customerStatusListQueryKey,
  customersGetQueryKey,
  dashboardSummaryQueryKey,
  identityConflictsGetQueryKey,
  productsListQueryKey,
  reviewsQueueConflictsQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MERGE_NOTE_MAX_CHARS } from "@/lib/reviews";

const merge = vi.fn();
// The real query-key helpers stay: the cache is seeded with the keys other screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@intentguard/api-client")>()),
  customersMergeMutation: () => ({
    mutationFn: (options: unknown) => merge(options),
  }),
}));

import { MergeDialog } from "./merge-dialog";

/** What a merge leaves stale: both customers, the group's lists, the conflict, the dashboard. */
const MERGED_SCREENS = [
  customersGetQueryKey({ path: { mid: "MID-000007" } }),
  customersGetQueryKey({ path: { mid: "MID-000008" } }),
  communicationsListInfiniteQueryKey({
    query: { status: null, customer: "MID-000007", limit: 50 },
  }),
  customerStatusListQueryKey({ query: { customer: "MID-000007" } }),
  identityConflictsGetQueryKey({ path: { conflict_id: "f1" } }),
  reviewsQueueConflictsQueryKey({ query: { q: "MID-000007", limit: 50 } }),
  dashboardSummaryQueryKey({ query: {} }),
];
/** Unaffected by a merge. */
const PRODUCTS = productsListQueryKey({ query: { include_archived: false } });

function renderDialog() {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: 0 } },
  });
  for (const key of [...MERGED_SCREENS, PRODUCTS]) {
    client.setQueryData(key, { data: null });
  }
  const onMerged = vi.fn();
  render(
    <QueryClientProvider client={client}>
      <MergeDialog
        conflictId="f1"
        survivorMid="MID-000007"
        mergedMid="MID-000008"
        onMerged={onMerged}
      />
    </QueryClientProvider>,
  );
  return { client, onMerged };
}

async function open(user: ReturnType<typeof userEvent.setup>) {
  await user.click(
    screen.getByRole("button", { name: "Merge MID-000008 into MID-000007" }),
  );
  return screen.findByTestId("merge-dialog");
}

describe("MergeDialog", () => {
  beforeEach(() => {
    merge.mockReset();
  });

  it("asks before merging, and says that nothing moves", async () => {
    const user = userEvent.setup();
    renderDialog();

    const dialog = await open(user);

    expect(
      within(dialog).getByRole("heading", {
        name: "Merge MID-000008 into MID-000007",
      }),
    ).toBeInTheDocument();
    expect(dialog).toHaveTextContent(/Nothing moves/);
    expect(within(dialog).getByLabelText("Note (optional)")).toHaveValue("");
    expect(merge).not.toHaveBeenCalled();
  });

  it("merges into the survivor named by the conflict, closes, and marks what a merge changes stale", async () => {
    merge.mockResolvedValue({ success: true, data: { mid: "MID-000007" } });
    const user = userEvent.setup();
    const { client, onMerged } = renderDialog();
    const dialog = await open(user);

    await user.type(
      within(dialog).getByLabelText("Note (optional)"),
      "  Confirmed by phone.  ",
    );
    await user.click(within(dialog).getByRole("button", { name: "Merge" }));

    await vi.waitFor(() =>
      expect(screen.queryByTestId("merge-dialog")).toBeNull(),
    );
    expect(merge).toHaveBeenCalledWith(
      expect.objectContaining({
        path: { mid: "MID-000007" },
        body: {
          merged_mid: "MID-000008",
          conflict_id: "f1",
          note: "Confirmed by phone.",
        },
      }),
    );
    expect(onMerged).toHaveBeenCalledTimes(1);
    for (const key of MERGED_SCREENS) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
    expect(client.getQueryState(PRODUCTS)?.isInvalidated).toBe(false);
  });

  it("keeps a note within 1,000 characters", async () => {
    const user = userEvent.setup();
    renderDialog();
    const dialog = await open(user);

    await user.click(within(dialog).getByLabelText("Note (optional)"));
    await user.paste("x".repeat(MERGE_NOTE_MAX_CHARS + 1));
    await user.click(within(dialog).getByRole("button", { name: "Merge" }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "A note is at most 1,000 characters",
    );
    expect(merge).not.toHaveBeenCalled();
  });

  it("shows a refusal as the API words it and stays open", async () => {
    merge.mockRejectedValue({
      success: false,
      error: {
        code: "already_merged",
        title: "Conflict",
        detail: "MID-000008 is already merged",
      },
    });
    const user = userEvent.setup();
    const { client, onMerged } = renderDialog();
    const dialog = await open(user);

    await user.click(within(dialog).getByRole("button", { name: "Merge" }));

    expect(await within(dialog).findByTestId("merge-notice")).toHaveTextContent(
      "MID-000008 is already merged",
    );
    expect(screen.getByTestId("merge-dialog")).toBeInTheDocument();
    expect(onMerged).not.toHaveBeenCalled();
    expect(client.getQueryState(MERGED_SCREENS[0])?.isInvalidated).toBe(false);
  });

  it("starts over each time it opens", async () => {
    merge.mockRejectedValue({
      success: false,
      error: {
        code: "conflict_not_resolved",
        title: "Conflict",
        detail: "The conflict is not resolved as the same customer",
      },
    });
    const user = userEvent.setup();
    renderDialog();
    let dialog = await open(user);
    await user.type(within(dialog).getByLabelText("Note (optional)"), "Why");
    await user.click(within(dialog).getByRole("button", { name: "Merge" }));
    await within(dialog).findByText(
      "The conflict is not resolved as the same customer",
    );

    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await vi.waitFor(() =>
      expect(screen.queryByTestId("merge-dialog")).toBeNull(),
    );
    dialog = await open(user);

    expect(within(dialog).getByLabelText("Note (optional)")).toHaveValue("");
    expect(within(dialog).getByTestId("merge-notice")).toBeEmptyDOMElement();
  });
});

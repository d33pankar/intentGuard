import {
  annotationItemsNextQueryKey,
  annotationTasksGetQueryKey,
  annotationTasksListInfiniteQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { progressOf, refused, task } from "@/test/datasets";

const close = vi.fn();
// The real query-key helpers stay: the cache is seeded with the keys other screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@intentguard/api-client")>()),
  annotationTasksCloseMutation: () => ({
    mutationFn: (options: unknown) => close(options),
  }),
}));

import { CloseTaskDialog } from "./close-task-dialog";

const DETAIL = annotationTasksGetQueryKey({ path: { task_id: "t1" } });
const LIST = annotationTasksListInfiniteQueryKey({ query: { limit: 50 } });
const NEXT = annotationItemsNextQueryKey({ path: { task_id: "t1" } });
const OPEN = task({
  progress: progressOf({ open: 1, agreed: 2, disputed: 2 }),
});

function renderDialog() {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: 0 } },
  });
  client.setQueryData(DETAIL, { success: true, data: OPEN });
  client.setQueryData(LIST, { pages: [], pageParams: [] });
  client.setQueryData(NEXT, { data: null });
  render(
    <QueryClientProvider client={client}>
      <CloseTaskDialog task={OPEN} />
    </QueryClientProvider>,
  );
  return client;
}

async function open(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: "Close task" }));
  return screen.findByTestId("close-task-dialog");
}

describe("CloseTaskDialog", () => {
  beforeEach(() => {
    close.mockReset();
  });

  it("asks first, saying what is still open and disputed", async () => {
    const user = userEvent.setup();
    renderDialog();

    const dialog = await open(user);

    expect(dialog).toHaveTextContent(
      "1 item is still open, and 2 disputed items wait for an adjudication.",
    );
    // Focus starts on the way out, so Enter never closes the task by accident.
    expect(
      within(dialog).getByRole("button", { name: "Keep it open" }),
    ).toHaveFocus();
    expect(close).not.toHaveBeenCalled();
  });

  it("closes the task: the page shows it closed, and the list and next item are stale", async () => {
    const closed = task({
      status: "closed",
      closed_at: "2026-11-21T15:00:00Z",
      progress: progressOf({ agreed: 4 }),
    });
    close.mockResolvedValue({ success: true, data: closed });
    const user = userEvent.setup();
    const client = renderDialog();
    const dialog = await open(user);

    await user.click(
      within(dialog).getByRole("button", { name: "Close the task" }),
    );

    expect(close).toHaveBeenCalledWith({ path: { task_id: "t1" } });
    await vi.waitFor(() =>
      expect(screen.queryByTestId("close-task-dialog")).toBeNull(),
    );
    expect(
      (client.getQueryData(DETAIL) as { data: { status: string } }).data.status,
    ).toBe("closed");
    expect(client.getQueryState(LIST)?.isInvalidated).toBe(true);
    expect(client.getQueryState(NEXT)?.isInvalidated).toBe(true);
  });

  it("explains a refusal while disputes wait, and reads the task again", async () => {
    close.mockRejectedValue(
      refused("task_has_disputes", "Disputed items wait for an adjudication"),
    );
    const user = userEvent.setup();
    const client = renderDialog();
    const dialog = await open(user);

    await user.click(
      within(dialog).getByRole("button", { name: "Close the task" }),
    );

    expect(
      await within(dialog).findByTestId("close-task-notice"),
    ).toHaveTextContent(
      "2 disputed items wait for an adjudication. Settle each one from the disputed items on this page, then close the task.",
    );
    expect(client.getQueryState(DETAIL)?.isInvalidated).toBe(true);
    // The dialog stays, with its answer.
    expect(screen.getByTestId("close-task-dialog")).toBeInTheDocument();
  });

  it("starts afresh when opened again", async () => {
    close.mockRejectedValue(refused("task_closed", "Closed"));
    const user = userEvent.setup();
    renderDialog();
    let dialog = await open(user);
    await user.click(
      within(dialog).getByRole("button", { name: "Close the task" }),
    );
    expect(
      await within(dialog).findByTestId("close-task-notice"),
    ).toHaveTextContent("The task is closed already.");

    await user.click(
      within(dialog).getByRole("button", { name: "Keep it open" }),
    );
    dialog = await open(user);

    expect(
      within(dialog).getByTestId("close-task-notice"),
    ).toBeEmptyDOMElement();
  });
});

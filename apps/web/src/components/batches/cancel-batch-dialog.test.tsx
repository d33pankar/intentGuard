import {
  type BatchOut,
  type BatchStatus,
  batchesGetQueryKey,
  batchesListInfiniteQueryKey,
  batchesRecordsListInfiniteQueryKey,
  communicationsListInfiniteQueryKey,
} from "@intentguard/api-client";
import {
  QueryClient,
  QueryClientProvider,
  useQuery,
} from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Activity, type ReactNode, useRef } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { batch, progressOf } from "@/test/batches";

const mocks = vi.hoisted(() => ({ cancel: vi.fn() }));

// The real query-key helpers stay: the cache is seeded with the keys the batch screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@intentguard/api-client")>()),
  batchesCancelMutation: () => ({
    mutationFn: (options: unknown) => mocks.cancel(options),
  }),
}));

import { CancelBatchDialog } from "./cancel-batch-dialog";

const WORKING = batch({
  progress: progressOf({ pending: 3, created: 1 }),
});
const CANCELLED = batch({
  status: "cancelled",
  cancelled_at: "2026-11-21T10:31:00Z",
  progress: progressOf({ cancelled: 3, created: 1 }),
});

const DETAIL = batchesGetQueryKey({ path: { batch_id: "b1" } });
/** What a cancel leaves stale: the batch's page, its records and the list. */
const CANCELLED_SCREENS = [
  DETAIL,
  batchesRecordsListInfiniteQueryKey({
    path: { batch_id: "b1" },
    query: { outcome: null, limit: 200 },
  }),
  batchesListInfiniteQueryKey({ query: { status: null, limit: 200 } }),
];
/** Communications a batch created stay: a cancel changes none. */
const COMMUNICATIONS = communicationsListInfiniteQueryKey({
  query: { status: null, customer: null, batch_id: "b1", limit: 50 },
});

/**
 * The dialog as the batch's page holds it: the batch read from its query,
 * which a cancel writes, and the page's heading for focus to return to.
 */
function Page({ shown }: { shown: BatchOut }) {
  const heading = useRef<HTMLHeadingElement>(null);
  const read = useQuery({
    queryKey: DETAIL,
    queryFn: () => Promise.resolve({ success: true, data: shown }),
    initialData: { success: true, data: shown },
    enabled: false,
  });
  const current = read.data.data ?? shown;
  return (
    <>
      <h1 ref={heading} tabIndex={-1}>
        {current.name}
      </h1>
      <CancelBatchDialog batch={current} returnFocus={heading} />
    </>
  );
}

function tree(
  client: QueryClient,
  shown: BatchOut,
  mode: "visible" | "hidden" = "visible",
): ReactNode {
  return (
    <QueryClientProvider client={client}>
      <Activity mode={mode}>
        <Page shown={shown} />
      </Activity>
    </QueryClientProvider>
  );
}

function renderDialog(shown: BatchOut = WORKING) {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: 0 } },
  });
  for (const key of [...CANCELLED_SCREENS, COMMUNICATIONS]) {
    client.setQueryData(key, { data: null });
  }
  client.setQueryData(DETAIL, { success: true, data: shown });
  const view = render(tree(client, shown));
  return { client, view };
}

async function open(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: "Cancel batch" }));
  return screen.findByTestId("cancel-batch-dialog");
}

function confirmButton(dialog: HTMLElement): HTMLElement {
  return within(dialog).getByRole("button", { name: "Cancel the batch" });
}

describe("CancelBatchDialog", () => {
  beforeEach(() => {
    mocks.cancel.mockReset();
  });

  it.each<[BatchStatus, boolean]>([
    ["open", true],
    ["processing", true],
    ["completed", false],
    ["cancelled", false],
    ["expired", false],
    ["failed", false],
  ])("offers to cancel a batch that is %s: %s", (status, offered) => {
    renderDialog(batch({ status }));

    expect(
      screen.queryAllByRole("button", { name: "Cancel batch" }),
    ).toHaveLength(offered ? 1 : 0);
  });

  it("asks first, and says what a cancel keeps and what it gives up", async () => {
    const user = userEvent.setup();
    renderDialog();

    const dialog = await open(user);

    expect(
      within(dialog).getByRole("heading", { name: "Cancel this batch?" }),
    ).toBeInTheDocument();
    expect(dialog).toHaveTextContent(
      "3 records are still waiting to be ingested.",
    );
    expect(dialog).toHaveTextContent(
      "Communications the batch already created stay, and are scored.",
    );
    // The confirmation is named for itself, and drawn as the step it is.
    expect(confirmButton(dialog)).toHaveClass("text-destructive");
    expect(mocks.cancel).not.toHaveBeenCalled();
  });

  it("starts on the button that keeps the batch running", async () => {
    const user = userEvent.setup();
    renderDialog();

    const dialog = await open(user);

    await vi.waitFor(() =>
      expect(
        within(dialog).getByRole("button", { name: "Keep it running" }),
      ).toHaveFocus(),
    );
  });

  it("keeps the batch running when the member thinks again", async () => {
    const user = userEvent.setup();
    renderDialog();
    const dialog = await open(user);

    await user.click(
      within(dialog).getByRole("button", { name: "Keep it running" }),
    );

    await vi.waitFor(() =>
      expect(screen.queryByTestId("cancel-batch-dialog")).toBeNull(),
    );
    expect(mocks.cancel).not.toHaveBeenCalled();
  });

  it("cancels the batch, shows it cancelled at once and marks its page, records and the list stale", async () => {
    mocks.cancel.mockResolvedValue({ success: true, data: CANCELLED });
    const user = userEvent.setup();
    const { client } = renderDialog();
    const dialog = await open(user);

    await user.click(confirmButton(dialog));

    await vi.waitFor(() =>
      expect(screen.queryByTestId("cancel-batch-dialog")).toBeNull(),
    );
    expect(mocks.cancel).toHaveBeenCalledWith(
      expect.objectContaining({ path: { batch_id: "b1" } }),
    );
    expect(client.getQueryData(DETAIL)).toEqual({
      success: true,
      data: CANCELLED,
    });
    for (const key of CANCELLED_SCREENS) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
    expect(client.getQueryState(COMMUNICATIONS)?.isInvalidated).toBe(false);
  });

  it("moves focus to the page's heading once the batch is cancelled and its button has gone", async () => {
    mocks.cancel.mockResolvedValue({ success: true, data: CANCELLED });
    const user = userEvent.setup();
    renderDialog();
    const dialog = await open(user);

    await user.click(confirmButton(dialog));

    await vi.waitFor(() =>
      expect(screen.queryByTestId("cancel-batch-dialog")).toBeNull(),
    );
    expect(screen.queryByRole("button", { name: "Cancel batch" })).toBeNull();
    await vi.waitFor(() =>
      expect(screen.getByRole("heading", { name: WORKING.name })).toHaveFocus(),
    );
  });

  it("returns focus to the page's heading when the batch ended while the dialog was open, after the exit animation", async () => {
    // A browser runs the dialog's 100 ms exit animation; jsdom has none.
    Object.defineProperty(Element.prototype, "getAnimations", {
      configurable: true,
      value: () => [
        {
          finished: new Promise<void>((resolve) => setTimeout(resolve, 100)),
          effect: { getTiming: () => ({ duration: 100, iterations: 1 }) },
          pending: false,
          playState: "running",
        },
      ],
    });
    try {
      const user = userEvent.setup();
      const { client } = renderDialog();
      const dialog = await open(user);

      // The page reads the batch again: it finished, so its button goes.
      act(() => {
        client.setQueryData(DETAIL, {
          success: true,
          data: batch({
            status: "completed",
            progress: progressOf({ created: 4 }),
          }),
        });
      });
      await vi.waitFor(() =>
        expect(
          screen.queryByRole("button", { name: "Cancel batch" }),
        ).toBeNull(),
      );
      await user.click(
        within(dialog).getByRole("button", { name: "Keep it running" }),
      );

      await vi.waitFor(() =>
        expect(screen.queryByTestId("cancel-batch-dialog")).toBeNull(),
      );
      await vi.waitFor(() =>
        expect(
          screen.getByRole("heading", { name: WORKING.name }),
        ).toHaveFocus(),
      );
    } finally {
      Reflect.deleteProperty(Element.prototype, "getAnimations");
    }
  });

  it("sends one request for two clicks in the same tick", async () => {
    const pending = Promise.withResolvers<unknown>();
    mocks.cancel.mockReturnValue(pending.promise);
    const user = userEvent.setup();
    renderDialog();
    const dialog = await open(user);

    // Both before the pending state disables the button.
    const button = confirmButton(dialog);
    act(() => {
      button.click();
      button.click();
    });
    pending.resolve({ success: true, data: CANCELLED });

    await vi.waitFor(() => expect(mocks.cancel).toHaveBeenCalled());
    expect(mocks.cancel).toHaveBeenCalledTimes(1);
  });

  it("cannot be dismissed while the cancel is under way, and then shows its answer", async () => {
    const pending = Promise.withResolvers<unknown>();
    mocks.cancel.mockReturnValue(pending.promise);
    const user = userEvent.setup();
    renderDialog();
    const dialog = await open(user);

    await user.click(confirmButton(dialog));
    expect(
      within(dialog).getByRole("button", { name: "Cancelling…" }),
    ).toBeDisabled();
    expect(
      within(dialog).getByRole("button", { name: "Keep it running" }),
    ).toBeDisabled();
    await user.keyboard("{Escape}");
    expect(screen.getByTestId("cancel-batch-dialog")).toBeInTheDocument();

    pending.reject({
      success: false,
      error: { code: "rate_limited", title: "Too many requests", detail: null },
    });

    expect(
      await within(dialog).findByText("Too many requests"),
    ).toBeInTheDocument();
  });

  it("keeps the API's answer on screen when the batch ended meanwhile, and reads the batch again", async () => {
    mocks.cancel.mockRejectedValue({
      success: false,
      error: {
        code: "batch_finished",
        title: "Batch finished",
        detail: "The batch is completed; there is nothing to cancel",
      },
    });
    const user = userEvent.setup();
    const { client } = renderDialog();
    const dialog = await open(user);

    await user.click(confirmButton(dialog));

    expect(
      await within(dialog).findByText(
        "The batch is completed; there is nothing to cancel",
      ),
    ).toBeInTheDocument();
    expect(client.getQueryState(DETAIL)?.isInvalidated).toBe(true);
    // The page reads the batch completed: the button goes, the answer stays.
    client.setQueryData(DETAIL, {
      success: true,
      data: batch({ status: "completed" }),
    });
    await vi.waitFor(() =>
      expect(screen.queryByRole("button", { name: "Cancel batch" })).toBeNull(),
    );
    expect(screen.getByTestId("cancel-batch-dialog")).toHaveTextContent(
      "there is nothing to cancel",
    );
  });

  it("starts over each time it opens", async () => {
    mocks.cancel.mockRejectedValue({
      success: false,
      error: { code: "rate_limited", title: "Too many requests", detail: null },
    });
    const user = userEvent.setup();
    renderDialog();
    let dialog = await open(user);
    await user.click(confirmButton(dialog));
    await within(dialog).findByText("Too many requests");

    await user.click(
      within(dialog).getByRole("button", { name: "Keep it running" }),
    );
    await vi.waitFor(() =>
      expect(screen.queryByTestId("cancel-batch-dialog")).toBeNull(),
    );
    dialog = await open(user);

    expect(
      within(dialog).getByTestId("cancel-batch-notice"),
    ).toBeEmptyDOMElement();
  });

  it("is closed when the page comes back after Activity hid it with the dialog open", async () => {
    const user = userEvent.setup();
    const { client, view } = renderDialog();
    await open(user);

    view.rerender(tree(client, WORKING, "hidden"));
    view.rerender(tree(client, WORKING, "visible"));

    await vi.waitFor(() =>
      expect(screen.queryByTestId("cancel-batch-dialog")).toBeNull(),
    );
    expect(
      screen.getByRole("button", { name: "Cancel batch" }),
    ).toBeInTheDocument();
  });
});

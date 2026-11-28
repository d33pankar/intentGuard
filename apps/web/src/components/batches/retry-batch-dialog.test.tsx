import {
  type BatchOut,
  type BatchProgressOut,
  type BatchStatus,
  batchesGetQueryKey,
  batchesListInfiniteQueryKey,
  batchesRecordsListInfiniteQueryKey,
  communicationsGetQueryKey,
  communicationsListInfiniteQueryKey,
  dashboardSummaryQueryKey,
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

const mocks = vi.hoisted(() => ({ retry: vi.fn() }));

// The real query-key helpers stay: the cache is seeded with the keys the batch screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@intentguard/api-client")>()),
  batchesRetryMutation: () => ({
    mutationFn: (options: unknown) => mocks.retry(options),
  }),
}));

import { NOTHING_RETRIED, RetryBatchDialog } from "./retry-batch-dialog";

/** Completed: one record failed, one is an identity conflict, one communication was not scored. */
const FAILURES = progressOf(
  { created: 2, failed: 1, identity_conflict: 1 },
  { scored: 1, failed: 1 },
);
const COMPLETED = batch({
  status: "completed",
  completed_at: "2026-11-21T10:32:00Z",
  progress: FAILURES,
});
/** The batch the retry answers with: processing again, the three failures pending. */
const RETRIED = batch({
  status: "processing",
  progress: progressOf({ created: 2, pending: 2 }, { scored: 1, pending: 1 }),
});

/** The retry's answer: the records and communications queued again, and the batch. */
function answer(records: number, scoring: number, shown: BatchOut) {
  return { success: true, data: { records, scoring, batch: shown } };
}

const DETAIL = batchesGetQueryKey({ path: { batch_id: "b1" } });
/** What a retry leaves stale: the batch, its records, the list, its communications. */
const RETRIED_SCREENS = [
  DETAIL,
  batchesRecordsListInfiniteQueryKey({
    path: { batch_id: "b1" },
    query: { outcome: null, limit: 200 },
  }),
  batchesListInfiniteQueryKey({ query: { status: null, limit: 200 } }),
  communicationsListInfiniteQueryKey({
    query: { status: null, customer: null, batch_id: "b1", limit: 50 },
  }),
  communicationsGetQueryKey({ path: { communication_id: "k1" } }),
];
/** Unchanged until the new attempts settle. */
const DASHBOARD = dashboardSummaryQueryKey({ query: {} });

/** The dialog as the batch's page holds it: the batch read from its query, and the heading. */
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
      <RetryBatchDialog batch={current} returnFocus={heading} />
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

function renderDialog(shown: BatchOut = COMPLETED) {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: 0 } },
  });
  for (const key of [...RETRIED_SCREENS, DASHBOARD]) {
    client.setQueryData(key, { data: null });
  }
  client.setQueryData(DETAIL, { success: true, data: shown });
  const view = render(tree(client, shown));
  return { client, view };
}

async function open(user: ReturnType<typeof userEvent.setup>) {
  await user.click(
    screen.getByRole("button", { name: "Retry failed records" }),
  );
  return screen.findByTestId("retry-batch-dialog");
}

function confirmButton(dialog: HTMLElement): HTMLElement {
  return within(dialog).getByRole("button", { name: "Retry the failures" });
}

describe("RetryBatchDialog", () => {
  beforeEach(() => {
    mocks.retry.mockReset();
  });

  it.each<[string, BatchStatus, BatchProgressOut, boolean]>([
    ["a completed batch with failures", "completed", FAILURES, true],
    ["a processing batch with failures", "processing", FAILURES, true],
    [
      "a batch whose only failure is scoring",
      "completed",
      progressOf({ created: 2 }, { scored: 1, failed: 1 }),
      true,
    ],
    [
      "a completed batch with nothing failed",
      "completed",
      progressOf({ created: 2, rejected: 1 }, { scored: 2 }),
      false,
    ],
    ["a cancelled batch", "cancelled", FAILURES, false],
    ["an open batch", "open", FAILURES, false],
    ["an expired batch", "expired", FAILURES, false],
  ])("offers a retry for %s: %s", (_case, status, progress, offered) => {
    renderDialog(batch({ status, progress }));

    expect(
      screen.queryAllByRole("button", { name: "Retry failed records" }),
    ).toHaveLength(offered ? 1 : 0);
  });

  it("asks first, says what a retry takes up, and sends conflicts to the review queue", async () => {
    const user = userEvent.setup();
    renderDialog();

    const dialog = await open(user);

    expect(
      within(dialog).getByRole("heading", {
        name: "Retry this batch's failures?",
      }),
    ).toBeInTheDocument();
    expect(dialog).toHaveTextContent(
      "1 record failed; 1 record is an identity conflict; 1 communication was not scored.",
    );
    expect(
      within(within(dialog).getByTestId("retry-conflicts")).getByRole("link", {
        name: "review queue",
      }),
    ).toHaveAttribute("href", "/review?tab=conflicts");
    expect(mocks.retry).not.toHaveBeenCalled();
  });

  it("mentions the review queue only when a record is an identity conflict", async () => {
    const user = userEvent.setup();
    renderDialog(
      batch({
        status: "completed",
        progress: progressOf({ created: 2, failed: 1 }),
      }),
    );

    const dialog = await open(user);

    expect(within(dialog).queryByTestId("retry-conflicts")).toBeNull();
  });

  it("retries, shows the batch processing again at once, marks what a retry changes stale, and moves focus to the heading", async () => {
    mocks.retry.mockResolvedValue(answer(2, 1, RETRIED));
    const user = userEvent.setup();
    const { client } = renderDialog();
    const dialog = await open(user);

    await user.click(confirmButton(dialog));

    await vi.waitFor(() =>
      expect(screen.queryByTestId("retry-batch-dialog")).toBeNull(),
    );
    expect(mocks.retry).toHaveBeenCalledWith(
      expect.objectContaining({ path: { batch_id: "b1" } }),
    );
    expect(client.getQueryData(DETAIL)).toEqual({
      success: true,
      data: RETRIED,
    });
    for (const key of RETRIED_SCREENS) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
    // Still processing: what its new attempts change is marked when it settles.
    expect(client.getQueryState(DASHBOARD)?.isInvalidated).toBe(false);
    // Nothing failed any more: the button goes, focus rests on the heading.
    expect(
      screen.queryByRole("button", { name: "Retry failed records" }),
    ).toBeNull();
    await vi.waitFor(() =>
      expect(
        screen.getByRole("heading", { name: COMPLETED.name }),
      ).toHaveFocus(),
    );
  });

  it("shows the API's refusal of a batch that changed meanwhile, and reads the batch again", async () => {
    mocks.retry.mockRejectedValue({
      success: false,
      error: {
        code: "batch_not_retryable",
        title: "Batch not retryable",
        detail:
          "The batch is cancelled; only a processing or completed batch is retried",
      },
    });
    const user = userEvent.setup();
    const { client } = renderDialog();
    const dialog = await open(user);

    await user.click(confirmButton(dialog));

    expect(
      await within(dialog).findByTestId("retry-batch-notice"),
    ).toHaveTextContent(
      "The batch is cancelled; only a processing or completed batch is retried",
    );
    expect(screen.getByTestId("retry-batch-dialog")).toBeInTheDocument();
    expect(client.getQueryState(DETAIL)?.isInvalidated).toBe(true);
    expect(client.getQueryState(RETRIED_SCREENS[2])?.isInvalidated).toBe(false);
  });

  it("says, as a status, when nothing was left to try", async () => {
    // Retention removed the failures' text: nothing is queued again.
    mocks.retry.mockResolvedValue(answer(0, 0, COMPLETED));
    const user = userEvent.setup();
    const { client } = renderDialog();
    const dialog = await open(user);

    await user.click(confirmButton(dialog));

    const nothing = await within(dialog).findByText(NOTHING_RETRIED);
    // An output element: a polite live region.
    expect(nothing.tagName).toBe("OUTPUT");
    expect(confirmButton(dialog)).toBeDisabled();
    expect(screen.getByTestId("retry-batch-dialog")).toBeInTheDocument();
    expect(client.getQueryState(DASHBOARD)?.isInvalidated).toBe(false);
  });

  it("counts a retry whose batch answers already completed, and marks what it changed stale", async () => {
    // A fast worker finished the record queued again before the API read the batch.
    mocks.retry.mockResolvedValue(
      answer(1, 0, { ...COMPLETED, completed_at: "2026-11-21T10:40:00Z" }),
    );
    const user = userEvent.setup();
    const { client } = renderDialog();
    const dialog = await open(user);

    await user.click(confirmButton(dialog));

    await vi.waitFor(() =>
      expect(screen.queryByTestId("retry-batch-dialog")).toBeNull(),
    );
    // The page never sees it live: what the attempts changed is stale at once.
    expect(client.getQueryState(DASHBOARD)?.isInvalidated).toBe(true);
  });

  it("starts on the button that dismisses it: Enter never follows the link to the queue", async () => {
    const user = userEvent.setup();
    renderDialog();

    const dialog = await open(user);

    await vi.waitFor(() =>
      expect(
        within(dialog).getByRole("button", { name: "Not now" }),
      ).toHaveFocus(),
    );
    expect(
      within(dialog).getByRole("link", { name: "review queue" }),
    ).not.toHaveFocus();
  });

  it("sends one request for two clicks in the same tick", async () => {
    const pending = Promise.withResolvers<unknown>();
    mocks.retry.mockReturnValue(pending.promise);
    const user = userEvent.setup();
    renderDialog();
    const dialog = await open(user);

    // Both before the pending state disables the button.
    const button = confirmButton(dialog);
    act(() => {
      button.click();
      button.click();
    });
    pending.resolve(answer(2, 1, RETRIED));

    await vi.waitFor(() => expect(mocks.retry).toHaveBeenCalled());
    expect(mocks.retry).toHaveBeenCalledTimes(1);
  });

  it("cannot be dismissed while the retry is under way", async () => {
    const pending = Promise.withResolvers<unknown>();
    mocks.retry.mockReturnValue(pending.promise);
    const user = userEvent.setup();
    renderDialog();
    const dialog = await open(user);

    await user.click(confirmButton(dialog));
    expect(
      within(dialog).getByRole("button", { name: "Retrying…" }),
    ).toBeDisabled();
    expect(
      within(dialog).getByRole("button", { name: "Not now" }),
    ).toBeDisabled();
    await user.keyboard("{Escape}");
    expect(screen.getByTestId("retry-batch-dialog")).toBeInTheDocument();

    pending.resolve(answer(2, 1, RETRIED));
    await vi.waitFor(() =>
      expect(screen.queryByTestId("retry-batch-dialog")).toBeNull(),
    );
  });

  it("starts over each time it opens", async () => {
    mocks.retry.mockResolvedValue(answer(0, 0, COMPLETED));
    const user = userEvent.setup();
    renderDialog();
    let dialog = await open(user);
    await user.click(confirmButton(dialog));
    await within(dialog).findByTestId("retry-nothing");

    await user.click(within(dialog).getByRole("button", { name: "Not now" }));
    await vi.waitFor(() =>
      expect(screen.queryByTestId("retry-batch-dialog")).toBeNull(),
    );
    dialog = await open(user);

    expect(within(dialog).getByTestId("retry-nothing")).toBeEmptyDOMElement();
    expect(confirmButton(dialog)).toBeEnabled();
  });

  it("is closed when the page comes back after Activity hid it with the dialog open", async () => {
    const user = userEvent.setup();
    const { client, view } = renderDialog();
    await open(user);

    view.rerender(tree(client, COMPLETED, "hidden"));
    view.rerender(tree(client, COMPLETED, "visible"));

    await vi.waitFor(() =>
      expect(screen.queryByTestId("retry-batch-dialog")).toBeNull(),
    );
  });
});

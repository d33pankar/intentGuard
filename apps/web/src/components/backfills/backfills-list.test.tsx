import {
  backfillsListQueryKey,
  llmCredentialsListQueryKey,
  modelsCompareQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BACKFILL_BATCH_POLL_MS, BACKFILL_POLL_MS } from "@/lib/backfills";
import { backfill } from "@/test/backfills";
import { refusal } from "@/test/llm";
import { campaignUsing } from "@/test/models";

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  get: vi.fn(),
  cancel: vi.fn(),
}));

// Real query keys, answers from the mocks.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  type Options<T extends (...args: never[]) => unknown> = Parameters<T>[0];
  return {
    ...actual,
    backfillsListInfiniteOptions: (
      o: Options<typeof actual.backfillsListInfiniteOptions>,
    ) => ({
      ...actual.backfillsListInfiniteOptions(o),
      queryFn: ({ pageParam }: { pageParam: unknown }) =>
        mocks.list(o, pageParam),
    }),
    backfillsGetOptions: (o: Options<typeof actual.backfillsGetOptions>) => ({
      ...actual.backfillsGetOptions(o),
      queryFn: () => mocks.get(o),
    }),
    backfillsCancelMutation: () => ({
      mutationFn: (o: unknown) => mocks.cancel(o),
    }),
  };
});

import { BackfillsList } from "./backfills-list";

const DONE_AT = "2026-11-23T10:05:00Z";

function page(
  items: ReturnType<typeof backfill>[],
  next: string | null = null,
) {
  return { success: true, data: { items, next_cursor: next } };
}

function renderList() {
  // The app's own query defaults (`app-providers.tsx`).
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false, staleTime: 30_000 },
      mutations: { retry: 0 },
    },
  });
  client.setQueryData(llmCredentialsListQueryKey(), {
    success: true,
    data: [],
  });
  client.setQueryData(
    modelsCompareQueryKey({
      path: { model_id: "m9" },
      query: { campaign_id: "c1" },
    }),
    { success: true, data: null },
  );
  const view = render(
    <QueryClientProvider client={client}>
      <BackfillsList modelId="m9" campaigns={[campaignUsing()]} />
    </QueryClientProvider>,
  );
  return { client, ...view };
}

/** Lets the poll interval pass, and the read it starts land. */
async function tick(times = 1, ms = BACKFILL_POLL_MS) {
  for (let i = 0; i < times; i++) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  }
}

describe("BackfillsList", () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    for (const mock of Object.values(mocks)) {
      mock.mockReset();
    }
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("says when the model has scored no past period", async () => {
    mocks.list.mockResolvedValue(page([]));
    renderList();

    expect(await screen.findByTestId("backfills-empty")).toHaveTextContent(
      "This model has not scored a past period yet.",
    );
  });

  it("shows a running backfill's status, its progress and what it is doing, under its campaign and period", async () => {
    mocks.list.mockResolvedValue(
      page([backfill({ total: 4, done: 1, failed: 1 })]),
    );
    renderList();

    const row = await screen.findByTestId("backfill-row");
    expect(within(row).getByTestId("backfill-name")).toHaveTextContent(
      "Gold Card · Default, 2026-10-24 to 2026-11-22 (UTC)",
    );
    expect(within(row).getByTestId("backfill-status")).toHaveTextContent(
      "Running",
    );
    expect(within(row).getByTestId("backfill-progress-text")).toHaveTextContent(
      "1 of 4 scored, 1 failed",
    );
    expect(within(row).getByTestId("backfill-progress")).toHaveAttribute(
      "value",
      "50",
    );
    expect(within(row).getByTestId("backfill-phase")).toHaveTextContent(
      "a job for each call",
    );
    expect(within(row).getByTestId("backfill-meta")).toHaveTextContent(
      "One job per call · up to 100 calls · started by owner@lab.test",
    );
  });

  it("reads a running backfill every few seconds, shows it move, and stops when it ends", async () => {
    mocks.list.mockResolvedValue(page([backfill({ total: 3 })]));
    mocks.get
      .mockResolvedValueOnce({
        success: true,
        data: backfill({ total: 3, done: 1 }),
      })
      .mockResolvedValueOnce({
        success: true,
        data: backfill({ total: 3, done: 2, failed: 1 }),
      })
      .mockResolvedValue({
        success: true,
        data: backfill({
          total: 3,
          done: 2,
          failed: 1,
          status: "completed",
          completed_at: DONE_AT,
          error_code: "llm_refused",
        }),
      });
    const { client } = renderList();
    const row = await screen.findByTestId("backfill-row");
    expect(mocks.get).not.toHaveBeenCalled();

    await tick();
    await waitFor(() =>
      expect(
        within(row).getByTestId("backfill-progress-text"),
      ).toHaveTextContent("1 of 3 scored"),
    );
    await tick();
    await waitFor(() =>
      expect(
        within(row).getByTestId("backfill-progress-text"),
      ).toHaveTextContent("2 of 3 scored, 1 failed"),
    );
    await tick();

    await waitFor(() =>
      expect(within(row).getByTestId("backfill-status")).toHaveTextContent(
        "Completed",
      ),
    );
    expect(within(row).getByTestId("backfill-error")).toHaveTextContent(
      "The model declined to answer this text",
    );
    expect(within(row).getByTestId("backfill-error")).toHaveTextContent(
      "llm_refused",
    );
    expect(mocks.get).toHaveBeenCalledWith({ path: { backfill_id: "b1" } });
    expect(mocks.get).toHaveBeenCalledTimes(3);
    // Over: no further read, however long the page stays open.
    await tick(3);
    expect(mocks.get).toHaveBeenCalledTimes(3);
    // What it wrote is stale on the other screens.
    expect(
      client.getQueryState(llmCredentialsListQueryKey())?.isInvalidated,
    ).toBe(true);
    expect(
      client.getQueryState(
        modelsCompareQueryKey({
          path: { model_id: "m9" },
          query: { campaign_id: "c1" },
        }),
      )?.isInvalidated,
    ).toBe(true);
  });

  it("never reads a backfill that already settled, and marks nothing stale", async () => {
    mocks.list.mockResolvedValue(
      page([
        backfill({
          status: "completed",
          done: 3,
          completed_at: DONE_AT,
        }),
      ]),
    );
    const { client } = renderList();
    const row = await screen.findByTestId("backfill-row");

    await tick(3);

    expect(mocks.get).not.toHaveBeenCalled();
    expect(within(row).getByTestId("backfill-status")).toHaveTextContent(
      "Completed",
    );
    expect(within(row).getByTestId("backfill-phase")).toHaveTextContent(
      "Completed: the shadow rows are in the comparison.",
    );
    expect(within(row).queryByTestId("backfill-error")).toBeNull();
    expect(within(row).queryByRole("button", { name: /Cancel/ })).toBeNull();
    expect(
      client.getQueryState(llmCredentialsListQueryKey())?.isInvalidated,
    ).toBe(false);
  });

  it("keeps its last figures and reads again when a read fails", async () => {
    mocks.list.mockResolvedValue(page([backfill({ total: 3, done: 1 })]));
    mocks.get.mockRejectedValueOnce(refusal("rate_limited")).mockResolvedValue({
      success: true,
      data: backfill({ total: 3, done: 2 }),
    });
    renderList();
    const row = await screen.findByTestId("backfill-row");

    await tick();
    expect(mocks.get).toHaveBeenCalledTimes(1);
    expect(within(row).getByTestId("backfill-progress-text")).toHaveTextContent(
      "1 of 3 scored",
    );
    await tick();

    await waitFor(() =>
      expect(
        within(row).getByTestId("backfill-progress-text"),
      ).toHaveTextContent("2 of 3 scored"),
    );
  });

  it("stops reading a backfill the API says is not the organization's", async () => {
    mocks.list.mockResolvedValue(page([backfill()]));
    mocks.get.mockRejectedValue(refusal("not_found"));
    renderList();
    await screen.findByTestId("backfill-row");

    await tick(4);

    expect(mocks.get).toHaveBeenCalledTimes(1);
  });

  it("follows a cancelled provider batch until the provider ends it", async () => {
    mocks.list.mockResolvedValue(
      page([
        backfill({
          mode: "provider_batch",
          submitted: true,
          status: "cancelled",
          total: 3,
        }),
      ]),
    );
    mocks.get.mockResolvedValue({
      success: true,
      data: backfill({
        mode: "provider_batch",
        submitted: true,
        status: "cancelled",
        total: 3,
        done: 2,
        failed: 1,
        completed_at: DONE_AT,
      }),
    });
    renderList();
    const row = await screen.findByTestId("backfill-row");
    expect(within(row).getByTestId("backfill-status")).toHaveTextContent(
      "Cancelling",
    );
    expect(within(row).getByTestId("backfill-phase")).toHaveTextContent(
      "answers to requests it had already processed are stored when it ends",
    );
    // Nothing more to cancel while it ends.
    expect(within(row).queryByRole("button", { name: /Cancel/ })).toBeNull();

    await tick(1, BACKFILL_BATCH_POLL_MS);

    await waitFor(() =>
      expect(within(row).getByTestId("backfill-status")).toHaveTextContent(
        "Cancelled",
      ),
    );
    expect(within(row).getByTestId("backfill-progress-text")).toHaveTextContent(
      "2 of 3 scored, 1 failed",
    );
  });

  it("reads a provider batch only every half minute, since the server moves it every five minutes", async () => {
    mocks.list.mockResolvedValue(
      page([backfill({ mode: "provider_batch", submitted: true })]),
    );
    mocks.get.mockResolvedValue({
      success: true,
      data: backfill({ mode: "provider_batch", submitted: true, done: 1 }),
    });
    renderList();
    await screen.findByTestId("backfill-row");

    // A jobs backfill would have been read seven times by now.
    await tick(7, BACKFILL_POLL_MS);
    expect(mocks.get).not.toHaveBeenCalled();

    await tick(1, BACKFILL_BATCH_POLL_MS - 7 * BACKFILL_POLL_MS);
    await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(1));
    await tick(1, BACKFILL_BATCH_POLL_MS);
    await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(2));
  });

  it("stops reading at a terminal status, whatever `completed_at` says", async () => {
    mocks.list.mockResolvedValue(page([backfill({ total: 3 })]));
    // Over (completed), with its settled time not yet written.
    mocks.get.mockResolvedValue({
      success: true,
      data: backfill({
        total: 3,
        done: 3,
        status: "completed",
        completed_at: null,
      }),
    });
    renderList();
    const row = await screen.findByTestId("backfill-row");

    await tick();
    await waitFor(() =>
      expect(within(row).getByTestId("backfill-status")).toHaveTextContent(
        "Completed",
      ),
    );
    await tick(3);

    expect(mocks.get).toHaveBeenCalledTimes(1);
  });

  it("words why a provider batch failed", async () => {
    mocks.list.mockResolvedValue(
      page([
        backfill({
          mode: "provider_batch",
          submitted: true,
          status: "failed",
          total: 3,
          failed: 3,
          error_code: "provider_batch_expired",
          completed_at: DONE_AT,
        }),
      ]),
    );
    renderList();

    const row = await screen.findByTestId("backfill-row");
    expect(within(row).getByTestId("backfill-status")).toHaveTextContent(
      "Failed",
    );
    expect(within(row).getByTestId("backfill-error")).toHaveTextContent(
      "The provider let the batch expire before it was answered.",
    );
  });

  it("reads a next page on request", async () => {
    mocks.list.mockImplementation(async (_options, pageParam) =>
      pageParam === "cursor-2"
        ? page([
            backfill({ id: "b2", status: "completed", completed_at: DONE_AT }),
          ])
        : page(
            [
              backfill({
                id: "b1",
                status: "completed",
                completed_at: DONE_AT,
              }),
            ],
            "cursor-2",
          ),
    );
    const user = userEvent.setup();
    renderList();
    await screen.findAllByTestId("backfill-row");
    expect(screen.getAllByTestId("backfill-row")).toHaveLength(1);

    await user.click(screen.getByRole("button", { name: "Load more" }));

    await waitFor(() =>
      expect(screen.getAllByTestId("backfill-row")).toHaveLength(2),
    );
  });

  describe("cancelling", () => {
    async function open(user: ReturnType<typeof userEvent.setup>) {
      await user.click(
        await screen.findByRole("button", {
          name: /^Cancel Gold Card · Default/,
        }),
      );
      return screen.findByTestId("cancel-backfill-dialog");
    }

    it("asks first, says what stays and what is not sent, and cancels nothing until confirmed", async () => {
      mocks.list.mockResolvedValue(page([backfill({ total: 3, done: 1 })]));
      const user = userEvent.setup();
      renderList();

      const dialog = await open(user);

      expect(
        within(dialog).getByRole("heading", { name: "Cancel this backfill?" }),
      ).toBeInTheDocument();
      expect(dialog).toHaveTextContent("2 calls have not settled yet.");
      expect(dialog).toHaveTextContent("What has not been sent is not sent.");
      expect(dialog).toHaveTextContent(
        "A job a worker already holds finishes, and its request counts against the daily cap.",
      );
      expect(dialog).toHaveTextContent("The shadow rows already written stay");
      expect(mocks.cancel).not.toHaveBeenCalled();
      // Focus starts on the safe choice.
      await vi.waitFor(() =>
        expect(
          within(dialog).getByRole("button", { name: "Keep it running" }),
        ).toHaveFocus(),
      );
    });

    it("says what a provider batch does when it is cancelled", async () => {
      mocks.list.mockResolvedValue(
        page([backfill({ mode: "provider_batch", submitted: true })]),
      );
      const user = userEvent.setup();
      renderList();

      const dialog = await open(user);

      expect(dialog).toHaveTextContent(
        "The provider is asked to stop its batch. The answers to the requests it had already processed are stored when the batch ends",
      );
    });

    it("keeps it running when the member thinks again", async () => {
      mocks.list.mockResolvedValue(page([backfill()]));
      const user = userEvent.setup();
      renderList();
      const dialog = await open(user);

      await user.click(
        within(dialog).getByRole("button", { name: "Keep it running" }),
      );

      await vi.waitFor(() =>
        expect(screen.queryByTestId("cancel-backfill-dialog")).toBeNull(),
      );
      expect(mocks.cancel).not.toHaveBeenCalled();
    });

    it("cancels it, shows it cancelled at once, and marks the list, the comparisons and the credentials stale", async () => {
      mocks.list.mockResolvedValue(page([backfill({ total: 3, done: 1 })]));
      mocks.cancel.mockResolvedValue({
        success: true,
        data: backfill({
          total: 3,
          done: 1,
          status: "cancelled",
          completed_at: DONE_AT,
        }),
      });
      const user = userEvent.setup();
      const { client } = renderList();
      const dialog = await open(user);

      await user.click(
        within(dialog).getByRole("button", { name: "Cancel the backfill" }),
      );

      await vi.waitFor(() =>
        expect(screen.queryByTestId("cancel-backfill-dialog")).toBeNull(),
      );
      expect(mocks.cancel).toHaveBeenCalledWith({
        path: { backfill_id: "b1" },
      });
      const row = screen.getByTestId("backfill-row");
      // Its button is gone: focus goes to the row, not to the page's start.
      await vi.waitFor(() =>
        expect(within(row).getByTestId("backfill-name")).toHaveFocus(),
      );
      await waitFor(() =>
        expect(within(row).getByTestId("backfill-status")).toHaveTextContent(
          "Cancelled",
        ),
      );
      expect(
        client.getQueryState(
          backfillsListQueryKey({ path: { model_id: "m9" } }),
        )?.isInvalidated ?? true,
      ).toBe(true);
      expect(
        client.getQueryState(llmCredentialsListQueryKey())?.isInvalidated,
      ).toBe(true);
      expect(
        client.getQueryState(
          modelsCompareQueryKey({
            path: { model_id: "m9" },
            query: { campaign_id: "c1" },
          }),
        )?.isInvalidated,
      ).toBe(true);
    });

    it("says so when it ended before the cancel arrived (409 backfill_not_running), and keeps the dialog open", async () => {
      mocks.list.mockResolvedValue(page([backfill()]));
      mocks.cancel.mockRejectedValue(refusal("backfill_not_running"));
      const user = userEvent.setup();
      renderList();
      const dialog = await open(user);

      await user.click(
        within(dialog).getByRole("button", { name: "Cancel the backfill" }),
      );

      expect(
        await within(dialog).findByTestId("cancel-backfill-notice"),
      ).toHaveTextContent("no longer running");
      expect(screen.getByTestId("cancel-backfill-dialog")).toBeInTheDocument();
    });
  });
});

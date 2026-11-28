import type { QueueItemOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const HOUR = 3_600_000;

const fetchQueue = vi.fn();
const fetchConflicts = vi.fn();
const fetchSummary = vi.fn();
// The real key helpers stay: the queue is cached under the keys the invalidation reaches.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    reviewsQueueDecisionsInfiniteOptions: (
      options: Parameters<
        typeof actual.reviewsQueueDecisionsInfiniteQueryKey
      >[0],
    ) => ({
      queryKey: actual.reviewsQueueDecisionsInfiniteQueryKey(options),
      queryFn: () => fetchQueue(options?.query),
    }),
    reviewsQueueConflictsInfiniteOptions: (
      options: Parameters<
        typeof actual.reviewsQueueConflictsInfiniteQueryKey
      >[0],
    ) => ({
      queryKey: actual.reviewsQueueConflictsInfiniteQueryKey(options),
      queryFn: () => fetchConflicts(options?.query),
    }),
    reviewsSummaryOptions: () => ({
      queryKey: actual.reviewsSummaryQueryKey(),
      queryFn: () => fetchSummary(),
    }),
    campaignsListOptions: (
      options: Parameters<typeof actual.campaignsListQueryKey>[0],
    ) => ({
      queryKey: actual.campaignsListQueryKey(options),
      // Every product starts with a campaign called "Default".
      queryFn: async () => ({
        success: true,
        data: [
          { id: "c1", name: "Default", product_name: "Gold Card" },
          { id: "c2", name: "Q4 push", product_name: "Platinum Card" },
        ],
      }),
    }),
  };
});

import type { QueueTab } from "@/lib/reviews";
import { ReviewQueue } from "./review-queue";

/** A queue item that entered the queue 3 h 20 min ago, under a 48-hour SLA. */
function item(id: string, overrides: Partial<QueueItemOut> = {}): QueueItemOut {
  const entered = Date.now() - 3 * HOUR - 20 * 60_000;
  return {
    decision: {
      id,
      customer: {
        id: `u-${id}`,
        mid: `MID-00000${id.slice(-1)}`,
        full_name: "",
        merged_into_mid: null,
      },
      decided_customer_id: `u-${id}`,
      campaign_id: "c1",
      window_id: "default",
      window_start: null,
      window_end: null,
      version: 1,
      status: "REQUIRES_REVIEW",
      engine_resolution: null,
      to_stop: null,
      aggregate_score: 0.5,
      policy_id: "p1",
      policy_version: 1,
      reason: "Bare reply: abstained",
      source: "engine",
      author_display: "Engine",
      supersedes_id: null,
      created_at: new Date(entered).toISOString(),
    },
    campaign: {
      id: "c1",
      name: "Default",
      product_id: "p1",
      product_name: "Gold Card",
    },
    communication_id: `k-${id}`,
    assessment: {
      id: `a-${id}`,
      label: "UNCERTAIN",
      score: 0.5,
      guard: "bare_reply",
    },
    entered_at: new Date(entered).toISOString(),
    due_at: new Date(entered + 48 * HOUR).toISOString(),
    overdue: false,
    review_reason: "",
    assignment: null,
    ...overrides,
  };
}

const ASHA = item("d1", {
  decision: {
    ...item("d1").decision,
    customer: {
      id: "u1",
      mid: "MID-000001",
      full_name: "Asha Rao",
      merged_into_mid: null,
    },
  },
});
const LATE = item("d2", {
  campaign: {
    id: "c2",
    name: "Q4 push",
    product_id: "p2",
    product_name: "Platinum Card",
  },
  due_at: new Date(Date.now() - HOUR).toISOString(),
  overdue: true,
  assignment: {
    id: "as1",
    subject_kind: "decision",
    customer_id: "u-d2",
    campaign_id: "c2",
    window_id: "default",
    conflict_id: null,
    assignee_id: "m-2",
    assignee_display: "reviewer@lab.test",
    assigned_by_id: "m-2",
    created_at: "2026-11-01T09:00:00Z",
  },
});
const NO_SLA = item("d3", { due_at: null, communication_id: null });

function page(items: QueueItemOut[]) {
  return { success: true, data: { items, next_cursor: null } };
}

function renderQueue(canDecide = true, initialTab?: QueueTab) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <ReviewQueue
        canDecide={canDecide}
        membershipId="m-1"
        initialTab={initialTab}
      />
    </QueryClientProvider>,
  );
}

/** The text of each body row's cells, by column header. */
async function rowsByColumn() {
  const table = await screen.findByTestId("review-queue-table");
  const headers = within(table)
    .getAllByRole("columnheader")
    .map((h) => h.textContent ?? "");
  const body = within(table).getAllByRole("rowgroup")[1];
  return within(body)
    .getAllByRole("row")
    .map((row) => {
      const cells = within(row).getAllByRole("cell");
      return Object.fromEntries(
        headers.map((header, i) => [header, cells[i]]),
      ) as Record<string, HTMLElement>;
    });
}

const FIRST_PAGE = {
  assignee: "any",
  campaign_id: null,
  overdue: null,
  q: null,
  limit: 50,
};

describe("ReviewQueue", () => {
  beforeEach(() => {
    fetchQueue.mockReset();
    fetchConflicts.mockReset();
    fetchSummary.mockReset();
    fetchQueue.mockResolvedValue(page([ASHA, LATE, NO_SLA]));
    fetchConflicts.mockResolvedValue(page([]));
    fetchSummary.mockResolvedValue({
      success: true,
      data: {
        open: 3,
        unassigned: 2,
        mine: 1,
        overdue: 1,
        conflicts_open: 5,
        conflicts_unassigned: 4,
        conflicts_mine: 0,
        conflicts_overdue: 2,
      },
    });
  });

  it("lists each item's customer, campaign, model, age, SLA and assignee, oldest first as the API gives them", async () => {
    renderQueue();
    const [asha, late, noSla] = await rowsByColumn();

    expect(asha.Customer).toHaveTextContent("Asha Rao");
    expect(asha.Customer).toHaveTextContent("MID-000001");
    expect(asha["Product · campaign"]).toHaveTextContent("Gold Card · Default");
    expect(asha.Model).toHaveTextContent("UNCERTAIN");
    expect(asha.Model).toHaveTextContent("0.50");
    expect(asha.Model).toHaveTextContent("bare reply");
    expect(asha.Waiting).toHaveTextContent("3 h");
    expect(within(asha.SLA).getByTestId("sla-badge")).toHaveTextContent(
      "Due in 44 h",
    );
    expect(asha.Assignee).toHaveTextContent("Unassigned");

    expect(late["Product · campaign"]).toHaveTextContent(
      "Platinum Card · Q4 push",
    );
    expect(within(late.SLA).getByTestId("sla-badge")).toHaveTextContent(
      "Overdue",
    );
    expect(within(late.SLA).getByTestId("sla-badge")).toHaveAttribute(
      "data-state",
      "overdue",
    );
    expect(late.Assignee).toHaveTextContent("reviewer@lab.test");

    // No name: a dash; no SLA in the organization: said so.
    expect(noSla.Customer).toHaveTextContent("—");
    expect(noSla.SLA).toHaveTextContent("No SLA");
    expect(fetchQueue).toHaveBeenCalledWith(FIRST_PAGE);
  });

  it("tags an item the band could not read for want of a calibration, in full on hover", async () => {
    fetchQueue.mockResolvedValue(
      page([{ ...ASHA, review_reason: "calibration_missing_for_style" }, LATE]),
    );
    renderQueue();
    const [asha, late] = await rowsByColumn();

    const tag = within(asha.Model).getByTestId("queue-review-reason");
    expect(tag).toHaveTextContent("No calibration for the style asked");
    expect(tag.getAttribute("title")).toMatch(
      /^The policy reads calibrated scores, and its own model scored this call/,
    );
    expect(within(late.Model).queryByTestId("queue-review-reason")).toBeNull();
  });

  it("tags an item whose window's new evidence contests a verdict, in full on hover", async () => {
    fetchQueue.mockResolvedValue(
      page([{ ...ASHA, review_reason: "verdict_contested" }, LATE]),
    );
    renderQueue();
    const [asha] = await rowsByColumn();

    const tag = within(asha.Model).getByTestId("queue-review-reason");
    expect(tag).toHaveTextContent(
      "New evidence disagrees with the reviewer's verdict",
    );
    expect(tag.getAttribute("title")).toMatch(
      /^New evidence disagrees with the reviewer's verdict for this window: a person's verdict held it/,
    );
  });

  it("names a windowed item's window, labels its verdict the newest input's and shows the fused score", async () => {
    fetchQueue.mockResolvedValue(
      page([
        {
          ...ASHA,
          decision: {
            ...ASHA.decision,
            window_id: "2026-10",
            window_start: "2026-10-01T00:00:00Z",
            window_end: "2026-11-01T00:00:00Z",
          },
        },
        LATE,
      ]),
    );
    renderQueue();
    const [asha, late] = await rowsByColumn();

    const campaign = asha["Product · campaign"];
    expect(within(campaign).getByTestId("queue-window")).toHaveTextContent(
      "October 2026",
    );
    expect(
      within(late["Product · campaign"]).queryByTestId("queue-window"),
    ).toBeNull();
    // The assessment is one text's: the newest input's, beside the fused score.
    expect(
      within(asha.Model).getByTestId("queue-newest-input"),
    ).toHaveTextContent("Newest input");
    expect(
      within(asha.Model).getByTestId("queue-fused-score"),
    ).toHaveTextContent(`Fused ${ASHA.decision.aggregate_score.toFixed(2)}`);
    expect(within(late.Model).queryByTestId("queue-newest-input")).toBeNull();
    expect(within(late.Model).queryByTestId("queue-fused-score")).toBeNull();
  });

  it("tags a window cut off with no valid input, which has no communication, assessment or input (slice 4.8)", async () => {
    const cutOff: QueueItemOut = {
      ...ASHA,
      decision: {
        ...ASHA.decision,
        window_id: "2026-09",
        window_start: "2026-09-01T00:00:00Z",
        window_end: "2026-10-01T00:00:00Z",
        aggregate_score: 0.5,
      },
      communication_id: null,
      assessment: null,
      review_reason: "no_valid_input",
    };
    fetchQueue.mockResolvedValue(page([cutOff, LATE]));
    renderQueue();
    const [row] = await rowsByColumn();

    const tag = within(row.Model).getByTestId("queue-review-reason");
    expect(tag).toHaveTextContent(
      "No channel gave a usable score before the cutoff",
    );
    expect(tag.getAttribute("title")).toMatch(
      /^No channel gave a usable score before the cutoff: every communication in the window failed or was skipped/,
    );
    expect(
      within(row.Model).getByTestId("queue-newest-input"),
    ).toHaveTextContent("No input");
    expect(
      within(row.Model).getByTestId("queue-fused-score"),
    ).toHaveTextContent("Fused 0.50");
    expect(
      within(row["Product · campaign"]).getByTestId("queue-window"),
    ).toHaveTextContent("September 2026");
    // Its page opens without a communication.
    expect(
      within(row.Customer.closest("tr") as HTMLElement).getByRole("link", {
        name: "Review",
      }),
    ).toHaveAttribute("href", "/review/decisions/d1");
  });

  it("opens each item's page with the communication behind it", async () => {
    renderQueue();
    const [asha, , noSla] = await rowsByColumn();

    const rows = [asha, noSla].map((cells) =>
      within(cells.Customer.closest("tr") as HTMLElement).getByRole("link", {
        name: "Review",
      }),
    );
    expect(rows[0]).toHaveAttribute(
      "href",
      "/review/decisions/d1?communication=k-d1",
    );
    // An item without a communication still opens; its page says the transcript is unavailable.
    expect(rows[1]).toHaveAttribute("href", "/review/decisions/d3");
  });

  it("shows the queue's counts above the table", async () => {
    renderQueue();

    const summary = await screen.findByTestId("review-summary");
    await vi.waitFor(() =>
      expect(within(summary).getByTestId("summary-open")).toHaveTextContent(
        "3",
      ),
    );
    expect(within(summary).getByTestId("summary-unassigned")).toHaveTextContent(
      "2",
    );
    expect(within(summary).getByTestId("summary-mine")).toHaveTextContent("1");
    expect(within(summary).getByTestId("summary-overdue")).toHaveTextContent(
      "1",
    );
  });

  it("asks the API for what each filter narrows the queue to", async () => {
    const user = userEvent.setup();
    renderQueue();
    await screen.findByTestId("review-queue-table");

    await user.selectOptions(screen.getByLabelText("Assignee"), "me");
    await vi.waitFor(() =>
      expect(fetchQueue).toHaveBeenLastCalledWith({
        ...FIRST_PAGE,
        assignee: "me",
      }),
    );

    await screen.findByRole("option", { name: "Platinum Card · Q4 push" });
    await user.selectOptions(screen.getByLabelText("Campaign"), "c2");
    await vi.waitFor(() =>
      expect(fetchQueue).toHaveBeenLastCalledWith({
        ...FIRST_PAGE,
        assignee: "me",
        campaign_id: "c2",
      }),
    );

    await user.click(screen.getByRole("checkbox", { name: "Overdue only" }));
    await vi.waitFor(() =>
      expect(fetchQueue).toHaveBeenLastCalledWith({
        ...FIRST_PAGE,
        assignee: "me",
        campaign_id: "c2",
        overdue: true,
      }),
    );

    await user.type(screen.getByLabelText("Find a customer"), " Asha {Enter}");
    await vi.waitFor(() =>
      expect(fetchQueue).toHaveBeenLastCalledWith({
        assignee: "me",
        campaign_id: "c2",
        overdue: true,
        q: "Asha",
        limit: 50,
      }),
    );
  });

  it("ignores a search the API would ignore: under two characters", async () => {
    const user = userEvent.setup();
    renderQueue();
    await screen.findByTestId("review-queue-table");

    await user.type(screen.getByLabelText("Find a customer"), "A");
    await user.click(screen.getByRole("button", { name: "Search" }));

    expect(fetchQueue).toHaveBeenCalledTimes(1);
    expect(fetchQueue).toHaveBeenLastCalledWith(FIRST_PAGE);
  });

  it("says nothing waits when the queue is empty, and that nothing matches when filtered", async () => {
    fetchQueue.mockResolvedValue(page([]));
    const user = userEvent.setup();
    renderQueue();

    expect(await screen.findByTestId("review-queue-empty")).toHaveTextContent(
      "Nothing waits for review.",
    );
    expect(screen.queryByTestId("review-queue-table")).toBeNull();

    await user.click(screen.getByRole("checkbox", { name: "Overdue only" }));
    await vi.waitFor(() =>
      expect(screen.getByTestId("review-queue-empty")).toHaveTextContent(
        "Nothing waiting for review matches these filters.",
      ),
    );
  });

  it("offers a member who may not decide neither the 'assigned to me' filter nor its count", async () => {
    renderQueue(false);
    await screen.findByTestId("review-queue-table");

    const assignees = within(screen.getByLabelText("Assignee"))
      .getAllByRole("option")
      .map((option) => option.textContent);
    expect(assignees).toEqual(["Anyone", "Unassigned"]);
    expect(screen.queryByTestId("summary-mine")).toBeNull();
  });

  it("names each tab with how many of its items wait, once the counts are known", async () => {
    renderQueue();

    expect(screen.getByRole("tab", { name: "Decisions" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(
      await screen.findByRole("tab", { name: "Decisions (3)" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("tab", { name: "Identity conflicts (5)" }),
    ).not.toHaveAttribute("aria-disabled", "true");
    // The conflicts are not asked for until their tab opens.
    expect(fetchConflicts).not.toHaveBeenCalled();
  });

  it("opens the identity conflicts tab with the conflicts' own counts", async () => {
    const user = userEvent.setup();
    renderQueue();
    await screen.findByTestId("review-queue-table");

    await user.click(
      await screen.findByRole("tab", { name: "Identity conflicts (5)" }),
    );

    expect(await screen.findByTestId("conflict-queue-empty")).toHaveTextContent(
      "No identity conflict waits for review.",
    );
    const summary = screen.getByTestId("review-summary");
    expect(within(summary).getByTestId("summary-open")).toHaveTextContent("5");
    expect(within(summary).getByTestId("summary-unassigned")).toHaveTextContent(
      "4",
    );
    expect(within(summary).getByTestId("summary-mine")).toHaveTextContent("0");
    expect(within(summary).getByTestId("summary-overdue")).toHaveTextContent(
      "2",
    );
    // The decisions tab's table is gone with its panel.
    expect(screen.queryByTestId("review-queue-table")).toBeNull();
    expect(fetchConflicts).toHaveBeenCalledWith({
      assignee: "any",
      overdue: null,
      q: null,
      limit: 50,
    });
  });

  it("opens on the identity conflicts tab when the page asks for it", async () => {
    renderQueue(true, "conflicts");

    expect(
      await screen.findByTestId("conflict-queue-empty"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("tab", { name: /^Identity conflicts/ }),
    ).toHaveAttribute("aria-selected", "true");
    expect(fetchQueue).not.toHaveBeenCalled();
  });
});

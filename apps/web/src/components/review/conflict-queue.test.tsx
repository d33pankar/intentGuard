import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  ASHA,
  ASHA_K,
  candidate,
  conflict,
  conflictAssignment,
  conflictItem,
  queuePage,
} from "@/test/conflicts";

const HOUR = 3_600_000;

const fetchConflicts = vi.fn();
const assign = vi.fn();
const unassign = vi.fn();
// The real key helpers stay: the queue is cached under the keys the invalidation reaches.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    reviewsQueueConflictsInfiniteOptions: (
      options: Parameters<
        typeof actual.reviewsQueueConflictsInfiniteQueryKey
      >[0],
    ) => ({
      queryKey: actual.reviewsQueueConflictsInfiniteQueryKey(options),
      queryFn: () => fetchConflicts(options?.query),
    }),
    reviewsAssignMutation: () => ({
      mutationFn: (options: unknown) => assign(options),
    }),
    reviewsUnassignMutation: () => ({
      mutationFn: (options: unknown) => unassign(options),
    }),
  };
});

import { ConflictQueue } from "./conflict-queue";

/** Asha's phone with Asha K's email: unassigned, due in 44 hours. */
const FRESH = conflictItem();
/** Another pair, overdue and taken by another reviewer; submitted with an email only. */
const LATE = conflictItem({
  conflict: conflict({
    id: "f2",
    submitted: { email: "ravi@example.com" },
    candidate_mids: ["MID-000011", "MID-000012"],
    candidates: [
      candidate({ mid: "MID-000011", full_name: "Ravi" }),
      candidate({ mid: "MID-000012" }),
    ],
  }),
  due_at: new Date(Date.now() - HOUR).toISOString(),
  overdue: true,
  assignment: conflictAssignment("m-2", "reviewer@lab.test"),
});

const FIRST_PAGE = { assignee: "any", overdue: null, q: null, limit: 50 };

function renderQueue(canDecide = true) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  render(
    <QueryClientProvider client={client}>
      <ConflictQueue canDecide={canDecide} membershipId="m-1" />
    </QueryClientProvider>,
  );
}

/** The cells of each body row, by column header. */
async function rowsByColumn() {
  const table = await screen.findByTestId("conflict-queue-table");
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

describe("ConflictQueue", () => {
  beforeEach(() => {
    fetchConflicts.mockReset();
    assign.mockReset();
    unassign.mockReset();
    fetchConflicts.mockResolvedValue(queuePage([FRESH, LATE]));
  });

  it("lists each conflict's submitted phone and email, candidates, age, SLA and assignee, oldest first as the API gives them", async () => {
    renderQueue();
    const [fresh, late] = await rowsByColumn();

    expect(fresh.Submitted).toHaveTextContent("+91 98765 43210");
    expect(fresh.Submitted).toHaveTextContent("asha.k@example.com");
    expect(fresh.Candidates).toHaveTextContent(`${ASHA.mid} Asha`);
    expect(fresh.Candidates).toHaveTextContent(`${ASHA_K.mid} Asha K`);
    expect(fresh.Waiting).toHaveTextContent("3 h");
    expect(within(fresh.SLA).getByTestId("sla-badge")).toHaveTextContent(
      "Due in 44 h",
    );
    expect(fresh.Assignee).toHaveTextContent("Unassigned");

    expect(late.Submitted).toHaveTextContent("ravi@example.com");
    // A candidate without a name: a dash.
    expect(late.Candidates).toHaveTextContent("MID-000012 —");
    expect(within(late.SLA).getByTestId("sla-badge")).toHaveAttribute(
      "data-state",
      "overdue",
    );
    expect(late.Assignee).toHaveTextContent("Assigned to reviewer@lab.test");
    expect(fetchConflicts).toHaveBeenCalledWith(FIRST_PAGE);
  });

  it("opens each conflict's page, and each candidate's", async () => {
    renderQueue();
    const [fresh] = await rowsByColumn();
    const row = fresh.Submitted.closest("tr") as HTMLElement;

    expect(within(row).getByRole("link", { name: "Open" })).toHaveAttribute(
      "href",
      "/review/conflicts/f1",
    );
    expect(within(row).getByRole("link", { name: ASHA_K.mid })).toHaveAttribute(
      "href",
      `/customers/${ASHA_K.mid}`,
    );
  });

  it("asks the API for what each filter narrows the conflicts to", async () => {
    const user = userEvent.setup();
    renderQueue();
    await screen.findByTestId("conflict-queue-table");

    await user.selectOptions(screen.getByLabelText("Assignee"), "unassigned");
    await vi.waitFor(() =>
      expect(fetchConflicts).toHaveBeenLastCalledWith({
        ...FIRST_PAGE,
        assignee: "unassigned",
      }),
    );

    await user.click(screen.getByRole("checkbox", { name: "Overdue only" }));
    await vi.waitFor(() =>
      expect(fetchConflicts).toHaveBeenLastCalledWith({
        ...FIRST_PAGE,
        assignee: "unassigned",
        overdue: true,
      }),
    );

    // The search matches a candidate's MID or name; a shorter one is ignored.
    await user.type(
      screen.getByLabelText("Find a customer"),
      " MID-000008 {Enter}",
    );
    await vi.waitFor(() =>
      expect(fetchConflicts).toHaveBeenLastCalledWith({
        assignee: "unassigned",
        overdue: true,
        q: "MID-000008",
        limit: 50,
      }),
    );
  });

  it("says nothing waits when the queue is empty, and that nothing matches when filtered", async () => {
    fetchConflicts.mockResolvedValue(queuePage([]));
    const user = userEvent.setup();
    renderQueue();

    expect(await screen.findByTestId("conflict-queue-empty")).toHaveTextContent(
      "No identity conflict waits for review.",
    );
    expect(screen.queryByTestId("conflict-queue-table")).toBeNull();

    await user.click(screen.getByRole("checkbox", { name: "Overdue only" }));
    await vi.waitFor(() =>
      expect(screen.getByTestId("conflict-queue-empty")).toHaveTextContent(
        "No identity conflict waiting for review matches these filters.",
      ),
    );
  });

  it("assigns a conflict to the member who takes it, as a conflict, and reads the queue again", async () => {
    assign.mockResolvedValue({
      success: true,
      data: conflictAssignment("m-1", "me@lab.test"),
    });
    const user = userEvent.setup();
    renderQueue();
    const [fresh] = await rowsByColumn();

    fetchConflicts.mockResolvedValue(
      queuePage([
        conflictItem({ assignment: conflictAssignment("m-1", "me@lab.test") }),
        LATE,
      ]),
    );
    await user.click(
      within(fresh.Assignee).getByRole("button", { name: "Assign to me" }),
    );

    expect(assign).toHaveBeenCalledWith(
      expect.objectContaining({
        body: { subject_kind: "conflict", conflict_id: "f1" },
      }),
    );
    // The queue is stale after the assignment: the row says who holds it now.
    await vi.waitFor(async () => {
      const [mine] = await rowsByColumn();
      expect(mine.Assignee).toHaveTextContent("Assigned to you");
    });
  });

  it("lets a member take a conflict another holds, or let it go", async () => {
    unassign.mockResolvedValue(undefined);
    const user = userEvent.setup();
    renderQueue();
    const [, late] = await rowsByColumn();

    expect(
      within(late.Assignee).getByRole("button", { name: "Assign to me" }),
    ).toBeEnabled();
    await user.click(
      within(late.Assignee).getByRole("button", { name: "Unassign" }),
    );

    expect(unassign).toHaveBeenCalledWith(
      expect.objectContaining({ path: { assignment_id: "as-m-2" } }),
    );
  });

  it("offers a member who may not decide neither the controls nor the 'assigned to me' filter", async () => {
    renderQueue(false);
    const [fresh, late] = await rowsByColumn();

    expect(within(fresh.Assignee).queryByRole("button")).toBeNull();
    expect(late.Assignee).toHaveTextContent("Assigned to reviewer@lab.test");
    expect(within(late.Assignee).queryByRole("button")).toBeNull();
    const assignees = within(screen.getByLabelText("Assignee"))
      .getAllByRole("option")
      .map((option) => option.textContent);
    expect(assignees).toEqual(["Anyone", "Unassigned"]);
  });
});

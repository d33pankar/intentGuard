import type {
  ConflictOut,
  ConflictQueueItemOut,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { formatDate } from "@/lib/format";
import {
  ASHA,
  ASHA_K,
  conflict,
  conflictAssignment,
  conflictItem,
  queuePage,
  sameCustomer,
} from "@/test/conflicts";
import { statusRow } from "@/test/status";

const api = vi.hoisted(() => ({
  fetchConflict: vi.fn(),
  fetchQueue: vi.fn(),
  fetchStatuses: vi.fn(),
  create: vi.fn(),
  merge: vi.fn(),
  assign: vi.fn(),
  unassign: vi.fn(),
}));
// The real key helpers stay: what the page reads is cached under the keys
// the invalidation reaches.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    identityConflictsGetOptions: (
      options: Parameters<typeof actual.identityConflictsGetQueryKey>[0],
    ) => ({
      queryKey: actual.identityConflictsGetQueryKey(options),
      queryFn: () => api.fetchConflict(options.path),
    }),
    reviewsQueueConflictsOptions: (
      options: Parameters<typeof actual.reviewsQueueConflictsQueryKey>[0],
    ) => ({
      queryKey: actual.reviewsQueueConflictsQueryKey(options),
      queryFn: () => api.fetchQueue(options?.query),
    }),
    customerStatusListOptions: (
      options: Parameters<typeof actual.customerStatusListQueryKey>[0],
    ) => ({
      queryKey: actual.customerStatusListQueryKey(options),
      queryFn: () => api.fetchStatuses(options?.query),
    }),
    reviewsCreateMutation: () => ({
      mutationFn: (options: unknown) => api.create(options),
    }),
    customersMergeMutation: () => ({
      mutationFn: (options: unknown) => api.merge(options),
    }),
    reviewsAssignMutation: () => ({
      mutationFn: (options: unknown) => api.assign(options),
    }),
    reviewsUnassignMutation: () => ({
      mutationFn: (options: unknown) => api.unassign(options),
    }),
  };
});

import { CONFLICT_LOOKUP_LIMIT, ConflictDetail } from "./conflict-detail";

function ok<T>(data: T) {
  return { success: true, data };
}

/** The conflict's queue item, as the lookup by its first candidate finds it among others. */
function lookup(...items: ConflictQueueItemOut[]) {
  const other = conflictItem({ conflict: conflict({ id: "f9" }) });
  return queuePage([other, ...items]);
}

function renderDetail({ canDecide = true, canMerge = false } = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  render(
    <QueryClientProvider client={client}>
      <ConflictDetail
        conflictId="f1"
        membershipId="m-1"
        canDecide={canDecide}
        canMerge={canMerge}
      />
    </QueryClientProvider>,
  );
  return client;
}

/** The candidate card for `mid`. */
async function candidateCard(mid: string): Promise<HTMLElement> {
  const cards = await screen.findAllByTestId("conflict-candidate");
  return cards.find((card) => card.dataset.mid === mid) as HTMLElement;
}

describe("ConflictDetail", () => {
  beforeEach(() => {
    for (const mock of Object.values(api)) {
      mock.mockReset();
    }
    api.fetchConflict.mockResolvedValue(ok(conflict()));
    api.fetchQueue.mockResolvedValue(lookup(conflictItem()));
    api.fetchStatuses.mockResolvedValue(ok({ items: [], next_cursor: null }));
  });

  it("says when and where the conflict was recorded, and where it stands in the queue", async () => {
    renderDetail();

    expect(await screen.findByTestId("conflict-title")).toHaveTextContent(
      "Identity conflict",
    );
    expect(screen.getByTestId("conflict-status")).toHaveTextContent("Open");
    expect(
      screen.getByText(
        `Recorded ${formatDate("2026-11-01T09:00:00Z")} from a call upload`,
      ),
    ).toBeInTheDocument();
    const standing = await screen.findByTestId("conflict-queue-status");
    expect(within(standing).getByTestId("sla-badge")).toHaveTextContent(
      "Due in 44 h",
    );
    expect(within(standing).getByTestId("waiting-badge")).toHaveTextContent(
      "3 h",
    );
    expect(within(standing).getByTestId("review-assignment")).toHaveTextContent(
      "Unassigned",
    );
    // The queue has no item endpoint: the page reads a candidate's conflicts and picks its own.
    expect(api.fetchQueue).toHaveBeenCalledWith({
      q: ASHA.mid,
      limit: CONFLICT_LOOKUP_LIMIT,
    });
    expect(screen.getByRole("link", { name: "Review" })).toHaveAttribute(
      "href",
      "/review?tab=conflicts",
    );
  });

  it("assigns the conflict to the member who takes it", async () => {
    api.assign.mockResolvedValue(ok(conflictAssignment("m-1", "me@lab.test")));
    const user = userEvent.setup();
    renderDetail();
    const assignment = within(
      await screen.findByTestId("conflict-queue-status"),
    ).getByTestId("review-assignment");

    api.fetchQueue.mockResolvedValue(
      lookup(
        conflictItem({ assignment: conflictAssignment("m-1", "me@lab.test") }),
      ),
    );
    await user.click(
      within(assignment).getByRole("button", { name: "Assign to me" }),
    );

    expect(api.assign).toHaveBeenCalledWith(
      expect.objectContaining({
        body: { subject_kind: "conflict", conflict_id: "f1" },
      }),
    );
    await vi.waitFor(() =>
      expect(assignment).toHaveTextContent("Assigned to you"),
    );
  });

  it("shows what was submitted beside each candidate's identifiers and campaign statuses", async () => {
    api.fetchStatuses.mockImplementation(async (query: { customer: string }) =>
      ok({
        items:
          query.customer === ASHA.mid
            ? [statusRow({ id: "s1", status: "interested" })]
            : [],
        next_cursor: null,
      }),
    );
    renderDetail();

    const submitted = await screen.findByTestId("conflict-submitted");
    expect(within(submitted).getByTestId("submitted-phone")).toHaveTextContent(
      "+91 98765 43210",
    );
    expect(within(submitted).getByTestId("submitted-email")).toHaveTextContent(
      "asha.k@example.com",
    );
    expect(
      within(submitted).getByTestId("submitted-full_name"),
    ).toHaveTextContent("Asha Kumar");

    const asha = await candidateCard(ASHA.mid);
    expect(within(asha).getByRole("link", { name: ASHA.mid })).toHaveAttribute(
      "href",
      `/customers/${ASHA.mid}`,
    );
    expect(asha).toHaveTextContent("Asha");
    expect(within(asha).getByTestId("candidate-identifiers")).toHaveTextContent(
      "phone+91 98765 43210",
    );
    const statuses = await within(asha).findByTestId("candidate-statuses");
    expect(statuses).toHaveTextContent("Gold Card · Default");
    expect(within(statuses).getByTestId("status-pill")).toHaveTextContent(
      "Interested",
    );
    expect(statuses).toHaveTextContent("No attempts");

    const ashaK = await candidateCard(ASHA_K.mid);
    expect(
      within(ashaK).getByTestId("candidate-identifiers"),
    ).toHaveTextContent("emailasha.k@example.com");
    expect(
      await within(ashaK).findByText("No campaign history yet."),
    ).toBeVisible();
    // Each candidate's statuses over its merge group, asked for by its MID.
    expect(api.fetchStatuses).toHaveBeenCalledWith({ customer: ASHA.mid });
    expect(api.fetchStatuses).toHaveBeenCalledWith({ customer: ASHA_K.mid });
  });

  it("offers the verdict form to a member who may decide", async () => {
    renderDetail();

    expect(await screen.findByTestId("conflict-form")).toBeInTheDocument();
    expect(
      screen.getByRole("radio", { name: "Same customer" }),
    ).toBeInTheDocument();
  });

  it("tells a member who may not decide who records verdicts", async () => {
    renderDetail({ canDecide: false });

    expect(
      await screen.findByText("Owners, admins and reviewers record verdicts."),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("conflict-form")).toBeNull();
    // The queue standing still shows, without the controls.
    const standing = await screen.findByTestId("conflict-queue-status");
    expect(within(standing).queryByRole("button")).toBeNull();
  });

  it("shows the verdict once recorded: the page reads the conflict again", async () => {
    api.create.mockResolvedValue(ok({ id: "r1" }));
    const user = userEvent.setup();
    renderDetail();
    await screen.findByTestId("conflict-form");

    api.fetchConflict.mockResolvedValue(
      ok(sameCustomer({ resolution: "", resolved_at: "2026-11-01T10:00:00Z" })),
    );
    await user.click(screen.getByRole("radio", { name: "Same customer" }));
    await user.selectOptions(screen.getByLabelText("Survivor"), ASHA.mid);
    await user.click(screen.getByRole("button", { name: "Record verdict" }));

    const resolution = await screen.findByTestId("conflict-resolution");
    expect(
      within(resolution).getByTestId("conflict-verdict"),
    ).toHaveTextContent("Same customer");
    expect(screen.queryByTestId("conflict-form")).toBeNull();
    expect(screen.getByTestId("conflict-status")).toHaveTextContent("Resolved");
    // A resolved conflict has left the queue: no standing to show.
    expect(screen.queryByTestId("conflict-queue-status")).toBeNull();
  });

  it("reloads the conflict after someone else resolved it first", async () => {
    api.create.mockRejectedValue({
      success: false,
      error: {
        code: "conflict_already_resolved",
        title: "Conflict",
        detail: "The conflict is already resolved",
      },
    });
    const user = userEvent.setup();
    renderDetail();
    await screen.findByTestId("conflict-form");

    await user.click(screen.getByRole("radio", { name: "Not actionable" }));
    await user.click(screen.getByRole("button", { name: "Record verdict" }));
    const notice = await screen.findByTestId("conflict-resolved-notice");

    api.fetchConflict.mockResolvedValue(
      ok(
        conflict({
          status: "resolved",
          verdict: "different_customers",
          resolved_at: "2026-11-01T10:00:00Z",
        }),
      ),
    );
    await user.click(within(notice).getByRole("button", { name: "Reload" }));

    expect(await screen.findByTestId("conflict-verdict")).toHaveTextContent(
      "Different customers",
    );
  });

  describe("resolved as the same customer", () => {
    beforeEach(() => {
      api.fetchConflict.mockResolvedValue(ok(sameCustomer()));
    });

    it("shows the verdict, the survivor, when and the reviewer's note", async () => {
      renderDetail();

      const resolution = await screen.findByTestId("conflict-resolution");
      expect(
        within(resolution).getByTestId("conflict-verdict"),
      ).toHaveTextContent("Same customer");
      expect(
        within(within(resolution).getByTestId("conflict-survivor")).getByRole(
          "link",
          { name: ASHA.mid },
        ),
      ).toHaveAttribute("href", `/customers/${ASHA.mid}`);
      expect(resolution).toHaveTextContent(formatDate("2026-11-01T10:00:00Z"));
      expect(
        within(resolution).getByTestId("conflict-resolution-note"),
      ).toHaveTextContent("Same person: a new email.");
      expect(
        within(await candidateCard(ASHA.mid)).getByText("Survivor"),
      ).toBeVisible();
      // Nothing waits: the queue is not read.
      expect(api.fetchQueue).not.toHaveBeenCalled();
    });

    it("offers no merge to a member who may not merge, and says who does", async () => {
      renderDetail({ canMerge: false });

      expect(await screen.findByTestId("merge-pending")).toHaveTextContent(
        `Owners and admins merge ${ASHA_K.mid} into ${ASHA.mid}.`,
      );
      expect(screen.queryByRole("button", { name: /^Merge/ })).toBeNull();
    });

    it("merges the other candidate into the survivor through the dialog, then says it is merged", async () => {
      api.merge.mockResolvedValue(ok({ mid: ASHA.mid }));
      const user = userEvent.setup();
      renderDetail({ canMerge: true });

      await user.click(
        await screen.findByRole("button", {
          name: `Merge ${ASHA_K.mid} into ${ASHA.mid}`,
        }),
      );
      const dialog = await screen.findByTestId("merge-dialog");
      api.fetchConflict.mockResolvedValue(
        ok(
          sameCustomer({
            candidates: [ASHA, { ...ASHA_K, merged_into_mid: ASHA.mid }],
          }),
        ),
      );
      await user.click(within(dialog).getByRole("button", { name: "Merge" }));

      const done = await screen.findByTestId("merge-done");
      expect(done).toHaveTextContent(
        `Merged: ${ASHA_K.mid} now shows under ${ASHA.mid}.`,
      );
      expect(
        within(done).getByRole("link", { name: ASHA_K.mid }),
      ).toHaveAttribute("href", `/customers/${ASHA_K.mid}`);
      expect(
        within(done).getByRole("link", { name: ASHA.mid }),
      ).toHaveAttribute("href", `/customers/${ASHA.mid}`);
      expect(api.merge).toHaveBeenCalledWith(
        expect.objectContaining({
          path: { mid: ASHA.mid },
          body: { merged_mid: ASHA_K.mid, conflict_id: "f1", note: "" },
        }),
      );
      // The conflict, read again, shows the merged candidate under the survivor.
      expect(
        await within(await candidateCard(ASHA_K.mid)).findByTestId(
          "candidate-merged",
        ),
      ).toHaveTextContent(`Merged into ${ASHA.mid}`);
    });

    it("says the merge is done when the other candidate already resolves to the survivor", async () => {
      api.fetchConflict.mockResolvedValue(
        ok(
          sameCustomer({
            candidates: [ASHA, { ...ASHA_K, merged_into_mid: ASHA.mid }],
          }),
        ),
      );
      renderDetail({ canMerge: true });

      expect(await screen.findByTestId("merge-done")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /^Merge/ })).toBeNull();
    });

    it("offers no merge the API would refuse: the other was merged elsewhere", async () => {
      api.fetchConflict.mockResolvedValue(
        ok(
          sameCustomer({
            candidates: [ASHA, { ...ASHA_K, merged_into_mid: "MID-000009" }],
          }),
        ),
      );
      renderDetail({ canMerge: true });

      expect(await screen.findByTestId("merge-elsewhere")).toHaveTextContent(
        `${ASHA_K.mid} was merged into MID-000009 instead.`,
      );
      expect(screen.queryByRole("button", { name: /^Merge/ })).toBeNull();
    });

    it("offers no merge the API would refuse: the survivor was merged since, and merges stay one hop deep", async () => {
      api.fetchConflict.mockResolvedValue(
        ok(
          sameCustomer({
            candidates: [{ ...ASHA, merged_into_mid: "MID-000009" }, ASHA_K],
          }),
        ),
      );
      renderDetail({ canMerge: true });

      expect(await screen.findByTestId("merge-blocked")).toHaveTextContent(
        `${ASHA.mid} was itself merged into MID-000009 since, so ${ASHA_K.mid} cannot be merged into it.`,
      );
      expect(screen.queryByRole("button", { name: /^Merge/ })).toBeNull();
    });
  });

  it.each([
    ["different_customers", "Different customers"],
    ["not_actionable", "Not actionable"],
  ])("offers no merge after a %s verdict", async (verdict, label) => {
    api.fetchConflict.mockResolvedValue(
      ok<ConflictOut>(
        conflict({
          status: "resolved",
          verdict,
          resolved_at: "2026-11-01T10:00:00Z",
        }),
      ),
    );
    renderDetail({ canMerge: true });

    expect(await screen.findByTestId("conflict-verdict")).toHaveTextContent(
      label,
    );
    expect(screen.queryByTestId("conflict-survivor")).toBeNull();
    expect(screen.queryByRole("button", { name: /^Merge/ })).toBeNull();
    expect(screen.queryByTestId("merge-pending")).toBeNull();
  });

  it("shows the API's problem when the conflict cannot be read", async () => {
    api.fetchConflict.mockRejectedValue({
      success: false,
      error: {
        code: "not_found",
        title: "Not found",
        detail: "No such conflict",
      },
    });
    renderDetail();

    expect(await screen.findByText("No such conflict")).toBeInTheDocument();
    expect(screen.queryByTestId("conflict-item")).toBeNull();
  });
});

import {
  annotationItemsListInfiniteQueryKey,
  annotationTasksListInfiniteQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  adjudication,
  annotation,
  caseItemDetail,
  caseTask,
  itemDetail,
  refused,
  task,
} from "@/test/datasets";

const api = vi.hoisted(() => ({
  fetchTask: vi.fn(),
  fetchItem: vi.fn(),
  settle: vi.fn(),
}));
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    annotationTasksGetOptions: (
      options: Parameters<typeof actual.annotationTasksGetQueryKey>[0],
    ) => ({
      queryKey: actual.annotationTasksGetQueryKey(options),
      queryFn: () => api.fetchTask(options.path),
    }),
    annotationItemsGetOptions: (
      options: Parameters<typeof actual.annotationItemsGetQueryKey>[0],
    ) => ({
      queryKey: actual.annotationItemsGetQueryKey(options),
      queryFn: () => api.fetchItem(options.path),
    }),
    adjudicationsCreateMutation: () => ({
      mutationFn: (options: unknown) => api.settle(options),
    }),
  };
});

import { AdjudicationPanel } from "./adjudication-panel";

const READINGS = [
  annotation({
    id: "a1",
    label: "INTERESTED",
    scenario: "not_now",
    note: "Keen, later.",
  }),
  annotation({
    id: "a2",
    label: "DISENGAGED",
    scenario: "polite_deflection",
    annotator_display: "reviewer@lab.test",
    annotator_role: "reviewer",
  }),
];
const DISPUTED = itemDetail({
  state: "disputed",
  annotation_count: 2,
  annotations: READINGS,
});

function renderPanel(canManage = true) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  render(
    <QueryClientProvider client={client}>
      <AdjudicationPanel taskId="t1" itemId="i1" canManage={canManage} />
    </QueryClientProvider>,
  );
  return client;
}

describe("AdjudicationPanel", () => {
  beforeEach(() => {
    for (const fn of Object.values(api)) {
      fn.mockReset();
    }
    api.fetchTask.mockResolvedValue({ success: true, data: task() });
    api.fetchItem.mockResolvedValue({ success: true, data: DISPUTED });
  });

  it("shows a disputed item's text and both readings side by side", async () => {
    renderPanel();

    expect(await screen.findByTestId("item-title")).toHaveTextContent("Item 1");
    expect(screen.getByTestId("item-state")).toHaveTextContent("Disputed");
    expect(screen.getByTestId("annotation-text")).toHaveTextContent(
      "Maybe after the festival.",
    );
    const [first, second] = within(
      screen.getByTestId("readings"),
    ).getAllByTestId("reading");
    expect(first).toHaveTextContent("First reading");
    expect(within(first).getByTestId("reading-label")).toHaveTextContent(
      "Interested",
    );
    expect(first).toHaveTextContent("Not now");
    expect(first).toHaveTextContent("Keen, later.");
    expect(first).toHaveTextContent("owner@lab.test (owner)");
    expect(second).toHaveTextContent("Second reading");
    expect(within(second).getByTestId("reading-label")).toHaveTextContent(
      "Disengaged",
    );
    expect(second).toHaveTextContent("reviewer@lab.test (reviewer)");
    expect(api.fetchItem).toHaveBeenCalledWith({
      task_id: "t1",
      item_id: "i1",
    });
  });

  it("records the final label, then shows the item settled", async () => {
    api.settle.mockResolvedValue({ success: true, data: adjudication() });
    const user = userEvent.setup();
    renderPanel();
    const form = await screen.findByTestId("adjudication-form");
    api.fetchItem.mockResolvedValue({
      success: true,
      data: {
        ...DISPUTED,
        state: "adjudicated",
        adjudication: adjudication(),
      },
    });

    await user.keyboard("2");
    await user.selectOptions(
      within(form).getByLabelText("Scenario (optional)"),
      "not_now",
    );
    await user.click(
      within(form).getByRole("button", { name: "Record final label" }),
    );

    const result = await screen.findByTestId("adjudication-result");
    expect(within(result).getByTestId("reading-label")).toHaveTextContent(
      "Uncertain",
    );
    expect(api.settle).toHaveBeenCalledWith({
      path: { task_id: "t1", item_id: "i1" },
      body: { label: "UNCERTAIN", scenario: "not_now", style: "", note: "" },
    });
    expect(screen.queryByTestId("adjudication-form")).toBeNull();
    expect(screen.getByTestId("item-state")).toHaveTextContent("Adjudicated");
    // The form the keyboard was on went: focus moves to the outcome.
    expect(within(result).getByText("Final label")).toHaveFocus();
  });

  it("leaves focus alone when the page opens on a settled item", async () => {
    api.fetchItem.mockResolvedValue({
      success: true,
      data: { ...DISPUTED, state: "adjudicated", adjudication: adjudication() },
    });
    renderPanel();

    const result = await screen.findByTestId("adjudication-result");
    expect(within(result).getByText("Final label")).not.toHaveFocus();
  });

  it("says when someone else settled the item first, and reads it again", async () => {
    api.settle.mockRejectedValue(refused("not_disputed", "Not disputed"));
    const user = userEvent.setup();
    const client = renderPanel();
    // The disputed list the task's page shows, and the tasks list's progress.
    const stale = [
      annotationItemsListInfiniteQueryKey({
        path: { task_id: "t1" },
        query: { state: "disputed", limit: 50 },
      }),
      annotationTasksListInfiniteQueryKey({ query: { limit: 50 } }),
    ];
    for (const key of stale) {
      client.setQueryData(key, { pages: [], pageParams: [] });
    }
    const form = await screen.findByTestId("adjudication-form");

    await user.keyboard("1");
    await user.click(
      within(form).getByRole("button", { name: "Record final label" }),
    );

    // The form goes with the dispute; the page keeps the reason.
    expect(await screen.findByTestId("adjudication-notice")).toHaveTextContent(
      "someone settled it first",
    );
    await vi.waitFor(() => expect(api.fetchItem).toHaveBeenCalledTimes(2));
    for (const key of stale) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
  });

  it("marks a field the API names, and says anything else under the button", async () => {
    api.settle.mockRejectedValueOnce(
      refused("validation_error", "The reading is incomplete", [
        { field: "style", message: "One of plain, terse, verbose" },
      ]),
    );
    const user = userEvent.setup();
    renderPanel();
    const form = await screen.findByTestId("adjudication-form");

    await user.keyboard("3");
    await user.click(
      within(form).getByRole("button", { name: "Record final label" }),
    );
    const style = within(form).getByLabelText("Style (optional)");
    expect(
      await within(
        style.closest('[data-slot="field"]') as HTMLElement,
      ).findByRole("alert"),
    ).toHaveTextContent("One of plain, terse, verbose");

    api.settle.mockRejectedValueOnce(refused("rate_limited", "Slow down"));
    await user.click(
      within(form).getByRole("button", { name: "Record final label" }),
    );
    expect(
      await within(form).findByTestId("adjudication-form-notice"),
    ).toHaveTextContent("Slow down");
    expect(api.fetchItem).toHaveBeenCalledTimes(1);
  });

  it("has nothing to settle on an agreed item", async () => {
    api.fetchItem.mockResolvedValue({
      success: true,
      data: itemDetail({
        state: "agreed",
        annotation_count: 2,
        annotations: [READINGS[0], { ...READINGS[1], label: "INTERESTED" }],
      }),
    });
    renderPanel();

    expect(await screen.findByTestId("adjudication-state")).toHaveTextContent(
      "Both readings gave the same label",
    );
    expect(screen.queryByTestId("adjudication-form")).toBeNull();
  });

  it("says nobody has read an item without readings", async () => {
    api.fetchItem.mockResolvedValue({
      success: true,
      data: itemDetail({ annotation_count: 0 }),
    });
    renderPanel();

    expect(await screen.findByTestId("adjudication-state")).toHaveTextContent(
      "Nobody has read this item yet.",
    );
    expect(screen.queryByTestId("readings")).toBeNull();
  });

  it("keeps an item's labels hidden until it has two, showing only the viewer's own", async () => {
    api.fetchItem.mockResolvedValue({
      success: true,
      data: itemDetail({ annotation_count: 1, mine: READINGS[0] }),
    });
    renderPanel();

    expect(await screen.findByTestId("adjudication-state")).toHaveTextContent(
      "waits for its second reading",
    );
    const readings = screen.getAllByTestId("reading");
    expect(readings).toHaveLength(1);
    expect(readings[0]).toHaveTextContent("Your reading");
  });

  it("reads nothing for a member who does not manage research", () => {
    renderPanel(false);

    expect(screen.getByTestId("adjudication-denied")).toBeInTheDocument();
    expect(api.fetchItem).not.toHaveBeenCalled();
    expect(api.fetchTask).not.toHaveBeenCalled();
  });
  describe("a case item (slice 4.9)", () => {
    it("shows a disputed case's texts in time order, both readings and the case rule above the final label", async () => {
      api.fetchTask.mockResolvedValue({ success: true, data: caseTask() });
      api.fetchItem.mockResolvedValue({
        success: true,
        data: caseItemDetail({
          state: "disputed",
          annotation_count: 2,
          annotations: [
            annotation({
              id: "a1",
              label: "INTERESTED",
              scenario: "one_commits",
            }),
            annotation({
              id: "a2",
              label: "UNCERTAIN",
              scenario: "commit_and_refuse",
              annotator_display: "reviewer@lab.test",
              annotator_role: "reviewer",
            }),
          ],
        }),
      });
      renderPanel();

      expect(await screen.findByTestId("item-title")).toHaveTextContent(
        "Case, October 2026",
      );
      const card = screen.getByTestId("annotation-case-card");
      expect(
        within(card)
          .getAllByTestId("case-text")
          .map((t) => t.getAttribute("data-channel")),
      ).toEqual(["call", "email", "form"]);
      expect(within(card).getByTestId("transcript-purged")).toBeVisible();
      expect(
        screen.getAllByTestId("reading").map((r) => r.textContent),
      ).toEqual([
        expect.stringContaining("One commits"),
        expect.stringContaining("Commits and refuses"),
      ]);
      expect(screen.getByTestId("case-rule-note")).toBeVisible();
      const form = screen.getByTestId("adjudication-form");
      expect(
        within(within(form).getByLabelText("Scenario (optional)")).getByRole(
          "option",
          { name: "Opt-out on one channel" },
        ),
      ).toBeInTheDocument();
    });

    it("settles a disputed case with the texts it showed, and says when the case changed meanwhile", async () => {
      api.fetchTask.mockResolvedValue({ success: true, data: caseTask() });
      api.fetchItem.mockResolvedValue({
        success: true,
        data: caseItemDetail({
          state: "disputed",
          annotation_count: 2,
          annotations: READINGS,
        }),
      });
      api.settle.mockRejectedValueOnce(refused("case_changed", "Changed"));
      const user = userEvent.setup();
      renderPanel();
      const form = await screen.findByTestId("adjudication-form");

      await user.click(within(form).getByRole("radio", { name: "Uncertain" }));
      await user.click(
        within(form).getByRole("button", { name: "Record final label" }),
      );

      expect(
        await screen.findByTestId("adjudication-notice"),
      ).toHaveTextContent("This case changed while you read it");
      expect(api.settle.mock.calls[0][0].body.texts_digest).toBe(
        "d".repeat(64),
      );
      // The item is read again: the page shows the case as it is now.
      await vi.waitFor(() => expect(api.fetchItem).toHaveBeenCalledTimes(2));
    });

    it("tells the case's adder that another person labels it", async () => {
      api.fetchTask.mockResolvedValue({ success: true, data: caseTask() });
      api.fetchItem.mockResolvedValue({
        success: true,
        data: caseItemDetail({ added_by_you: true }),
      });
      renderPanel();

      expect(await screen.findByTestId("adjudication-state")).toHaveTextContent(
        "You added this case, so another person labels it.",
      );
    });

    it("shows no label of an open case before its second reading", async () => {
      api.fetchTask.mockResolvedValue({ success: true, data: caseTask() });
      api.fetchItem.mockResolvedValue({
        success: true,
        data: caseItemDetail({ annotation_count: 1 }),
      });
      renderPanel();

      expect(await screen.findByTestId("adjudication-state")).toHaveTextContent(
        "waits for its second reading",
      );
      expect(screen.queryByTestId("reading")).toBeNull();
      expect(screen.queryByTestId("adjudication-form")).toBeNull();
      expect(screen.queryByText(/Interested|Disengaged/)).toBeNull();
    });
  });
});

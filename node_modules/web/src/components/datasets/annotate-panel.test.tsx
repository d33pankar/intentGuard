import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  annotatedText,
  annotation,
  caseItemDetail,
  caseOf,
  caseTask,
  itemDetail,
  progressOf,
  refused,
  task,
} from "@/test/datasets";

const api = vi.hoisted(() => ({
  fetchTask: vi.fn(),
  fetchNext: vi.fn(),
  create: vi.fn(),
}));
// The page reads the task and the next item, and writes annotations: nothing
// else is mocked, so a read of anything more (the communication, the model's
// assessment, another person's reading) would fail the test.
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
    annotationItemsNextOptions: (
      options: Parameters<typeof actual.annotationItemsNextQueryKey>[0],
    ) => ({
      queryKey: actual.annotationItemsNextQueryKey(options),
      queryFn: () => api.fetchNext(options.path),
    }),
    annotationsCreateMutation: () => ({
      mutationFn: (options: unknown) => api.create(options),
    }),
  };
});

import { AnnotatePanel } from "./annotate-panel";

const FIRST = itemDetail();
const SECOND = itemDetail({
  id: "i2",
  position: 2,
  communication: annotatedText({
    text: "Agent: Shall I send the details?\nCustomer: Yes, post them today.",
  }),
});

function renderPanel(canAnnotate = true) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  render(
    <QueryClientProvider client={client}>
      <AnnotatePanel taskId="t1" canAnnotate={canAnnotate} />
    </QueryClientProvider>,
  );
  return client;
}

describe("AnnotatePanel", () => {
  beforeEach(() => {
    for (const fn of Object.values(api)) {
      fn.mockReset();
    }
    api.fetchTask.mockResolvedValue({ success: true, data: task() });
    api.fetchNext.mockResolvedValue({ success: true, data: FIRST });
  });

  it("shows the next item's text, the task's instructions and the form", async () => {
    renderPanel();

    const card = await screen.findByTestId("annotation-text-card");
    expect(within(card).getByTestId("annotation-text")).toHaveTextContent(
      "Customer: Maybe after the festival.",
    );
    expect(
      await within(card).findByTestId("annotation-position"),
    ).toHaveTextContent("Item 1 of 4");
    expect(card).toHaveTextContent("Call");
    expect(
      await screen.findByTestId("annotate-instructions"),
    ).toHaveTextContent("Label the customer's interest in the offer.");
    expect(screen.getByTestId("annotate-form")).toBeInTheDocument();
    expect(api.fetchNext).toHaveBeenCalledWith({ task_id: "t1" });
  });

  it("is blind: nothing but the text, and no way to the communication's page", async () => {
    renderPanel();

    const card = await screen.findByTestId("annotation-text-card");
    expect(within(card).queryByRole("link")).toBeNull();
    // The only links lead back up: the datasets and the task.
    const hrefs = screen
      .getAllByRole("link")
      .map((link) => link.getAttribute("href"));
    expect(hrefs).toEqual(["/datasets", "/datasets/tasks/t1"]);
    expect(screen.queryByText(/score|assessment|model said/i)).toBeNull();
  });

  it("saves the reading, then shows the next item with a blank form", async () => {
    api.create.mockResolvedValue({ success: true, data: annotation() });
    const user = userEvent.setup();
    renderPanel();
    await screen.findByTestId("annotate-form");
    api.fetchNext.mockResolvedValue({ success: true, data: SECOND });

    await user.keyboard("1");
    await user.click(screen.getByRole("button", { name: "Save and next" }));

    expect(
      await screen.findByText("Customer: Yes, post them today.", {
        exact: false,
      }),
    ).toBeInTheDocument();
    expect(screen.getByTestId("annotate-notice")).toHaveTextContent(
      "Saved item 1.",
    );
    expect(api.create).toHaveBeenCalledWith(
      expect.objectContaining({ path: { task_id: "t1", item_id: "i1" } }),
    );
    expect(screen.getByRole("radio", { name: "Interested" })).toHaveAttribute(
      "aria-checked",
      "false",
    );
    // The saved item's form went with it: focus moves to the next item's labels.
    expect(screen.getByRole("group", { name: "Label" })).toHaveFocus();
    expect(
      screen.getByRole("button", { name: "Save and next" }),
    ).not.toBeDisabled();
  });

  it("leaves focus alone on the first item, until the annotator has saved one", async () => {
    renderPanel();

    await screen.findByTestId("annotate-form");
    expect(screen.getByRole("group", { name: "Label" })).not.toHaveFocus();
  });

  it("moves focus to the notice that nothing is left after the last item", async () => {
    api.create.mockResolvedValue({ success: true, data: annotation() });
    const user = userEvent.setup();
    renderPanel();
    await screen.findByTestId("annotate-form");
    api.fetchNext.mockResolvedValue({});

    await user.keyboard("3");
    await user.click(screen.getByRole("button", { name: "Save and next" }));

    expect(await screen.findByTestId("annotate-done")).toHaveFocus();
  });

  it("offers to read the next item again when the first read failed", async () => {
    api.fetchNext.mockRejectedValueOnce({
      success: false,
      error: {
        code: "rate_limited",
        title: "Too many requests",
        detail: "Slow down",
      },
    });
    const user = userEvent.setup();
    renderPanel();

    const failed = await screen.findByTestId("annotate-error");
    expect(failed).toHaveTextContent("Slow down");
    await user.click(within(failed).getByRole("button", { name: "Try again" }));

    expect(await screen.findByTestId("annotate-form")).toBeInTheDocument();
    expect(api.fetchNext).toHaveBeenCalledTimes(2);
  });

  it("moves on to the next item when two people read this one first", async () => {
    api.create.mockRejectedValue(refused("item_complete", "Complete"));
    const user = userEvent.setup();
    renderPanel();
    await screen.findByTestId("annotate-form");
    api.fetchNext.mockResolvedValue({ success: true, data: SECOND });

    await user.keyboard("2");
    await user.click(screen.getByRole("button", { name: "Save and next" }));

    expect(await screen.findByTestId("annotate-notice")).toHaveTextContent(
      /two people read that item before you/i,
    );
    expect(
      await screen.findByText("Customer: Yes, post them today.", {
        exact: false,
      }),
    ).toBeInTheDocument();
  });

  it("says nothing is left when the API answers 204, with the way back to the task", async () => {
    // The generated client reads an empty 204 as `{}`.
    api.fetchNext.mockResolvedValue({});
    renderPanel();

    const done = await screen.findByTestId("annotate-done");
    expect(done).toHaveTextContent("Nothing left for you.");
    expect(
      within(done).getByRole("link", { name: "Back to the task" }),
    ).toHaveAttribute("href", "/datasets/tasks/t1");
    expect(screen.queryByTestId("annotate-form")).toBeNull();
  });

  it("says a closed task takes no more readings", async () => {
    api.fetchTask.mockResolvedValue({
      success: true,
      data: task({
        status: "closed",
        closed_at: "2026-11-21T15:00:00Z",
        progress: progressOf({ agreed: 4 }),
      }),
    });
    api.fetchNext.mockResolvedValue({});
    renderPanel();

    expect(await screen.findByTestId("annotate-done")).toHaveTextContent(
      "The task is closed",
    );
  });

  describe("a case item (slice 4.9)", () => {
    beforeEach(() => {
      api.fetchTask.mockResolvedValue({ success: true, data: caseTask() });
      api.fetchNext.mockResolvedValue({
        success: true,
        data: caseItemDetail(),
      });
    });

    it("shows the window's texts in time order, each with its channel and time, and the case rule", async () => {
      renderPanel();

      const card = await screen.findByTestId("annotation-case-card");
      expect(
        await within(card).findByTestId("annotation-position"),
      ).toHaveTextContent("Case, one of 2");
      expect(within(card).getByTestId("case-window")).toHaveTextContent(
        "October 2026",
      );
      const texts = within(card).getAllByTestId("case-text");
      expect(texts.map((t) => t.getAttribute("data-channel"))).toEqual([
        "call",
        "email",
        "form",
      ]);
      expect(
        within(card)
          .getAllByTestId("case-text-time")
          .map((t) => t.textContent),
      ).toEqual([
        "3 Oct 2026, 10:00 UTC",
        "9 Oct 2026, 08:15 UTC",
        "20 Oct 2026, 17:45 UTC",
      ]);
      expect(within(texts[0]).getByTestId("case-text-words")).toHaveTextContent(
        "call me Tuesday at 3",
      );
      // The purged email says so, and shows no words.
      expect(
        within(texts[1]).getByTestId("transcript-purged"),
      ).toHaveTextContent("Text removed by retention.");
      expect(within(texts[1]).queryByTestId("case-text-words")).toBeNull();
      expect(within(texts[2]).getByTestId("case-text-masked")).toBeVisible();
      // One label for the case, under the case rule in plain words.
      const rule = screen.getByTestId("case-rule-note");
      expect(rule).toHaveTextContent("Label the case, not each text");
      expect(rule).toHaveTextContent(/opt-out anywhere .* Disengaged/i);
      expect(rule).toHaveTextContent(
        /commitment beside a closed door .* Uncertain/i,
      );
      expect(screen.getAllByRole("radiogroup")).toHaveLength(1);
    });

    it("is blind: no id, score, model label or other person's label in the page", async () => {
      renderPanel();

      const card = await screen.findByTestId("annotation-case-card");
      await within(card).findByText(/Case, one of 2/);
      expect(within(card).queryByRole("link")).toBeNull();
      const hrefs = screen
        .getAllByRole("link")
        .map((link) => link.getAttribute("href"));
      expect(hrefs).toEqual(["/datasets", "/datasets/tasks/t1"]);
      const page = document.body.textContent ?? "";
      expect(page).not.toMatch(/score|assessment|model said|confidence/i);
      expect(page).not.toMatch(
        /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i,
      );
      expect(page).not.toContain("ci1");
      expect(page).not.toMatch(/added by|owner@lab\.test/i);
      expect(page).not.toMatch(/MID-\d/);
      expect(screen.queryByTestId("reading")).toBeNull();
    });

    it("offers the multichannel scenarios and saves one label for the case", async () => {
      api.create.mockResolvedValue({ success: true, data: annotation() });
      const user = userEvent.setup();
      renderPanel();
      await screen.findByTestId("annotate-form");

      const scenario = screen.getByLabelText("Scenario (optional)");
      expect(
        within(scenario)
          .getAllByRole("option")
          .map((o) => o.getAttribute("value")),
      ).toEqual([
        "",
        "all_warm",
        "one_commits",
        "all_closed",
        "polite_then_refusal",
        "opt_out_one_channel",
        "all_vague",
        "commit_and_refuse",
        "thin_mixed",
      ]);
      // Not set until chosen, and no style: the reading is of the case.
      expect(scenario).toHaveValue("");
      expect(screen.queryByLabelText("Style (optional)")).toBeNull();
      await user.selectOptions(scenario, "one_commits");
      // The keys pick a label only outside a field: the select has focus.
      await user.click(screen.getByRole("radio", { name: "Interested" }));
      api.fetchNext.mockResolvedValue({});
      await user.click(screen.getByRole("button", { name: "Save and next" }));

      expect(await screen.findByTestId("annotate-done")).toBeVisible();
      expect(api.create).toHaveBeenCalledWith({
        path: { task_id: "t1", item_id: "ci1" },
        body: {
          label: "INTERESTED",
          scenario: "one_commits",
          style: "",
          note: "",
          // The texts as they were read: a case that moved since is refused.
          texts_digest: "d".repeat(64),
        },
      });
    });

    it("says the reader added this case, so another person labels it, and moves on", async () => {
      api.create.mockRejectedValueOnce(
        refused("adder_not_blind", "You added this case"),
      );
      const user = userEvent.setup();
      renderPanel();
      await screen.findByTestId("annotate-form");
      api.fetchNext.mockResolvedValue({});

      await user.keyboard("2");
      await user.click(screen.getByRole("button", { name: "Save and next" }));

      expect(await screen.findByTestId("annotate-notice")).toHaveTextContent(
        "You added this case from its decision, so another person labels it.",
      );
      expect(await screen.findByTestId("annotate-done")).toBeVisible();
    });

    it("says the case changed while it was read, and shows its new texts with a blank form", async () => {
      api.create.mockRejectedValueOnce(refused("case_changed", "Changed"));
      const user = userEvent.setup();
      renderPanel();
      await screen.findByTestId("annotate-form");
      const grown = caseItemDetail({
        case: caseOf({
          texts_digest: "e".repeat(64),
          texts: [
            ...caseOf().texts,
            annotatedText({
              channel: "email",
              event_time: "2026-10-28T12:00:00Z",
              text: "Please stop contacting me about this card.",
            }),
          ],
        }),
      });
      api.fetchNext.mockResolvedValue({ success: true, data: grown });

      await user.keyboard("1");
      await user.click(screen.getByRole("button", { name: "Save and next" }));

      expect(await screen.findByTestId("annotate-notice")).toHaveTextContent(
        "This case changed while you read it",
      );
      expect(
        await screen.findByText("Please stop contacting me about this card."),
      ).toBeVisible();
      expect(screen.getAllByTestId("case-text")).toHaveLength(4);
      expect(screen.getByRole("radio", { name: "Interested" })).toHaveAttribute(
        "aria-checked",
        "false",
      );
      api.create.mockResolvedValue({ success: true, data: annotation() });
      await user.keyboard("3");
      await user.click(screen.getByRole("button", { name: "Save and next" }));
      await vi.waitFor(() => expect(api.create).toHaveBeenCalledTimes(2));
      expect(api.create.mock.calls[1][0].body.texts_digest).toBe(
        "e".repeat(64),
      );
    });
  });

  it("reads nothing for a member who does not annotate", () => {
    renderPanel(false);

    expect(screen.getByTestId("annotate-denied")).toHaveTextContent(
      "Owners, admins, reviewers and researchers annotate.",
    );
    expect(api.fetchTask).not.toHaveBeenCalled();
    expect(api.fetchNext).not.toHaveBeenCalled();
  });
});

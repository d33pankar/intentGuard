import {
  annotationItemsNextQueryKey,
  annotationTasksAgreementQueryKey,
  annotationTasksGetQueryKey,
  annotationTasksListInfiniteQueryKey,
  auditEventsListQueryKey,
  labeledExamplesListQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { NOTE_WARNING } from "@/lib/reviews";
import { annotation, refused } from "@/test/datasets";

const create = vi.fn();
// The real query-key helpers stay: the cache is seeded with the keys other screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@intentguard/api-client")>()),
  annotationsCreateMutation: () => ({
    mutationFn: (options: unknown) => create(options),
  }),
}));

import { AnnotateForm } from "./annotate-form";

/** The tasks list, which offers the open tasks to annotate. */
const TASKS = annotationTasksListInfiniteQueryKey({ query: { limit: 50 } });

/** What a reading leaves stale: the next item, the task's progress and figures, the examples. */
const STALE = [
  annotationItemsNextQueryKey({ path: { task_id: "t1" } }),
  annotationTasksGetQueryKey({ path: { task_id: "t1" } }),
  annotationTasksAgreementQueryKey({ path: { task_id: "t1" } }),
  labeledExamplesListQueryKey({ query: {} }),
  auditEventsListQueryKey({ query: { limit: 50 } }),
];

function renderForm() {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: 0 } },
  });
  for (const key of STALE) {
    client.setQueryData(key, { data: null });
  }
  const onSaved = vi.fn();
  const onMoveOn = vi.fn();
  render(
    <QueryClientProvider client={client}>
      <AnnotateForm
        taskId="t1"
        itemId="i1"
        onSaved={onSaved}
        onMoveOn={onMoveOn}
      />
    </QueryClientProvider>,
  );
  return { client, onSaved, onMoveOn };
}

function radio(name: string): HTMLElement {
  return screen.getByRole("radio", { name });
}

describe("AnnotateForm", () => {
  beforeEach(() => {
    create.mockReset();
  });

  it("asks for a label before calling the API", async () => {
    const user = userEvent.setup();
    renderForm();

    await user.click(screen.getByRole("button", { name: "Save and next" }));

    expect(await screen.findByText("Choose a label")).toBeInTheDocument();
    expect(create).not.toHaveBeenCalled();
  });

  it("offers the three labels, each with the key that picks it", () => {
    renderForm();

    for (const [name, key] of [
      ["Interested", "1"],
      ["Uncertain", "2"],
      ["Disengaged", "3"],
    ]) {
      expect(radio(name)).toHaveAttribute("aria-keyshortcuts", key);
    }
    expect(screen.getByText(/keys 1, 2 and 3 pick the label/i)).toBeVisible();
    expect(screen.getByText(NOTE_WARNING)).toBeInTheDocument();
  });

  it("picks the label with the keys 1 to 3, and clears the missing label's error", async () => {
    const user = userEvent.setup();
    renderForm();
    await user.click(screen.getByRole("button", { name: "Save and next" }));
    expect(await screen.findByText("Choose a label")).toBeInTheDocument();

    await user.keyboard("2");

    expect(radio("Uncertain")).toHaveAttribute("aria-checked", "true");
    expect(screen.queryByText("Choose a label")).toBeNull();
    await user.keyboard("3");
    expect(radio("Disengaged")).toHaveAttribute("aria-checked", "true");
    expect(radio("Uncertain")).toHaveAttribute("aria-checked", "false");
  });

  it("leaves the keys alone while the annotator types a note or holds a modifier", async () => {
    const user = userEvent.setup();
    renderForm();
    await user.keyboard("1");

    await user.type(screen.getByLabelText("Note (optional)"), "call back 3pm");
    await user.keyboard("{Control>}3{/Control}");

    expect(radio("Interested")).toHaveAttribute("aria-checked", "true");
    expect(screen.getByLabelText("Note (optional)")).toHaveValue(
      "call back 3pm",
    );
  });

  it("records the reading on the item, then marks the next item and the task's figures stale", async () => {
    create.mockResolvedValue({ success: true, data: annotation() });
    const user = userEvent.setup();
    const { client, onSaved } = renderForm();

    await user.click(radio("Disengaged"));
    await user.selectOptions(
      screen.getByLabelText("Scenario (optional)"),
      "polite_deflection",
    );
    await user.selectOptions(
      screen.getByLabelText("Style (optional)"),
      "terse",
    );
    await user.type(
      screen.getByLabelText("Note (optional)"),
      "  Says no without saying it.  ",
    );
    await user.click(screen.getByRole("button", { name: "Save and next" }));

    await vi.waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
    expect(create).toHaveBeenCalledWith({
      path: { task_id: "t1", item_id: "i1" },
      body: {
        label: "DISENGAGED",
        scenario: "polite_deflection",
        style: "terse",
        note: "Says no without saying it.",
      },
    });
    await vi.waitFor(() => {
      for (const key of STALE) {
        expect(client.getQueryState(key)?.isInvalidated).toBe(true);
      }
    });
  });

  it("sends a scenario and a style left as not set as blanks", async () => {
    create.mockResolvedValue({ success: true, data: annotation() });
    const user = userEvent.setup();
    renderForm();

    await user.keyboard("1");
    await user.click(screen.getByRole("button", { name: "Save and next" }));

    await vi.waitFor(() => expect(create).toHaveBeenCalled());
    expect(create.mock.calls[0][0].body).toEqual({
      label: "INTERESTED",
      scenario: "",
      style: "",
      note: "",
    });
  });

  it.each([
    "already_annotated",
    "item_complete",
    "item_unavailable",
    "task_closed",
  ])("moves the annotator on after %s, without an error of its own", async (code) => {
    create.mockRejectedValue(refused(code, "Refused"));
    const user = userEvent.setup();
    const { onMoveOn, onSaved } = renderForm();

    await user.keyboard("1");
    await user.click(screen.getByRole("button", { name: "Save and next" }));

    await vi.waitFor(() => expect(onMoveOn).toHaveBeenCalledTimes(1));
    expect(onMoveOn).toHaveBeenCalledWith(expect.any(String));
    expect(onSaved).not.toHaveBeenCalled();
    expect(screen.getByTestId("annotate-form-notice")).toBeEmptyDOMElement();
  });

  it.each([
    "item_complete",
    "task_closed",
  ])("reads again what the write behind %s left stale, the next item included", async (code) => {
    create.mockRejectedValue(refused(code, "Refused"));
    const user = userEvent.setup();
    const { client, onMoveOn } = renderForm();
    client.setQueryData(TASKS, { pages: [], pageParams: [] });

    await user.keyboard("1");
    await user.click(screen.getByRole("button", { name: "Save and next" }));

    await vi.waitFor(() => expect(onMoveOn).toHaveBeenCalled());
    await vi.waitFor(() => {
      // The tasks list stops offering a closed task to annotate.
      for (const key of [STALE[0], STALE[1], TASKS]) {
        expect(client.getQueryState(key)?.isInvalidated).toBe(true);
      }
    });
  });

  it("marks a field the API names, and says anything else under the button", async () => {
    create.mockRejectedValueOnce(
      refused("validation_error", "The reading is incomplete", [
        {
          field: "scenario",
          message: "One of the benchmark's eight scenarios",
        },
      ]),
    );
    const user = userEvent.setup();
    renderForm();

    await user.keyboard("1");
    await user.click(screen.getByRole("button", { name: "Save and next" }));

    const scenario = screen.getByLabelText("Scenario (optional)");
    expect(
      await within(
        scenario.closest('[data-slot="field"]') as HTMLElement,
      ).findByRole("alert"),
    ).toHaveTextContent("One of the benchmark's eight scenarios");

    create.mockRejectedValueOnce(refused("rate_limited", "Slow down"));
    await user.click(screen.getByRole("button", { name: "Save and next" }));
    expect(await screen.findByText("Slow down")).toBeInTheDocument();
  });
});

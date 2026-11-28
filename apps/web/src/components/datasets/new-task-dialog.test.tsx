import { annotationTasksListInfiniteQueryKey } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Activity, type ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { refused, task } from "@/test/datasets";

const api = vi.hoisted(() => ({
  push: vi.fn(),
  listCampaigns: vi.fn(),
  create: vi.fn(),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: api.push }) }));
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    campaignsListOptions: (
      options: Parameters<typeof actual.campaignsListQueryKey>[0],
    ) => ({
      queryKey: actual.campaignsListQueryKey(options),
      queryFn: () => api.listCampaigns(),
    }),
    annotationTasksCreateMutation: () => ({
      mutationFn: (options: unknown) => api.create(options),
    }),
  };
});

import { NewTaskDialog } from "./new-task-dialog";

const LIST = annotationTasksListInfiniteQueryKey({ query: { limit: 50 } });

function tree(
  client: QueryClient,
  mode: "visible" | "hidden" = "visible",
): ReactNode {
  return (
    <QueryClientProvider client={client}>
      <Activity mode={mode}>
        <NewTaskDialog />
      </Activity>
    </QueryClientProvider>
  );
}

function renderDialog() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  client.setQueryData(LIST, { pages: [], pageParams: [] });
  const view = render(tree(client));
  return { client, view };
}

async function openDialog(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: "New task" }));
  return screen.findByTestId("new-task-dialog");
}

function submit(user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement) {
  return user.click(
    within(dialog).getByRole("button", { name: "Create task" }),
  );
}

/** The Field around a control: where its error sits. */
function fieldOf(control: HTMLElement): HTMLElement {
  return control.closest('[data-slot="field"]') as HTMLElement;
}

describe("NewTaskDialog", () => {
  beforeEach(() => {
    for (const fn of Object.values(api)) {
      fn.mockReset();
    }
    api.listCampaigns.mockResolvedValue({
      success: true,
      data: [
        {
          id: "c1",
          name: "Default",
          product_id: "p1",
          product_name: "Gold Card",
        },
      ],
    });
    api.create.mockResolvedValue({ success: true, data: task({ id: "t7" }) });
  });

  it("starts from a sample of 100, seed 0, in no other task", async () => {
    const user = userEvent.setup();
    renderDialog();

    const dialog = await openDialog(user);

    expect(within(dialog).getByLabelText("Campaign")).toHaveValue("");
    expect(within(dialog).getByLabelText("Channel")).toHaveValue("");
    expect(within(dialog).getByLabelText("Sample size")).toHaveValue("100");
    expect(within(dialog).getByLabelText("Seed")).toHaveValue("0");
    expect(
      within(dialog).getByRole("checkbox", { name: "In no other task" }),
    ).toHaveAttribute("aria-checked", "true");
  });

  it("asks for a name and a sample of 1 to 5,000 before calling the API", async () => {
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    await user.clear(within(dialog).getByLabelText("Sample size"));
    await user.type(within(dialog).getByLabelText("Sample size"), "5001");
    await submit(user, dialog);

    expect(
      await within(fieldOf(within(dialog).getByLabelText("Name"))).findByRole(
        "alert",
      ),
    ).toHaveTextContent("Name the task");
    expect(
      within(fieldOf(within(dialog).getByLabelText("Sample size"))).getByRole(
        "alert",
      ),
    ).toHaveTextContent("A whole number from 1 to 5,000");
    expect(api.create).not.toHaveBeenCalled();
  });

  it("sends the selection, then opens the new task's page", async () => {
    const user = userEvent.setup();
    const { client } = renderDialog();
    const dialog = await openDialog(user);
    await within(dialog).findByRole("option", { name: "Gold Card · Default" });

    await user.type(within(dialog).getByLabelText("Name"), "  November calls ");
    await user.type(
      within(dialog).getByLabelText("Instructions (optional)"),
      "Label the customer's interest.",
    );
    await user.selectOptions(within(dialog).getByLabelText("Campaign"), "c1");
    await user.type(within(dialog).getByLabelText("From"), "2026-11-01");
    await user.type(within(dialog).getByLabelText("To"), "2026-11-21");
    await user.selectOptions(within(dialog).getByLabelText("Channel"), "call");
    await user.click(
      within(dialog).getByRole("checkbox", { name: "In no other task" }),
    );
    await user.clear(within(dialog).getByLabelText("Sample size"));
    await user.type(within(dialog).getByLabelText("Sample size"), "2");
    await user.clear(within(dialog).getByLabelText("Seed"));
    await user.type(within(dialog).getByLabelText("Seed"), "11");
    await submit(user, dialog);

    await vi.waitFor(() =>
      expect(api.push).toHaveBeenCalledWith("/datasets/tasks/t7"),
    );
    // Closed on the way: Next keeps the list's page, which must not come back with it open.
    await vi.waitFor(() =>
      expect(screen.queryByTestId("new-task-dialog")).toBeNull(),
    );
    expect(api.create).toHaveBeenCalledWith({
      body: {
        name: "November calls",
        instructions: "Label the customer's interest.",
        kind: "communication",
        selection: {
          campaign_id: "c1",
          event_from: "2026-11-01T00:00:00.000Z",
          event_to: "2026-11-22T00:00:00.000Z",
          channel: "call",
          not_in_other_task: false,
          sample_size: 2,
          seed: 11,
        },
      },
    });
    expect(client.getQueryState(LIST)?.isInvalidated).toBe(true);
  });

  it("creates a case task empty, with no selection, under the case rule (slice 4.9)", async () => {
    api.create.mockResolvedValue({
      success: true,
      data: task({ id: "t8", kind: "case" }),
    });
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    await user.type(within(dialog).getByLabelText("Name"), "October cases");
    // A bad sample size left in a selection a case task never sends refuses nothing.
    await user.clear(within(dialog).getByLabelText("Sample size"));
    await user.type(within(dialog).getByLabelText("Sample size"), "lots");
    await user.selectOptions(within(dialog).getByLabelText("Items"), "case");
    // The API orders a case task's cases itself: no seed is asked for.
    expect(within(dialog).queryByLabelText("Seed")).toBeNull();
    expect(within(dialog).queryByLabelText("Sample size")).toBeNull();
    expect(within(dialog).queryByLabelText("Campaign")).toBeNull();
    expect(within(dialog).getByTestId("new-task-kind-note")).toHaveTextContent(
      "wts-case-rule-1",
    );
    await submit(user, dialog);

    await vi.waitFor(() =>
      expect(api.push).toHaveBeenCalledWith("/datasets/tasks/t8"),
    );
    expect(api.create).toHaveBeenCalledWith({
      body: {
        name: "October cases",
        instructions: "",
        kind: "case",
        label_rule: "wts-case-rule-1",
      },
    });
  });

  it("leaves what is not narrowed out of the selection", async () => {
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    await user.type(within(dialog).getByLabelText("Name"), "Everything");
    await submit(user, dialog);

    await vi.waitFor(() => expect(api.create).toHaveBeenCalled());
    expect(api.create.mock.calls[0][0].body.selection).toEqual({
      campaign_id: null,
      event_from: null,
      event_to: null,
      channel: null,
      not_in_other_task: true,
      sample_size: 100,
      seed: 0,
    });
  });

  it("says when nothing matches the selection", async () => {
    api.create.mockRejectedValue(
      refused("task_empty", "No communication with text matches the selection"),
    );
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    await user.type(within(dialog).getByLabelText("Name"), "Nothing");
    await submit(user, dialog);

    expect(
      await within(dialog).findByTestId("new-task-notice"),
    ).toHaveTextContent("No communication with text matches this selection.");
    expect(api.push).not.toHaveBeenCalled();
  });

  it("marks a selection's field the API names", async () => {
    api.create.mockRejectedValue(
      refused("validation_error", "The task is incomplete", [
        {
          field: "selection.event_to",
          message: "The period must end after it starts",
        },
      ]),
    );
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    await user.type(within(dialog).getByLabelText("Name"), "Backwards");
    await submit(user, dialog);

    expect(
      await within(fieldOf(within(dialog).getByLabelText("To"))).findByRole(
        "alert",
      ),
    ).toHaveTextContent("The period must end after it starts");
  });

  it("is closed when the page comes back after Activity hid it with the dialog open", async () => {
    const user = userEvent.setup();
    const { client, view } = renderDialog();
    await openDialog(user);

    view.rerender(tree(client, "hidden"));
    view.rerender(tree(client, "visible"));

    await vi.waitFor(() =>
      expect(screen.queryByTestId("new-task-dialog")).toBeNull(),
    );
    expect(
      screen.getByRole("button", { name: "New task" }),
    ).toBeInTheDocument();
  });
});

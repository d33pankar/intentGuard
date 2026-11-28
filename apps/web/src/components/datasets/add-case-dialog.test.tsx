import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { caseItem, caseTask, refused, task } from "@/test/datasets";

const api = vi.hoisted(() => ({
  listTasks: vi.fn(),
  addCase: vi.fn(),
}));
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    annotationTasksListOptions: (
      options: Parameters<typeof actual.annotationTasksListQueryKey>[0],
    ) => ({
      queryKey: actual.annotationTasksListQueryKey(options),
      queryFn: () => api.listTasks(options?.query),
    }),
    annotationItemsCreateMutation: () => ({
      mutationFn: (options: unknown) => api.addCase(options),
    }),
  };
});

import { caseOfDecision } from "@/lib/datasets/cases";
import { AddCaseDialog } from "./add-case-dialog";

const REQUEST = {
  kind: "case" as const,
  customer_id: "cust-1",
  campaign_id: "camp-1",
  window_id: "2026-10",
  window_end: null,
};

const OPEN_CASES = caseTask();
const SECOND = caseTask({ id: "t-case-2", name: "November cases" });

function renderDialog() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  render(
    <QueryClientProvider client={client}>
      <AddCaseDialog request={REQUEST} windowLabel="October 2026" />
    </QueryClientProvider>,
  );
  return client;
}

async function openDialog(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: "Add to a case task" }));
  return screen.findByTestId("add-case-dialog");
}

describe("AddCaseDialog", () => {
  beforeEach(() => {
    for (const fn of Object.values(api)) {
      fn.mockReset();
    }
    api.listTasks.mockResolvedValue({
      success: true,
      data: {
        // A communication task is open too: it takes no cases.
        items: [OPEN_CASES, task({ id: "t-calls" }), SECOND],
        next_cursor: null,
      },
    });
  });

  it("offers the open case tasks only, and adds the decision's case to the chosen one", async () => {
    api.addCase.mockResolvedValue({
      success: true,
      data: caseItem({ task_id: "t-case-2", id: "ci9" }),
    });
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    expect(dialog).toHaveTextContent("October 2026");
    const select = await within(dialog).findByLabelText("Case task");
    expect(
      within(select)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["October cases (2 cases)", "November cases (2 cases)"]);
    expect(api.listTasks).toHaveBeenCalledWith({ status: "open", limit: 200 });
    await user.selectOptions(select, "t-case-2");
    await user.click(
      within(dialog).getByRole("button", { name: "Add the case" }),
    );

    const added = await within(dialog).findByTestId("add-case-added");
    expect(added).toHaveTextContent("Added to November cases");
    expect(
      within(added).getByRole("link", { name: "November cases" }),
    ).toHaveAttribute("href", "/datasets/tasks/t-case-2");
    expect(
      within(added).getByRole("link", { name: "Open the case" }),
    ).toHaveAttribute("href", "/datasets/tasks/t-case-2/items/ci9");
    expect(api.addCase).toHaveBeenCalledWith({
      path: { task_id: "t-case-2" },
      body: REQUEST,
    });
    // The tasks' sizes moved: the list on screen is read again.
    await vi.waitFor(() => expect(api.listTasks).toHaveBeenCalledTimes(2));
  });

  it("adds a rolling decision's case by the decision's window end", async () => {
    api.addCase.mockResolvedValue({ success: true, data: caseItem() });
    const user = userEvent.setup();
    const rolling = caseOfDecision({
      customer: {
        id: "cust-2",
        mid: "MID-000002",
        full_name: "Ravi",
        merged_into_mid: null,
      },
      campaign_id: "camp-r",
      window_id: "rolling_30d",
      window_end: "2026-11-15T09:00:00Z",
    });
    if (!rolling) {
      throw new Error("a rolling decision names a case");
    }
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
    });
    render(
      <QueryClientProvider client={client}>
        <AddCaseDialog
          request={rolling}
          windowLabel="30 days to 15 Nov 2026, 09:00 UTC"
        />
      </QueryClientProvider>,
    );
    const dialog = await openDialog(user);

    expect(dialog).toHaveTextContent(
      "You have seen this decision, so you will not label this case; another person will.",
    );
    await within(dialog).findByLabelText("Case task");
    await user.click(
      within(dialog).getByRole("button", { name: "Add the case" }),
    );

    await vi.waitFor(() => expect(api.addCase).toHaveBeenCalled());
    expect(api.addCase).toHaveBeenCalledWith({
      path: { task_id: "t-case" },
      body: {
        kind: "case",
        customer_id: "cust-2",
        campaign_id: "camp-r",
        window_id: "rolling_30d",
        window_end: "2026-11-15T09:00:00Z",
      },
    });
  });

  it("says no case task is open, with the way to make one", async () => {
    api.listTasks.mockResolvedValue({
      success: true,
      data: { items: [task({ id: "t-calls" })], next_cursor: null },
    });
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    expect(
      await within(dialog).findByTestId("add-case-no-task"),
    ).toHaveTextContent("No case task is open.");
    expect(
      within(dialog).getByRole("button", { name: "Add the case" }),
    ).toBeDisabled();
  });

  it.each([
    ["case_not_windowed", 422, /decides per communication/],
    ["case_empty", 422, /holds no communication/],
    ["case_too_large", 409, /more than 50 communications/],
    ["item_unavailable", 409, /removed by retention/],
    ["case_in_task", 409, /already holds this case/],
    ["task_full", 409, /as many cases as a task may/],
    ["task_closed", 409, /was closed/],
    ["task_kind_mismatch", 422, /annotates single communications/],
  ])("says why a case is refused (%s, %i), and adds nothing", async (code, _status, words) => {
    api.addCase.mockRejectedValue(refused(code, `Refused: ${code}`));
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    await within(dialog).findByLabelText("Case task");
    await user.click(
      within(dialog).getByRole("button", { name: "Add the case" }),
    );

    expect(
      await within(dialog).findByTestId("add-case-refused"),
    ).toHaveTextContent(words);
    expect(within(dialog).queryByTestId("add-case-added")).toBeNull();
    // The form stays, to choose another task.
    expect(within(dialog).getByLabelText("Case task")).toBeVisible();
  });

  it("reads the open tasks again when the chosen one closed meanwhile", async () => {
    api.addCase.mockRejectedValue(refused("task_closed", "Closed"));
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);
    await within(dialog).findByLabelText("Case task");
    expect(api.listTasks).toHaveBeenCalledTimes(1);

    await user.click(
      within(dialog).getByRole("button", { name: "Add the case" }),
    );

    await within(dialog).findByTestId("add-case-refused");
    await vi.waitFor(() => expect(api.listTasks).toHaveBeenCalledTimes(2));
  });
});

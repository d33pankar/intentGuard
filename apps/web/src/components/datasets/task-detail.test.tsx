import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { agreementOf, disputedItem, progressOf, task } from "@/test/datasets";

const api = vi.hoisted(() => ({
  fetchTask: vi.fn(),
  fetchAgreement: vi.fn(),
  fetchItems: vi.fn(),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  const empty = { success: true, data: { items: [], next_cursor: null } };
  return {
    ...actual,
    annotationTasksGetOptions: (
      options: Parameters<typeof actual.annotationTasksGetQueryKey>[0],
    ) => ({
      queryKey: actual.annotationTasksGetQueryKey(options),
      queryFn: () => api.fetchTask(options.path),
    }),
    annotationTasksAgreementOptions: (
      options: Parameters<typeof actual.annotationTasksAgreementQueryKey>[0],
    ) => ({
      queryKey: actual.annotationTasksAgreementQueryKey(options),
      queryFn: () => api.fetchAgreement(options.path),
    }),
    annotationItemsListInfiniteOptions: (
      options: Parameters<typeof actual.annotationItemsListQueryKey>[0],
    ) => ({
      queryKey: actual.annotationItemsListInfiniteQueryKey(options),
      queryFn: () => api.fetchItems(options.query),
    }),
    // The summary's campaign names and the version dialog's choices.
    campaignsListOptions: () => ({
      queryKey: [{ _id: "campaignsList" }],
      queryFn: async () => ({ success: true, data: [] }),
    }),
    datasetsListOptions: () => ({
      queryKey: [{ _id: "datasetsList" }],
      queryFn: async () => empty,
    }),
    annotationTasksListOptions: () => ({
      queryKey: [{ _id: "annotationTasksList" }],
      queryFn: async () => empty,
    }),
  };
});

import { TaskDetail } from "./task-detail";

/** Four items: one waits, one agreed, one disputed, one settled. */
const UNDER_WAY = task({
  progress: progressOf({ open: 1, agreed: 1, disputed: 1, adjudicated: 1 }),
  raw_agreement: { value: 1 / 3, n: 3 },
});

function renderDetail({
  canAnnotate = true,
  canManage = true,
}: {
  canAnnotate?: boolean;
  canManage?: boolean;
} = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <TaskDetail taskId="t1" canAnnotate={canAnnotate} canManage={canManage} />
    </QueryClientProvider>,
  );
}

describe("TaskDetail", () => {
  beforeEach(() => {
    for (const fn of Object.values(api)) {
      fn.mockReset();
    }
    api.fetchTask.mockResolvedValue({ success: true, data: UNDER_WAY });
    api.fetchAgreement.mockResolvedValue({
      success: true,
      data: agreementOf(),
    });
    api.fetchItems.mockResolvedValue({
      success: true,
      data: { items: [disputedItem()], next_cursor: null },
    });
  });

  it("shows an open task's progress by state, its selection and the way to annotate", async () => {
    renderDetail();

    expect(await screen.findByTestId("task-title")).toHaveTextContent(
      "November calls",
    );
    expect(screen.getByTestId("task-status")).toHaveTextContent("Open");
    expect(screen.getByTestId("progress-open")).toHaveTextContent("1");
    expect(screen.getByTestId("progress-disputed")).toHaveTextContent("1");
    expect(screen.getByTestId("progress-unavailable")).toHaveTextContent("0");
    expect(screen.getByTestId("read-progress-text")).toHaveTextContent(
      "3 of 4 read twice",
    );
    expect(screen.getByTestId("task-sample")).toHaveTextContent(
      "4 drawn of 9 matching; asked for 4, seed 0",
    );
    expect(screen.getByRole("link", { name: "Annotate" })).toHaveAttribute(
      "href",
      "/datasets/tasks/t1/annotate",
    );
  });

  it("gives research managers the agreement, the disputed items and the close", async () => {
    renderDetail();

    expect(await screen.findByTestId("agreement-raw-value")).toHaveTextContent(
      "50%",
    );
    const row = await screen.findByTestId("disputed-item-row");
    expect(row).toHaveTextContent("Interested");
    expect(row).toHaveTextContent("Disengaged");
    expect(
      within(row).getByRole("link", { name: "Adjudicate item 2" }),
    ).toHaveAttribute("href", "/datasets/tasks/t1/items/i2");
    expect(api.fetchItems).toHaveBeenCalledWith({
      state: "disputed",
      limit: 50,
    });
    expect(screen.getByRole("button", { name: "Close task" })).toBeEnabled();
    // A version is cut from a closed task only.
    expect(
      screen.queryByRole("button", { name: "Create dataset version" }),
    ).toBeNull();
  });

  it("shows an annotator who does not manage research the progress only", async () => {
    renderDetail({ canManage: false });

    expect(await screen.findByTestId("task-progress")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Annotate" })).toBeInTheDocument();
    expect(screen.queryByTestId("agreement-card")).toBeNull();
    expect(screen.queryByTestId("disputed-items")).toBeNull();
    expect(screen.queryByRole("button", { name: "Close task" })).toBeNull();
    expect(api.fetchAgreement).not.toHaveBeenCalled();
    expect(api.fetchItems).not.toHaveBeenCalled();
  });

  it("offers a closed task's version, and neither annotation nor closing", async () => {
    api.fetchTask.mockResolvedValue({
      success: true,
      data: task({
        status: "closed",
        closed_at: "2026-11-21T15:00:00Z",
        progress: progressOf({ agreed: 3, adjudicated: 1 }),
      }),
    });
    renderDetail();

    expect(await screen.findByTestId("task-status")).toHaveTextContent(
      "Closed",
    );
    expect(
      screen.getByRole("button", { name: "Create dataset version" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Close task" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Annotate" })).toBeNull();
  });

  it("reads nothing for a member who does not annotate", () => {
    renderDetail({ canAnnotate: false, canManage: false });

    expect(screen.getByTestId("task-denied")).toBeInTheDocument();
    expect(api.fetchTask).not.toHaveBeenCalled();
  });

  it("says the task was not found as the API words it", async () => {
    api.fetchTask.mockRejectedValue({
      success: false,
      error: {
        code: "not_found",
        title: "Not found",
        detail: "Annotation task not found",
      },
    });
    renderDetail();

    expect(
      await screen.findByText("Annotation task not found"),
    ).toBeInTheDocument();
  });
});

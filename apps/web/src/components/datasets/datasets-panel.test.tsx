import type { AnnotationTaskOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { dataset, progressOf, task, versionDetail } from "@/test/datasets";

const api = vi.hoisted(() => ({
  listTasks: vi.fn(),
  listDatasets: vi.fn(),
  listVersions: vi.fn(),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    annotationTasksListInfiniteOptions: (
      options: Parameters<typeof actual.annotationTasksListQueryKey>[0],
    ) => ({
      queryKey: actual.annotationTasksListInfiniteQueryKey(options),
      queryFn: ({ pageParam }: { pageParam: unknown }) =>
        api.listTasks(options?.query, pageParam),
    }),
    datasetsListOptions: (
      options: Parameters<typeof actual.datasetsListQueryKey>[0],
    ) => ({
      queryKey: actual.datasetsListQueryKey(options),
      queryFn: () => api.listDatasets(options?.query),
    }),
    datasetVersionsListOptions: (
      options: Parameters<typeof actual.datasetVersionsListQueryKey>[0],
    ) => ({
      queryKey: actual.datasetVersionsListQueryKey(options),
      queryFn: () => api.listVersions(options.path, options.query),
    }),
  };
});

import { DatasetsPanel } from "./datasets-panel";

const UNDER_WAY = task({
  progress: progressOf({ open: 2, agreed: 1, disputed: 1 }),
  raw_agreement: { value: 0.5, n: 2 },
});
const FRESH = task({ id: "t2", name: "December calls" });
const CLOSED = task({
  id: "t3",
  name: "October calls",
  status: "closed",
  closed_at: "2026-11-01T00:00:00Z",
  progress: progressOf({ agreed: 2 }),
  raw_agreement: { value: 1, n: 2 },
});

function page(items: AnnotationTaskOut[]) {
  return { success: true, data: { items, next_cursor: null } };
}

function renderPanel({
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
      <DatasetsPanel canAnnotate={canAnnotate} canManage={canManage} />
    </QueryClientProvider>,
  );
}

describe("DatasetsPanel", () => {
  beforeEach(() => {
    for (const fn of Object.values(api)) {
      fn.mockReset();
    }
    api.listTasks.mockResolvedValue(page([UNDER_WAY, FRESH, CLOSED]));
    api.listDatasets.mockResolvedValue({
      success: true,
      data: {
        items: [
          dataset(),
          dataset({ id: "ds0", name: "wts-synthetic", is_project: true }),
        ],
        next_cursor: null,
      },
    });
    api.listVersions.mockImplementation(
      async (path: { dataset_id: string }) => ({
        success: true,
        data: {
          items: path.dataset_id === "ds1" ? [versionDetail()] : [],
          next_cursor: null,
        },
      }),
    );
  });

  it("lists the tasks with their status, progress and raw agreement", async () => {
    renderPanel();

    const rows = await screen.findAllByTestId("task-row");
    expect(rows).toHaveLength(3);
    const [underWay, fresh, closed] = rows;
    expect(
      within(underWay).getByRole("link", { name: "November calls" }),
    ).toHaveAttribute("href", "/datasets/tasks/t1");
    expect(underWay).toHaveTextContent("2 of 4 read twice");
    expect(within(underWay).getByTestId("task-agreement")).toHaveTextContent(
      "50%n = 2",
    );
    // No item read twice yet: no agreement to speak of.
    expect(within(fresh).getByTestId("task-agreement")).toHaveTextContent(
      "not definedn = 0",
    );
    expect(within(closed).getByTestId("task-status")).toHaveTextContent(
      "Closed",
    );
    expect(api.listTasks).toHaveBeenCalledWith(
      { status: null, limit: 50 },
      { query: {} },
    );
  });

  it("offers the open tasks to annotate, and not the closed ones", async () => {
    renderPanel();

    const [underWay, , closed] = await screen.findAllByTestId("task-row");
    // Each row's link names its task: a list of "Annotate" links is no use read aloud.
    expect(
      within(underWay).getByRole("link", { name: "Annotate November calls" }),
    ).toHaveAttribute("href", "/datasets/tasks/t1/annotate");
    expect(
      within(closed).queryByRole("link", { name: /^Annotate/ }),
    ).toBeNull();
  });

  it("narrows the tasks by status", async () => {
    const user = userEvent.setup();
    renderPanel();
    await screen.findAllByTestId("task-row");

    await user.selectOptions(screen.getByLabelText("Status"), "closed");

    await vi.waitFor(() =>
      expect(api.listTasks).toHaveBeenLastCalledWith(
        { status: "closed", limit: 50 },
        { query: {} },
      ),
    );
  });

  it("loads the next page of tasks from the cursor", async () => {
    api.listTasks.mockImplementation(async (_query, pageParam) =>
      pageParam === "c2"
        ? page([task({ id: "t9", name: "Older calls" })])
        : { success: true, data: { items: [UNDER_WAY], next_cursor: "c2" } },
    );
    const user = userEvent.setup();
    renderPanel();
    expect(await screen.findAllByTestId("task-row")).toHaveLength(1);

    await user.click(screen.getByRole("button", { name: "Load more" }));

    const rows = await screen.findAllByTestId("task-row");
    expect(rows).toHaveLength(2);
    expect(rows[1]).toHaveTextContent("Older calls");
    expect(api.listTasks).toHaveBeenLastCalledWith(
      { status: null, limit: 50 },
      "c2",
    );
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("gives research managers a new task and the datasets with their versions", async () => {
    renderPanel();

    expect(
      await screen.findByRole("button", { name: "New task" }),
    ).toBeInTheDocument();
    const [own, project] = await screen.findAllByTestId("dataset-entry");
    expect(within(own).getByTestId("dataset-name")).toHaveTextContent(
      "intent-calls",
    );
    expect(project).toHaveTextContent("Project");
    // A dataset's versions are read when it is opened, never for the whole list.
    expect(api.listVersions).not.toHaveBeenCalled();

    const user = userEvent.setup();
    const show = within(own).getByRole("button", {
      name: "Show versions of intent-calls",
    });
    await user.click(show);

    expect(
      await within(own).findByRole("link", {
        name: "intent-calls v1 · 2 items",
      }),
    ).toHaveAttribute("href", "/datasets/versions/v1");
    expect(show).toHaveAttribute("aria-expanded", "true");
    expect(api.listVersions).toHaveBeenCalledTimes(1);
    expect(api.listVersions).toHaveBeenCalledWith(
      { dataset_id: "ds1" },
      { limit: 20 },
    );

    await user.click(
      within(project).getByRole("button", {
        name: "Show versions of wts-synthetic",
      }),
    );
    expect(await within(project).findByText("No versions yet.")).toBeVisible();
  });

  it("shows an annotator who does not manage research the tasks only", async () => {
    renderPanel({ canManage: false });

    expect(await screen.findAllByTestId("task-row")).toHaveLength(3);
    expect(screen.queryByRole("button", { name: "New task" })).toBeNull();
    expect(screen.queryByTestId("datasets-card")).toBeNull();
    expect(api.listDatasets).not.toHaveBeenCalled();
  });

  it("reads nothing for a member who does not annotate", () => {
    renderPanel({ canAnnotate: false, canManage: false });

    expect(screen.getByTestId("datasets-denied")).toBeInTheDocument();
    expect(api.listTasks).not.toHaveBeenCalled();
  });

  it("says when there is no task yet", async () => {
    api.listTasks.mockResolvedValue(page([]));
    renderPanel();

    expect(await screen.findByTestId("tasks-empty")).toHaveTextContent(
      "No annotation tasks yet.",
    );
  });
});

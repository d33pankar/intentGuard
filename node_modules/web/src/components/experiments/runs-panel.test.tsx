import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { dataset } from "@/test/datasets";
import { listedRun, notRunDetail, runPage } from "@/test/experiments";
import { modelVersion } from "@/test/models";

const api = vi.hoisted(() => ({
  runs: vi.fn(),
  run: vi.fn(),
  models: vi.fn(),
  datasets: vi.fn(),
}));
// Real query keys, answers from the mocks.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  type Opt<T extends (...args: never[]) => unknown> = Parameters<T>[0];
  return {
    ...actual,
    experimentRunsListInfiniteOptions: (
      o: Opt<typeof actual.experimentRunsListInfiniteOptions>,
    ) => ({
      ...actual.experimentRunsListInfiniteOptions(o),
      queryFn: ({ pageParam }: { pageParam: unknown }) =>
        api.runs(o?.query, pageParam),
    }),
    experimentRunsGetOptions: (
      o: Opt<typeof actual.experimentRunsGetOptions>,
    ) => ({
      ...actual.experimentRunsGetOptions(o),
      queryFn: () => api.run(o.path.run_id),
    }),
    modelsListOptions: (o?: Opt<typeof actual.modelsListOptions>) => ({
      ...actual.modelsListOptions(o),
      queryFn: () => api.models(),
    }),
    datasetsListOptions: (o?: Opt<typeof actual.datasetsListOptions>) => ({
      ...actual.datasetsListOptions(o),
      queryFn: () => api.datasets(),
    }),
  };
});

import { RunsPanel } from "./runs-panel";

const PARITY_VAL = listedRun({ id: "r1" });
const PARITY_TEST = listedRun({
  id: "r2",
  split: "test",
  purpose: "final",
  accuracy: 0.652,
});
const CALLS = listedRun({
  id: "r3",
  name: "h1-tfidf-calls",
  kind: "train",
  model_name: "wts-tfidf-calls",
  model_version: "v0",
  registered_model: null,
  data_version: {
    id: "dv2",
    dataset_name: "wts-calls",
    version: 0,
    content_sha256: "d".repeat(64),
    provisional: true,
  },
});
const REFUSED = listedRun({
  id: "r-not-run",
  name: "h1-setfit-multilingual-i40",
  kind: "train",
  n: null,
  accuracy: null,
  macro_f1: null,
});

function renderPanel() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <RunsPanel />
    </QueryClientProvider>,
  );
}

describe("RunsPanel", () => {
  beforeEach(() => {
    for (const fn of Object.values(api)) {
      fn.mockReset();
    }
    api.runs.mockResolvedValue(
      runPage([REFUSED, CALLS, PARITY_TEST, PARITY_VAL]),
    );
    api.run.mockResolvedValue({ success: true, data: notRunDetail() });
    api.models.mockResolvedValue({
      success: true,
      data: [
        modelVersion(),
        modelVersion({ id: "m2", name: "zeroshot", is_default: false }),
      ],
    });
    api.datasets.mockResolvedValue({
      success: true,
      data: {
        items: [
          dataset({ id: "ds0", name: "wts-synthetic", is_project: true }),
          dataset({ id: "ds9", name: "wts-calls", is_project: true }),
        ],
        next_cursor: null,
      },
    });
  });

  it("groups the runs by experiment, newest first, each linked to its page", async () => {
    renderPanel();

    const groups = await screen.findAllByTestId("experiment-group");
    expect(groups.map((g) => g.getAttribute("data-experiment"))).toEqual([
      "h1-setfit-multilingual-i40",
      "h1-tfidf-calls",
      "phase1-parity",
    ]);
    const parity = within(groups[2]).getAllByTestId("run-row");
    expect(parity.map((row) => row.getAttribute("data-run"))).toEqual([
      "r2",
      "r1",
    ]);
    expect(within(groups[2]).getByText("2 runs")).toBeInTheDocument();
    expect(
      within(parity[1]).getByRole("link", { name: /Evaluation/ }),
    ).toHaveAttribute("href", "/experiments/runs/r1");
    expect(within(parity[1]).getByTestId("run-data")).toHaveTextContent(
      "wts-synthetic v1 · Validation",
    );
    expect(within(parity[1]).getByTestId("run-figures")).toHaveTextContent(
      "n=17 · accuracy 0.824 · macro F1 0.798",
    );
    expect(parity[1]).toHaveTextContent("894cee9d9c4d");
    expect(parity[1]).not.toHaveTextContent("(dirty)");
  });

  it("marks a run recorded with uncommitted changes", async () => {
    api.runs.mockResolvedValue(runPage([listedRun({ dirty: true })]));
    renderPanel();

    const [row] = await screen.findAllByTestId("run-row");
    expect(row).toHaveTextContent("894cee9d9c4d (dirty)");
  });

  it("badges each run's purpose, and a run on a provisional dataset version", async () => {
    renderPanel();

    const rows = await screen.findAllByTestId("run-row");
    const byId = (id: string) =>
      rows.find((row) => row.getAttribute("data-run") === id) as HTMLElement;
    expect(within(byId("r2")).getByTestId("run-purpose")).toHaveTextContent(
      "Final",
    );
    expect(within(byId("r1")).getByTestId("run-purpose")).toHaveTextContent(
      "Selection",
    );
    expect(within(byId("r3")).getByTestId("run-provisional")).toBeVisible();
    expect(within(byId("r1")).queryByTestId("run-provisional")).toBeNull();
  });

  it("says a probe-refused train run was not run, with the time it predicted", async () => {
    renderPanel();

    const rows = await screen.findAllByTestId("run-row");
    const refused = rows[0];
    expect(within(refused).getByTestId("run-not-run")).toHaveTextContent(
      "Not run",
    );
    expect(
      await within(refused).findByText(
        "predicted 2.7 h, over the 30 min limit",
      ),
    ).toBeInTheDocument();
    // Only that run's page is read: the list carries no metrics.
    expect(api.run).toHaveBeenCalledTimes(1);
    expect(api.run).toHaveBeenCalledWith("r-not-run");
  });

  it("asks the API for the kind, split, purpose and model chosen", async () => {
    const user = userEvent.setup();
    renderPanel();
    await screen.findAllByTestId("run-row");
    expect(api.runs).toHaveBeenLastCalledWith(
      { kind: null, split: null, purpose: null, model: null, limit: 100 },
      { query: {} },
    );

    await user.selectOptions(screen.getByLabelText("Kind"), "calibrate");
    await user.selectOptions(screen.getByLabelText("Split"), "test");
    await user.selectOptions(screen.getByLabelText("Purpose"), "final");
    // The model names come from the models list, which may answer after the runs.
    await vi.waitFor(() =>
      expect(
        within(screen.getByLabelText("Model")).getByRole("option", {
          name: "zeroshot",
        }),
      ).toBeInTheDocument(),
    );
    await user.selectOptions(screen.getByLabelText("Model"), "zeroshot");

    // Each choice asks again; what counts is that the last asks for all four.
    await vi.waitFor(
      () =>
        expect(api.runs).toHaveBeenCalledWith(
          {
            kind: "calibrate",
            split: "test",
            purpose: "final",
            model: "zeroshot",
            limit: 100,
          },
          { query: {} },
        ),
      { timeout: 5000 },
    );
  });

  it("narrows the runs read to a dataset, and says matching runs may lie further", async () => {
    api.runs.mockResolvedValue(
      runPage([REFUSED, CALLS, PARITY_TEST, PARITY_VAL], "cursor-2"),
    );
    const user = userEvent.setup();
    renderPanel();
    await screen.findAllByTestId("run-row");

    await user.selectOptions(screen.getByLabelText("Dataset"), "wts-calls");

    const rows = screen.getAllByTestId("run-row");
    expect(rows.map((row) => row.getAttribute("data-run"))).toEqual(["r3"]);
    expect(screen.getByTestId("runs-dataset-note")).toHaveTextContent(
      "load more to look further",
    );
    expect(screen.getByRole("button", { name: "Load more" })).toBeEnabled();
  });

  it("says when nothing matches, or nothing was recorded", async () => {
    api.runs.mockResolvedValue(runPage([]));
    const user = userEvent.setup();
    renderPanel();

    expect(await screen.findByTestId("runs-empty")).toHaveTextContent(
      "No runs yet",
    );
    await user.selectOptions(screen.getByLabelText("Kind"), "train");
    await vi.waitFor(() =>
      expect(screen.getByTestId("runs-empty")).toHaveTextContent(
        "No runs match these filters.",
      ),
    );
  });

  it("says the runs read so far match no dataset chosen, and offers more", async () => {
    api.runs.mockResolvedValue(runPage([PARITY_VAL], "cursor-2"));
    const user = userEvent.setup();
    renderPanel();
    await screen.findAllByTestId("run-row");

    await user.selectOptions(screen.getByLabelText("Dataset"), "wts-calls");

    expect(screen.getByTestId("runs-empty")).toHaveTextContent(
      "None of the runs read so far match these filters: load more to look further.",
    );
    expect(screen.getByRole("button", { name: "Load more" })).toBeEnabled();
  });

  it("loads the next page with its cursor", async () => {
    // The next page's param is the cursor the last page named.
    api.runs.mockImplementation(async (_query, page: unknown) =>
      page === "cursor-2"
        ? runPage([listedRun({ id: "r0", name: "older" })])
        : runPage([PARITY_VAL], "cursor-2"),
    );
    const user = userEvent.setup();
    renderPanel();
    await screen.findAllByTestId("run-row");

    await user.click(screen.getByRole("button", { name: "Load more" }));

    await vi.waitFor(() =>
      expect(screen.getAllByTestId("experiment-group")).toHaveLength(2),
    );
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });
});

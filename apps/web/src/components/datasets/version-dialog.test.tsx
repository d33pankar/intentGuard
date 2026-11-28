import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Activity, type ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  caseTask,
  dataset,
  leakageReportOf,
  previewOf,
  progressOf,
  refused,
  task,
  versionDetail,
} from "@/test/datasets";

const api = vi.hoisted(() => ({
  push: vi.fn(),
  fetchDatasets: vi.fn(),
  fetchClosed: vi.fn(),
  createDataset: vi.fn(),
  preview: vi.fn(),
  cut: vi.fn(),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: api.push }) }));
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    datasetsListOptions: (
      options: Parameters<typeof actual.datasetsListQueryKey>[0],
    ) => ({
      queryKey: actual.datasetsListQueryKey(options),
      queryFn: () => api.fetchDatasets(options?.query),
    }),
    annotationTasksListOptions: (
      options: Parameters<typeof actual.annotationTasksListQueryKey>[0],
    ) => ({
      queryKey: actual.annotationTasksListQueryKey(options),
      queryFn: () => api.fetchClosed(options?.query),
    }),
    datasetsCreateMutation: () => ({
      mutationFn: (options: unknown) => api.createDataset(options),
    }),
    datasetVersionsPreviewMutation: () => ({
      mutationFn: (options: unknown) => api.preview(options),
    }),
    datasetVersionsCreateMutation: () => ({
      mutationFn: (options: unknown) => api.cut(options),
    }),
  };
});

import { VersionDialog } from "./version-dialog";

const CLOSED = task({
  status: "closed",
  closed_at: "2026-11-21T15:00:00Z",
  progress: progressOf({ agreed: 3, adjudicated: 1 }),
});
const OTHER = task({ id: "t9", name: "October calls", status: "closed" });
const OWN = dataset();
const PROJECT = dataset({
  id: "ds0",
  name: "wts-synthetic",
  is_project: true,
});

function tree(
  client: QueryClient,
  mode: "visible" | "hidden" = "visible",
  opened: typeof CLOSED = CLOSED,
): ReactNode {
  return (
    <QueryClientProvider client={client}>
      <Activity mode={mode}>
        <VersionDialog task={opened} />
      </Activity>
    </QueryClientProvider>
  );
}

function renderDialog(opened: typeof CLOSED = CLOSED) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  const view = render(tree(client, "visible", opened));
  return { client, view };
}

async function openDialog(user: ReturnType<typeof userEvent.setup>) {
  // The dialog reads the datasets and closed tasks with the page.
  await vi.waitFor(() => expect(api.fetchClosed).toHaveBeenCalled());
  await vi.waitFor(() => expect(api.fetchDatasets).toHaveBeenCalled());
  await user.click(
    screen.getByRole("button", { name: "Create dataset version" }),
  );
  return screen.findByTestId("version-dialog");
}

/** Asks for the dry run: what the cut would do, written nowhere. */
function preview(
  user: ReturnType<typeof userEvent.setup>,
  dialog: HTMLElement,
) {
  return user.click(
    within(dialog).getByRole("button", { name: "Preview cut" }),
  );
}

/** Previews the cut, waits for what it shows, then creates the version. */
async function submit(
  user: ReturnType<typeof userEvent.setup>,
  dialog: HTMLElement,
) {
  await preview(user, dialog);
  await within(dialog).findByTestId("version-preview");
  await user.click(
    within(dialog).getByRole("button", { name: "Create version" }),
  );
}

describe("VersionDialog", () => {
  beforeEach(() => {
    for (const fn of Object.values(api)) {
      fn.mockReset();
    }
    api.fetchDatasets.mockResolvedValue({
      success: true,
      data: { items: [PROJECT, OWN], next_cursor: null },
    });
    api.fetchClosed.mockResolvedValue({
      success: true,
      data: { items: [OTHER, CLOSED], next_cursor: null },
    });
    api.preview.mockResolvedValue({ success: true, data: previewOf() });
    api.cut.mockResolvedValue({ success: true, data: versionDetail() });
  });

  it("opens on this task and the organization's dataset; the project's take no versions here", async () => {
    const user = userEvent.setup();
    renderDialog();

    const dialog = await openDialog(user);

    const select = within(dialog).getByLabelText("Dataset");
    expect(select).toHaveValue("ds1");
    expect(
      within(select)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["intent-calls", "A new dataset…"]);
    expect(
      within(dialog).getByRole("checkbox", {
        name: "November calls (this task)",
      }),
    ).toHaveAttribute("aria-checked", "true");
    expect(
      within(dialog).getByRole("checkbox", { name: "October calls" }),
    ).toHaveAttribute("aria-checked", "false");
    expect(within(dialog).getByLabelText("Seed")).toHaveValue("0");
    expect(api.fetchClosed).toHaveBeenCalledWith({
      status: "closed",
      limit: 50,
    });
  });

  it("cuts the version from the checked tasks, then opens its page", async () => {
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    await user.click(
      within(dialog).getByRole("checkbox", { name: "October calls" }),
    );
    await user.clear(within(dialog).getByLabelText("Seed"));
    await user.type(within(dialog).getByLabelText("Seed"), "7");
    await user.type(
      within(dialog).getByLabelText("Note (optional)"),
      "First cut",
    );
    await submit(user, dialog);

    await vi.waitFor(() =>
      expect(api.push).toHaveBeenCalledWith("/datasets/versions/v1"),
    );
    // Closed on the way: Next keeps the task's page, which must not come back with it open.
    await vi.waitFor(() =>
      expect(screen.queryByTestId("version-dialog")).toBeNull(),
    );
    expect(api.cut).toHaveBeenCalledWith({
      path: { dataset_id: "ds1" },
      body: {
        task_ids: ["t1", "t9"],
        reviews_from: null,
        reviews_to: null,
        seed: 7,
        note: "First cut",
      },
    });
    expect(api.createDataset).not.toHaveBeenCalled();
  });

  it("adds the review examples of whole UTC days, the last one included", async () => {
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    await user.type(within(dialog).getByLabelText("From"), "2026-11-01");
    await user.type(within(dialog).getByLabelText("To"), "2026-11-21");
    await submit(user, dialog);

    await vi.waitFor(() => expect(api.cut).toHaveBeenCalled());
    expect(api.cut.mock.calls[0][0].body).toEqual(
      expect.objectContaining({
        reviews_from: "2026-11-01T00:00:00.000Z",
        reviews_to: "2026-11-22T00:00:00.000Z",
      }),
    );
  });

  it("asks for a task or a period, and a period that ends after it starts", async () => {
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    await user.click(
      within(dialog).getByRole("checkbox", {
        name: "November calls (this task)",
      }),
    );
    await preview(user, dialog);
    expect(
      await within(dialog).findByText(
        "Choose a closed task, or a period of review examples",
      ),
    ).toBeInTheDocument();

    await user.type(within(dialog).getByLabelText("From"), "2026-11-21");
    await user.type(within(dialog).getByLabelText("To"), "2026-11-01");
    await preview(user, dialog);
    expect(
      await within(dialog).findByText(
        "The period ends on or after the day it starts",
      ),
    ).toBeInTheDocument();
    expect(api.preview).not.toHaveBeenCalled();
    expect(api.cut).not.toHaveBeenCalled();
  });

  it("names a new dataset, creates it, then cuts its first version", async () => {
    api.createDataset.mockResolvedValue({
      success: true,
      data: dataset({ id: "ds2", name: "calls-v2" }),
    });
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    await user.selectOptions(within(dialog).getByLabelText("Dataset"), "new");
    expect(
      within(dialog).getByTestId("version-new-dataset-note"),
    ).toHaveTextContent(
      "Previewing into a new dataset first creates the dataset, empty (the audit trail records it); it stays among your datasets if you cancel afterwards.",
    );
    await user.type(
      within(dialog).getByLabelText("New dataset name"),
      "Calls V2",
    );
    await preview(user, dialog);
    const name = within(dialog).getByLabelText("New dataset name");
    expect(
      await within(
        name.closest('[data-slot="field"]') as HTMLElement,
      ).findByRole("alert"),
    ).toHaveTextContent(/^Lowercase letters and digits/);
    expect(api.createDataset).not.toHaveBeenCalled();

    await user.clear(within(dialog).getByLabelText("New dataset name"));
    await user.type(
      within(dialog).getByLabelText("New dataset name"),
      "calls-v2",
    );
    await submit(user, dialog);

    await vi.waitFor(() => expect(api.cut).toHaveBeenCalled());
    expect(api.createDataset).toHaveBeenCalledWith({
      body: { name: "calls-v2", task: "intent" },
    });
    // Created once, for the preview, and said so: the cut goes into it.
    expect(api.createDataset).toHaveBeenCalledTimes(1);
    expect(
      within(dialog).getByTestId("version-dataset-created"),
    ).toHaveTextContent(
      "Created the dataset calls-v2, empty: the version is cut into it. Cancelling now leaves it, empty, among your datasets.",
    );
    expect(api.preview.mock.calls[0][0].path).toEqual({ dataset_id: "ds2" });
    expect(api.cut.mock.calls[0][0].path).toEqual({ dataset_id: "ds2" });
  });

  it("says a dataset's name is taken on its field, and cuts nothing", async () => {
    api.createDataset.mockRejectedValue(
      refused(
        "dataset_name_taken",
        "The organization already has a dataset called intent-calls",
      ),
    );
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    await user.selectOptions(within(dialog).getByLabelText("Dataset"), "new");
    await user.type(
      within(dialog).getByLabelText("New dataset name"),
      "intent-calls",
    );
    await preview(user, dialog);

    expect(
      await within(dialog).findByText(
        "The organization already has a dataset called intent-calls",
      ),
    ).toBeInTheDocument();
    expect(api.preview).not.toHaveBeenCalled();
    expect(api.cut).not.toHaveBeenCalled();
  });

  it("keeps a dataset it created selected when the cut is refused, so trying again creates no other", async () => {
    api.createDataset.mockResolvedValue({
      success: true,
      data: dataset({ id: "ds2", name: "calls-v2" }),
    });
    api.cut.mockRejectedValueOnce(refused("rate_limited", "Slow down"));
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);
    await user.selectOptions(within(dialog).getByLabelText("Dataset"), "new");
    await user.type(
      within(dialog).getByLabelText("New dataset name"),
      "calls-v2",
    );

    await submit(user, dialog);
    expect(await within(dialog).findByText("Slow down")).toBeInTheDocument();
    // The preview still holds: the version is created without another.
    await user.click(
      within(dialog).getByRole("button", { name: "Create version" }),
    );

    await vi.waitFor(() => expect(api.cut).toHaveBeenCalledTimes(2));
    expect(api.createDataset).toHaveBeenCalledTimes(1);
    expect(api.cut.mock.calls[1][0].path).toEqual({ dataset_id: "ds2" });
  });

  it("lists the failed leakage checks with the item keys they name", async () => {
    api.cut.mockRejectedValue(
      refused(
        "dataset_leakage",
        "The version fails these leakage checks: near_duplicates_across_splits, clear_corpus_in_val_or_test",
        [
          {
            field: "leakage.near_duplicates_across_splits",
            message: "1 pair(s): k1 ~ k2",
          },
          {
            field: "leakage.clear_corpus_in_val_or_test",
            message: "1 item(s): k3",
          },
        ],
      ),
    );
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    await submit(user, dialog);

    const problem = await within(dialog).findByTestId("version-problem");
    expect(problem).toHaveTextContent(
      "The version fails a leakage check, so nothing was cut.",
    );
    const findings = within(problem)
      .getAllByRole("listitem")
      .map((item) => item.textContent);
    expect(findings).toEqual([
      "Near-duplicates, each covering the other, in two splits: 1 pair(s): k1 ~ k2",
      "A line the baseline trained on, in val or test: 1 item(s): k3",
    ]);
    expect(api.push).not.toHaveBeenCalled();
    // What the preview showed no longer holds: it is run again before a cut.
    expect(within(dialog).queryByTestId("version-preview")).toBeNull();
    expect(
      within(dialog).getByRole("button", { name: "Create version" }),
    ).toBeDisabled();
  });

  it("explains an empty cut: consent or a synthetic origin, and stored text", async () => {
    api.cut.mockRejectedValue(
      refused(
        "dataset_empty",
        "Every labelled example was left out (no_consent 4)",
      ),
    );
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    await submit(user, dialog);

    const problem = await within(dialog).findByTestId("version-problem");
    expect(problem).toHaveTextContent(
      "No labelled example can enter the version.",
    );
    expect(problem).toHaveTextContent(
      "Every labelled example was left out (no_consent 4).",
    );
    expect(problem).toHaveTextContent(
      /training consent when it was labelled, or its communication was received as synthetic data/,
    );
  });

  it("says how to narrow a cut too large to make", async () => {
    api.cut.mockRejectedValue(
      refused("dataset_too_large", "A version holds at most 50,000 items"),
    );
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    await submit(user, dialog);

    const problem = await within(dialog).findByTestId("version-problem");
    expect(problem).toHaveAttribute("data-code", "dataset_too_large");
    expect(problem).toHaveTextContent("A version holds at most 50,000 items.");
    expect(problem).toHaveTextContent("Choose fewer tasks");
  });

  it("marks a field the API names", async () => {
    api.cut.mockRejectedValue(
      refused("validation_error", "The version request is incomplete", [
        {
          field: "task_ids",
          message: "Each task must label under the dataset's rule, wts-v1",
        },
      ]),
    );
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    await submit(user, dialog);

    expect(
      await within(dialog).findByText(
        "Each task must label under the dataset's rule, wts-v1",
      ),
    ).toBeInTheDocument();
    expect(within(dialog).queryByTestId("version-problem")).toBeNull();
  });

  it("previews the cut first: what it would hold, leave out and strand, and its leakage report", async () => {
    api.preview.mockResolvedValue({
      success: true,
      data: previewOf({
        stranded: { count: 1, share: 0.2, keys: ["k7"] },
      }),
    });
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);
    const create = within(dialog).getByRole("button", {
      name: "Create version",
    });
    expect(create).toBeDisabled();

    await preview(user, dialog);

    const shown = await within(dialog).findByTestId("version-preview");
    expect(within(shown).getByTestId("preview-summary")).toHaveTextContent(
      "This cut would write 3 items. No version is written until you create it.",
    );
    expect(within(shown).getByTestId("preview-splits")).toHaveTextContent(
      "Splits: Train 1 · Validation 1 · Test 1",
    );
    expect(within(shown).getByTestId("preview-labels")).toHaveTextContent(
      "Labels: Interested 2 · Disengaged 1",
    );
    expect(within(shown).getByTestId("preview-exclusion")).toHaveTextContent(
      "1 Neither training consent when labelled, nor received as synthetic datak9",
    );
    expect(within(shown).getByTestId("preview-stranded")).toHaveTextContent(
      "1 item (20% of those considered) would be stranded",
    );
    expect(within(shown).getByTestId("preview-stranded")).toHaveTextContent(
      "k7",
    );
    expect(within(shown).getByTestId("leakage-passed")).toHaveTextContent(
      "Every check passed.",
    );
    expect(api.preview).toHaveBeenCalledWith({
      path: { dataset_id: "ds1" },
      body: {
        task_ids: ["t1"],
        reviews_from: null,
        reviews_to: null,
        seed: 0,
        note: "",
      },
    });
    expect(api.cut).not.toHaveBeenCalled();
    expect(create).toBeEnabled();
  });

  it("explains a preview the cut would refuse for stranded items, and offers no cut", async () => {
    api.preview.mockResolvedValue({
      success: true,
      data: previewOf({
        stranded: { count: 2, share: 0.667, keys: ["k1", "k2"] },
        refusal: {
          code: "dataset_stranded",
          title:
            "Too many of the version's items are stranded by registered test splits",
          detail:
            "2 of 3 items are stranded: their texts are in a registered test split and an earlier version trained or validated on them (more than 25%); choose tasks without them (the dry run lists them)",
          fields: { stranded: "2 item(s)" },
        },
      }),
    });
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    await preview(user, dialog);

    const shown = await within(dialog).findByTestId("version-preview");
    expect(shown).toHaveAttribute("data-refused", "dataset_stranded");
    expect(within(shown).getByTestId("preview-summary")).toHaveTextContent(
      "This cut would be refused. No version was written.",
    );
    const problem = within(shown).getByTestId("version-problem");
    expect(problem).toHaveTextContent(
      "Too many items would be stranded by registered test splits, so it would not be cut.",
    );
    expect(problem).toHaveTextContent("2 of 3 items are stranded");
    expect(problem).toHaveTextContent("choose tasks without them");
    expect(
      within(dialog).getByRole("button", { name: "Create version" }),
    ).toBeDisabled();
  });

  it("explains a preview whose split would hold no item", async () => {
    api.preview.mockResolvedValue({
      success: true,
      data: previewOf({
        counts: { items: 2, split: { train: 1, val: 1 }, label: {} },
        refusal: {
          code: "dataset_split_empty",
          title: "A version holds items in each of its three splits",
          detail:
            "The version would hold no item in test (train 1, val 1, test 0)",
          fields: { "splits.test": "holds no item" },
        },
      }),
    });
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    await preview(user, dialog);

    const problem = await within(dialog).findByTestId("version-problem");
    expect(problem).toHaveAttribute("data-code", "dataset_split_empty");
    expect(problem).toHaveTextContent(
      "A split of the version would hold no item, so it would not be cut.",
    );
    expect(problem).toHaveTextContent(
      "The version would hold no item in test (train 1, val 1, test 0).",
    );
    expect(problem).toHaveTextContent(
      "one without a test split measures nothing",
    );
  });

  it("asks for a new preview once the tasks or the seed change", async () => {
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);
    await preview(user, dialog);
    await within(dialog).findByTestId("version-preview");

    await user.type(within(dialog).getByLabelText("Seed"), "3");

    expect(
      within(dialog).getByTestId("version-preview-stale"),
    ).toHaveTextContent(
      "The dataset, the tasks, the period or the seed changed since the preview",
    );
    expect(within(dialog).queryByTestId("version-preview")).toBeNull();
    expect(
      within(dialog).getByRole("button", { name: "Create version" }),
    ).toBeDisabled();

    // A note changes nothing the preview showed.
    await user.clear(within(dialog).getByLabelText("Seed"));
    await user.type(within(dialog).getByLabelText("Seed"), "0");
    await user.type(within(dialog).getByLabelText("Note (optional)"), "x");
    expect(within(dialog).getByTestId("version-preview")).toBeInTheDocument();
  });

  it("previews on Enter in a field while no preview holds, and announces it", async () => {
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    await user.type(within(dialog).getByLabelText("Seed"), "{Enter}");

    const status = await within(dialog).findByRole("status");
    expect(status).toHaveTextContent("This cut would write 3 items.");
    expect(api.preview).toHaveBeenCalledTimes(1);
    expect(api.cut).not.toHaveBeenCalled();
  });

  it("lists the leakage checks a previewed cut would fail, by key", async () => {
    api.preview.mockResolvedValue({
      success: true,
      data: previewOf({
        leakage_report: leakageReportOf({
          checks: {
            group_in_two_splits: { count: 2, keys: ["k1", "k2"] },
          },
        }),
        refusal: {
          code: "dataset_leakage",
          title: "The version fails a leakage check",
          detail: "The version fails these leakage checks: group_in_two_splits",
          fields: { "leakage.group_in_two_splits": "2 item(s): k1, k2" },
        },
      }),
    });
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    await preview(user, dialog);

    const shown = await within(dialog).findByTestId("version-preview");
    const problem = within(shown).getByTestId("version-problem");
    expect(problem).toHaveTextContent(
      "The version fails a leakage check, so it would not be cut.",
    );
    expect(within(problem).getByRole("listitem")).toHaveTextContent(
      "One customer in two splits: 2 item(s): k1, k2",
    );
    expect(within(shown).getByTestId("leakage-passed")).toHaveTextContent(
      "A check fails: the cut would be refused.",
    );
    expect(
      within(dialog).getByRole("button", { name: "Create version" }),
    ).toBeDisabled();
  });

  it("explains a cut refused for an empty split after the preview", async () => {
    api.cut.mockRejectedValue(
      refused(
        "dataset_split_empty",
        "The version would hold no item in val (train 2, val 0, test 1)",
        [{ field: "splits.val", message: "holds no item" }],
      ),
    );
    const user = userEvent.setup();
    renderDialog();
    const dialog = await openDialog(user);

    await submit(user, dialog);

    const problem = await within(dialog).findByTestId("version-problem");
    expect(problem).toHaveTextContent(
      "A split of the version would hold no item, so nothing was cut.",
    );
    expect(api.push).not.toHaveBeenCalled();
  });

  it("is closed when the page comes back after Activity hid it with the dialog open", async () => {
    const user = userEvent.setup();
    const { client, view } = renderDialog();
    await openDialog(user);

    view.rerender(tree(client, "hidden"));
    view.rerender(tree(client, "visible"));

    await vi.waitFor(() =>
      expect(screen.queryByTestId("version-dialog")).toBeNull(),
    );
    expect(
      screen.getByRole("button", { name: "Create dataset version" }),
    ).toBeInTheDocument();
  });
  describe("from a case task (slice 4.9)", () => {
    const CASES = caseTask({
      status: "closed",
      closed_at: "2026-11-22T15:00:00Z",
      progress: progressOf({ agreed: 2 }),
    });
    const OTHER_CASES = caseTask({
      id: "t-case-2",
      name: "September cases",
      status: "closed",
    });
    const MULTI = dataset({
      id: "ds-m",
      name: "cases-v0",
      task: "multichannel",
      label_rule: "wts-label-rule-1",
      case_label_rule: "wts-case-rule-1",
    });
    const OTHER_RULE = dataset({
      id: "ds-m2",
      name: "cases-other-rule",
      task: "multichannel",
      case_label_rule: "acme-case-rule",
    });

    beforeEach(() => {
      api.fetchDatasets.mockResolvedValue({
        success: true,
        data: { items: [OWN, MULTI, OTHER_RULE], next_cursor: null },
      });
      api.fetchClosed.mockResolvedValue({
        success: true,
        data: { items: [OTHER, OTHER_CASES, CASES], next_cursor: null },
      });
    });

    it("offers only multichannel datasets of its case rule, and only closed case tasks", async () => {
      const user = userEvent.setup();
      renderDialog(CASES);
      const dialog = await openDialog(user);

      const choice = within(dialog).getByLabelText("Dataset", { exact: true });
      expect(
        within(choice)
          .getAllByRole("option")
          .map((o) => o.textContent),
      ).toEqual(["cases-v0", "A new dataset…"]);
      expect(
        within(dialog)
          .getAllByRole("checkbox")
          .map((box) => box.closest('[data-slot="field"]')?.textContent),
      ).toEqual(["October cases (this task)", "September cases"]);
      expect(
        within(dialog).getByTestId("version-multichannel-note"),
      ).toHaveTextContent("wts-case-rule-1");
      // A multichannel cut takes no period of reviews (422).
      expect(within(dialog).queryByLabelText("From")).toBeNull();
    });

    it("creates a new dataset multichannel, under the task's case rule", async () => {
      api.createDataset.mockResolvedValue({
        success: true,
        data: { ...MULTI, id: "ds-new", name: "cases-v1" },
      });
      const user = userEvent.setup();
      renderDialog(CASES);
      const dialog = await openDialog(user);

      await user.selectOptions(
        within(dialog).getByLabelText("Dataset", { exact: true }),
        "new",
      );
      await user.type(
        within(dialog).getByLabelText("New dataset name"),
        "cases-v1",
      );
      await submit(user, dialog);

      await vi.waitFor(() => expect(api.cut).toHaveBeenCalled());
      expect(api.createDataset).toHaveBeenCalledWith({
        body: {
          name: "cases-v1",
          task: "multichannel",
          case_label_rule: "wts-case-rule-1",
        },
      });
      expect(api.cut.mock.calls[0][0].body).toEqual(
        expect.objectContaining({
          task_ids: ["t-case"],
          reviews_from: null,
          reviews_to: null,
        }),
      );
    });
  });
});

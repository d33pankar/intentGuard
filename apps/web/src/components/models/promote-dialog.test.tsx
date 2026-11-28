import {
  campaignsListQueryKey,
  type ModelVersionDetailOut,
  modelPromotionsListInfiniteQueryKey,
  modelsGetQueryKey,
  modelsListQueryKey,
} from "@intentguard/api-client";
import {
  QueryClient,
  QueryClientProvider,
  useQuery,
} from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Activity, type ReactNode, useRef } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { refused } from "@/test/datasets";
import { candidate, evaluationRun } from "@/test/models";

const mocks = vi.hoisted(() => ({ promote: vi.fn() }));
// The real query-key helpers stay: the cache is seeded with the keys other screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@intentguard/api-client")>()),
  modelsPromoteMutation: () => ({
    mutationFn: (options: unknown) => mocks.promote(options),
  }),
}));

import { type EvidenceChoices, PromoteDialog } from "./promote-dialog";

const DETAIL = modelsGetQueryKey({ path: { model_id: "m9" } });
/** What a promotion changes elsewhere: the list (the forms read it) and the history. */
const CHANGED = [
  modelsListQueryKey(),
  modelPromotionsListInfiniteQueryKey({
    path: { model_id: "m9" },
    query: { limit: 20 },
  }),
];
/** Unchanged by a promotion: no campaign names a candidate. */
const CAMPAIGNS = campaignsListQueryKey({ query: { model_version_id: "m9" } });

const RUNS: EvidenceChoices = {
  runs: [
    evaluationRun(),
    evaluationRun({ id: "r2", split: "test", n: 12, accuracy: 0.5 }),
  ],
  pending: false,
  error: null,
  readable: true,
  truncated: false,
};
const REASON = "Beats the baseline on the val split";

/** The dialog as the model's page holds it: mounted always, its button while the version is a candidate. */
function Page({ choices }: { choices: EvidenceChoices }) {
  const heading = useRef<HTMLHeadingElement>(null);
  const read = useQuery({
    queryKey: DETAIL,
    queryFn: () => Promise.resolve({ success: true, data: candidate() }),
    enabled: false,
  });
  const model = (read.data?.data ?? candidate()) as ModelVersionDetailOut;
  return (
    <>
      <h1 ref={heading} tabIndex={-1}>
        {model.label} {model.status}
      </h1>
      <PromoteDialog
        model={model}
        offered={model.status === "candidate"}
        choices={choices}
        returnFocus={heading}
      />
    </>
  );
}

function tree(
  client: QueryClient,
  choices: EvidenceChoices,
  mode: "visible" | "hidden" = "visible",
): ReactNode {
  return (
    <QueryClientProvider client={client}>
      <Activity mode={mode}>
        <Page choices={choices} />
      </Activity>
    </QueryClientProvider>
  );
}

function renderDialog(choices: EvidenceChoices = RUNS) {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: 0 } },
  });
  client.setQueryData(DETAIL, { success: true, data: candidate() });
  for (const key of [...CHANGED, CAMPAIGNS]) {
    client.setQueryData(key, { data: null });
  }
  const view = render(tree(client, choices));
  return { client, view };
}

async function open(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: "Promote" }));
  return screen.findByTestId("promote-dialog");
}

async function fill(
  user: ReturnType<typeof userEvent.setup>,
  dialog: HTMLElement,
  reason = REASON,
) {
  await user.type(within(dialog).getByLabelText("Reason"), reason);
  await user.click(
    within(dialog).getByRole("checkbox", { name: /demo-candidate · val/ }),
  );
}

function submit(dialog: HTMLElement): HTMLElement {
  return within(dialog).getByRole("button", { name: "Promote to active" });
}

describe("PromoteDialog", () => {
  beforeEach(() => {
    mocks.promote.mockReset();
  });

  it("asks for a reason and offers the version's val and test evaluations", async () => {
    const user = userEvent.setup();
    renderDialog();

    const dialog = await open(user);

    expect(within(dialog).getByRole("heading")).toHaveTextContent(
      "Promote demo-tfidf wts-train-1?",
    );
    expect(within(dialog).getAllByRole("checkbox")).toHaveLength(2);
    expect(
      within(dialog).getByRole("checkbox", {
        name: /demo-candidate · test · n=12 · accuracy 0.5/,
      }),
    ).not.toBeChecked();
    // Focus starts in the form, on the reason.
    expect(within(dialog).getByLabelText("Reason")).toHaveFocus();
  });

  it("counts the reason as it is typed, says while it is too short or too long, and never cuts it", async () => {
    const user = userEvent.setup();
    renderDialog();
    const dialog = await open(user);
    const reason = within(dialog).getByLabelText("Reason");
    const count = within(dialog).getByTestId("reason-count");

    expect(count).toHaveTextContent("0/500");
    await user.type(reason, "  short  ");
    // Counted as the API counts it, trimmed.
    expect(count).toHaveTextContent("5/500 5 more characters needed.");
    await user.clear(reason);
    await user.click(reason);
    await user.paste("x".repeat(503));
    expect(reason).toHaveValue("x".repeat(503));
    expect(count).toHaveTextContent("503/500 3 characters over the limit.");
    // The description and the count describe the field.
    const describedBy = (reason.getAttribute("aria-describedby") ?? "").split(
      " ",
    );
    expect(describedBy).toContain(count.id);
    expect(within(dialog).getByText(/10 to 500 characters\./)).toHaveAttribute(
      "id",
      describedBy[0],
    );

    await user.click(submit(dialog));
    expect(await within(dialog).findAllByRole("alert")).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          textContent: "A reason is at most 500 characters",
        }),
      ]),
    );
    expect(mocks.promote).not.toHaveBeenCalled();
  });

  it("refuses a short reason and no evidence before calling the API", async () => {
    const user = userEvent.setup();
    renderDialog();
    const dialog = await open(user);

    await user.type(within(dialog).getByLabelText("Reason"), "too short");
    await user.click(submit(dialog));

    const alerts = await within(dialog).findAllByRole("alert");
    expect(alerts.map((a) => a.textContent)).toEqual([
      "A reason is at least 10 characters",
      "Choose at least one run that evaluated this version",
    ]);
    expect(mocks.promote).not.toHaveBeenCalled();
  });

  it("promotes with the reason and the runs, shows the version active at once, marks the list and history stale, and moves focus to the heading", async () => {
    const promoted = candidate({ status: "active" });
    mocks.promote.mockResolvedValue({ success: true, data: promoted });
    const user = userEvent.setup();
    const { client } = renderDialog();
    const dialog = await open(user);
    await fill(user, dialog);

    await user.click(submit(dialog));

    await vi.waitFor(() =>
      expect(screen.queryByTestId("promote-dialog")).toBeNull(),
    );
    expect(mocks.promote).toHaveBeenCalledWith({
      path: { model_id: "m9" },
      body: { reason: REASON, evidence_run_ids: ["r1"] },
    });
    expect(client.getQueryData(DETAIL)).toEqual({
      success: true,
      data: promoted,
    });
    for (const key of CHANGED) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
    expect(client.getQueryState(CAMPAIGNS)?.isInvalidated).toBe(false);
    // The button goes with the candidate: focus rests on the heading.
    expect(screen.queryByRole("button", { name: "Promote" })).toBeNull();
    await vi.waitFor(() =>
      expect(screen.getByRole("heading", { level: 1 })).toHaveFocus(),
    );
  });

  it.each([
    ["model_not_candidate", /this version is not one any more/],
    ["model_not_evaluated", /A promotion needs a measurement/],
    ["model_name_active", /Another version of this model is active/],
    ["artifact_mismatch", /no longer matches this version's checksum/],
    ["not_found", /a built-in model is never promoted or demoted/],
  ])("explains a refusal %s, and reads the model again", async (code, explained) => {
    mocks.promote.mockRejectedValueOnce(
      refused(code, "Refused", [{ field: "evidence_run_ids", message: "x" }]),
    );
    const user = userEvent.setup();
    const { client } = renderDialog();
    const dialog = await open(user);
    await fill(user, dialog);

    await user.click(submit(dialog));

    expect(
      await within(dialog).findByTestId("promote-notice"),
    ).toHaveTextContent(explained);
    expect(client.getQueryState(DETAIL)?.isInvalidated).toBe(true);
    for (const key of CHANGED) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
    // The dialog stays with its answer; no field takes the refusal.
    expect(screen.getByTestId("promote-dialog")).toBeInTheDocument();
    expect(within(dialog).queryByRole("alert")).toBeNull();
  });

  it("puts a 422 about the reason under the reason", async () => {
    mocks.promote.mockRejectedValueOnce(
      refused("invalid_input", "A reason is 10 to 500 characters", [
        { field: "reason", message: "10 to 500 characters" },
      ]),
    );
    const user = userEvent.setup();
    renderDialog();
    const dialog = await open(user);
    await fill(user, dialog);

    await user.click(submit(dialog));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "10 to 500 characters",
    );
    expect(within(dialog).getByTestId("promote-notice")).toBeEmptyDOMElement();
  });

  it("says how to record evidence when no run evaluated the version", async () => {
    const user = userEvent.setup();
    renderDialog({
      runs: [],
      pending: false,
      error: null,
      readable: true,
      truncated: false,
    });

    const dialog = await open(user);

    expect(within(dialog).getByTestId("evidence-runs")).toHaveTextContent(
      /No recorded val or test evaluation of this version yet/,
    );
    expect(within(dialog).queryByRole("checkbox")).toBeNull();
  });

  it("starts afresh when opened again", async () => {
    mocks.promote.mockRejectedValueOnce(refused("model_not_evaluated", "No"));
    const user = userEvent.setup();
    renderDialog();
    let dialog = await open(user);
    await fill(user, dialog);
    await user.click(submit(dialog));
    await within(dialog).findByText(/A promotion needs a measurement/);

    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    dialog = await open(user);

    expect(within(dialog).getByTestId("promote-notice")).toBeEmptyDOMElement();
    expect(within(dialog).getByLabelText("Reason")).toHaveValue("");
    for (const box of within(dialog).getAllByRole("checkbox")) {
      expect(box).not.toBeChecked();
    }
  });

  it("does not come back open when Next shows the hidden page again", async () => {
    const user = userEvent.setup();
    const { client, view } = renderDialog();
    await open(user);

    view.rerender(tree(client, RUNS, "hidden"));
    view.rerender(tree(client, RUNS, "visible"));

    expect(screen.queryByTestId("promote-dialog")).toBeNull();
  });
});

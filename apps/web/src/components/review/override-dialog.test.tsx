import {
  communicationsGetQueryKey,
  reviewsQueueDecisionsQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { REASON_RULE } from "@/lib/reviews";

const create = vi.fn();
// The real query-key helpers stay: the cache is seeded with the keys other screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@intentguard/api-client")>()),
  reviewsCreateMutation: () => ({
    mutationFn: (options: unknown) => create(options),
  }),
}));

import { type OverriddenDecision, OverrideDialog } from "./override-dialog";

const CONTINUE: OverriddenDecision = {
  id: "d7",
  status: "DECIDED",
  engine_resolution: "Interested",
  to_stop: false,
};
const DETAIL = communicationsGetQueryKey({ path: { communication_id: "k1" } });
const QUEUE = reviewsQueueDecisionsQueryKey({
  query: { q: "MID-000001", limit: 50 },
});
const REASON = "The customer asked us to stop in a later email.";

function renderDialog(decision: OverriddenDecision = CONTINUE) {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: 0 } },
  });
  for (const key of [DETAIL, QUEUE]) {
    client.setQueryData(key, { data: null });
  }
  render(
    <QueryClientProvider client={client}>
      <OverrideDialog decision={decision} />
    </QueryClientProvider>,
  );
  return client;
}

async function open(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: "Override decision" }));
  return screen.findByTestId("override-dialog");
}

describe("OverrideDialog", () => {
  beforeEach(() => {
    create.mockReset();
  });

  it("opens with the verdict that would change the decision", async () => {
    const user = userEvent.setup();
    renderDialog();

    const dialog = await open(user);

    expect(
      within(dialog).getByRole("heading", { name: "Override decision" }),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByRole("radio", { name: "Not interested → stop" }),
    ).toHaveAttribute("aria-checked", "true");
    expect(within(dialog).getByLabelText("Label (optional)")).toHaveValue("");
  });

  it("starts without a verdict for a decision that waits for review", async () => {
    const user = userEvent.setup();
    renderDialog({
      id: "d8",
      status: "REQUIRES_REVIEW",
      engine_resolution: null,
      to_stop: null,
    });

    const dialog = await open(user);

    for (const radio of within(dialog).getAllByRole("radio")) {
      expect(radio).toHaveAttribute("aria-checked", "false");
    }
  });

  it("requires a reason of 10 to 1,000 characters before calling the API", async () => {
    const user = userEvent.setup();
    renderDialog();
    const dialog = await open(user);

    await user.type(within(dialog).getByLabelText("Reason"), "  too short ");
    await user.click(within(dialog).getByRole("button", { name: "Override" }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      REASON_RULE,
    );
    expect(create).not.toHaveBeenCalled();
  });

  it("posts an override with the verdict and the reason, closes, and marks what a verdict changes stale", async () => {
    create.mockResolvedValue({ success: true, data: { id: "r1" } });
    const user = userEvent.setup();
    const client = renderDialog();
    const dialog = await open(user);

    await user.type(within(dialog).getByLabelText("Reason"), REASON);
    await user.click(within(dialog).getByRole("button", { name: "Override" }));

    await vi.waitFor(() =>
      expect(screen.queryByTestId("override-dialog")).toBeNull(),
    );
    expect(create).toHaveBeenCalledWith(
      expect.objectContaining({
        body: {
          kind: "override",
          decision_id: "d7",
          verdict: "not_interested",
          label: null,
          note: REASON,
        },
      }),
    );
    // The communication's page refetches its detail: the new version and its author.
    expect(client.getQueryState(DETAIL)?.isInvalidated).toBe(true);
    expect(client.getQueryState(QUEUE)?.isInvalidated).toBe(true);
  });

  it("carries the label when the reviewer gives one", async () => {
    create.mockResolvedValue({ success: true, data: { id: "r1" } });
    const user = userEvent.setup();
    renderDialog();
    const dialog = await open(user);

    await user.click(
      within(dialog).getByRole("radio", { name: "Interested → continue" }),
    );
    await user.selectOptions(
      within(dialog).getByLabelText("Label (optional)"),
      "UNCERTAIN",
    );
    await user.type(within(dialog).getByLabelText("Reason"), REASON);
    await user.click(within(dialog).getByRole("button", { name: "Override" }));

    await vi.waitFor(() =>
      expect(create).toHaveBeenCalledWith(
        expect.objectContaining({
          body: expect.objectContaining({
            verdict: "interested",
            label: "UNCERTAIN",
          }),
        }),
      ),
    );
  });

  it("shows a refusal as the API words it and stays open", async () => {
    create.mockRejectedValue({
      success: false,
      error: {
        code: "opt_out_locked",
        title: "Conflict",
        detail: "The customer opted out; an override cannot continue outreach",
      },
    });
    const user = userEvent.setup();
    const client = renderDialog();
    const dialog = await open(user);

    await user.click(
      within(dialog).getByRole("radio", { name: "Interested → continue" }),
    );
    await user.type(within(dialog).getByLabelText("Reason"), REASON);
    await user.click(within(dialog).getByRole("button", { name: "Override" }));

    expect(
      await within(dialog).findByTestId("override-notice"),
    ).toHaveTextContent(
      "The customer opted out; an override cannot continue outreach",
    );
    expect(screen.getByTestId("override-dialog")).toBeInTheDocument();
    expect(client.getQueryState(DETAIL)?.isInvalidated).toBe(false);
  });

  it("starts over each time it opens", async () => {
    create.mockRejectedValue({
      success: false,
      error: {
        code: "no_change",
        title: "Conflict",
        detail: "Nothing changes",
      },
    });
    const user = userEvent.setup();
    renderDialog();
    let dialog = await open(user);
    await user.type(within(dialog).getByLabelText("Reason"), REASON);
    await user.click(within(dialog).getByRole("button", { name: "Override" }));
    await within(dialog).findByText("Nothing changes");

    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await vi.waitFor(() =>
      expect(screen.queryByTestId("override-dialog")).toBeNull(),
    );
    dialog = await open(user);

    expect(within(dialog).getByLabelText("Reason")).toHaveValue("");
    expect(within(dialog).getByTestId("override-notice")).toBeEmptyDOMElement();
  });
});

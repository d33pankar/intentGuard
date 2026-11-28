import {
  auditEventsListQueryKey,
  customerStatusListQueryKey,
  type ReviewOut,
  reviewsQueueDecisionsQueryKey,
  reviewsSummaryQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { NOTE_WARNING } from "@/lib/reviews";

const create = vi.fn();
// The real query-key helpers stay: the cache is seeded with the keys other screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@intentguard/api-client")>()),
  reviewsCreateMutation: () => ({
    mutationFn: (options: unknown) => create(options),
  }),
}));

import { VerdictForm } from "./verdict-form";

const QUEUE = reviewsQueueDecisionsQueryKey({
  query: { q: "MID-000001", limit: 50 },
});
const SUMMARY = reviewsSummaryQueryKey();
const AUDIT_LOG = auditEventsListQueryKey({ query: { limit: 50 } });
/** The queue item's status line: the verdict becomes the pair's current decision. */
const PAIR_STATUS = customerStatusListQueryKey({
  query: { customer: "MID-000001", campaign_id: "c1" },
});

const REVIEW: ReviewOut = {
  id: "r1",
  kind: "decide",
  decision_id: "d1",
  resulting_decision: null,
  conflict_id: null,
  survivor_mid: null,
  labeled_example_id: "x1",
  reviewer_display: "reviewer@lab.test",
  reviewer_role: "reviewer",
  verdict: "not_interested",
  label: "DISENGAGED",
  note: "",
  created_at: "2026-11-01T10:00:00Z",
};

function renderForm() {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: 0 } },
  });
  for (const key of [QUEUE, SUMMARY, AUDIT_LOG, PAIR_STATUS]) {
    client.setQueryData(key, { data: null });
  }
  const onRecorded = vi.fn();
  const onReload = vi.fn();
  render(
    <QueryClientProvider client={client}>
      <VerdictForm
        decisionId="d1"
        onRecorded={onRecorded}
        onReload={onReload}
      />
    </QueryClientProvider>,
  );
  return { client, onRecorded, onReload };
}

/** The Field around a control: where its description and error sit. */
function fieldOf(control: HTMLElement): HTMLElement {
  return control.closest('[data-slot="field"]') as HTMLElement;
}

function refused(code: string, detail: string, fields?: object[]) {
  return {
    success: false,
    error: { code, title: "Refused", detail, fields },
  };
}

describe("VerdictForm", () => {
  beforeEach(() => {
    create.mockReset();
  });

  it("asks for a verdict and a label before calling the API", async () => {
    const user = userEvent.setup();
    renderForm();

    await user.click(screen.getByRole("button", { name: "Record verdict" }));

    expect(await screen.findByText("Choose a verdict")).toBeInTheDocument();
    expect(
      within(fieldOf(screen.getByLabelText("Label"))).getByRole("alert"),
    ).toHaveTextContent("Choose a label");
    expect(create).not.toHaveBeenCalled();
  });

  it("requires a label to decide: one cleared after the verdict is asked for again", async () => {
    const user = userEvent.setup();
    renderForm();

    await user.click(
      screen.getByRole("radio", { name: "Not interested → stop" }),
    );
    await user.selectOptions(screen.getByLabelText("Label"), "");
    await user.click(screen.getByRole("button", { name: "Record verdict" }));

    expect(
      await within(fieldOf(screen.getByLabelText("Label"))).findByRole("alert"),
    ).toHaveTextContent("Choose a label");
    expect(create).not.toHaveBeenCalled();
  });

  it("defaults the label from the verdict; the reviewer may choose uncertain", async () => {
    const user = userEvent.setup();
    renderForm();
    const label = screen.getByLabelText("Label");
    expect(label).toHaveValue("");

    await user.click(
      screen.getByRole("radio", { name: "Not interested → stop" }),
    );
    expect(label).toHaveValue("DISENGAGED");
    await user.click(
      screen.getByRole("radio", { name: "Interested → continue" }),
    );
    expect(label).toHaveValue("INTERESTED");
    await user.selectOptions(label, "UNCERTAIN");
    expect(label).toHaveValue("UNCERTAIN");
  });

  it("warns against pasting contact details under the note", () => {
    renderForm();

    expect(
      within(fieldOf(screen.getByLabelText("Note (optional)"))).getByText(
        NOTE_WARNING,
      ),
    ).toBeInTheDocument();
  });

  it("decides with the verdict, label and note, then marks what a verdict changes stale", async () => {
    create.mockResolvedValue({ success: true, data: REVIEW });
    const user = userEvent.setup();
    const { client, onRecorded } = renderForm();

    await user.click(
      screen.getByRole("radio", { name: "Not interested → stop" }),
    );
    await user.type(
      screen.getByLabelText("Note (optional)"),
      "  A yes to the time, not the offer.  ",
    );
    await user.click(screen.getByRole("button", { name: "Record verdict" }));

    await vi.waitFor(() => expect(onRecorded).toHaveBeenCalledWith(REVIEW));
    expect(create).toHaveBeenCalledWith(
      expect.objectContaining({
        body: {
          kind: "decide",
          decision_id: "d1",
          verdict: "not_interested",
          label: "DISENGAGED",
          note: "A yes to the time, not the offer.",
        },
      }),
    );
    for (const key of [QUEUE, SUMMARY, AUDIT_LOG, PAIR_STATUS]) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
  });

  it("shows the API's field error under the field it names", async () => {
    create.mockRejectedValue(
      refused("invalid_input", "The review is incomplete", [
        { field: "label", message: "A label is required to decide" },
      ]),
    );
    const user = userEvent.setup();
    const { onRecorded } = renderForm();

    await user.click(
      screen.getByRole("radio", { name: "Interested → continue" }),
    );
    await user.click(screen.getByRole("button", { name: "Record verdict" }));

    expect(
      await within(fieldOf(screen.getByLabelText("Label"))).findByRole("alert"),
    ).toHaveTextContent("A label is required to decide");
    expect(screen.getByTestId("review-notice")).toBeEmptyDOMElement();
    expect(onRecorded).not.toHaveBeenCalled();
  });

  it("says the decision changed when someone got there first, and reloads on request", async () => {
    create.mockRejectedValue(
      refused("decision_superseded", "The decision is no longer current"),
    );
    const user = userEvent.setup();
    const { client, onReload } = renderForm();

    await user.click(
      screen.getByRole("radio", { name: "Interested → continue" }),
    );
    await user.click(screen.getByRole("button", { name: "Record verdict" }));

    const notice = await screen.findByTestId("superseded-notice");
    expect(notice).toHaveTextContent("This decision changed; reload.");
    // Sending the same verdict again would only be refused again.
    expect(
      screen.getByRole("button", { name: "Record verdict" }),
    ).toBeDisabled();
    expect(client.getQueryState(QUEUE)?.isInvalidated).toBe(false);

    await user.click(within(notice).getByRole("button", { name: "Reload" }));

    expect(onReload).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("superseded-notice")).toBeNull();
  });

  it("shows any other refusal as the API words it", async () => {
    create.mockRejectedValue(
      refused("not_in_review", "The decision does not wait for review"),
    );
    const user = userEvent.setup();
    renderForm();

    await user.click(
      screen.getByRole("radio", { name: "Interested → continue" }),
    );
    await user.click(screen.getByRole("button", { name: "Record verdict" }));

    expect(await screen.findByTestId("review-notice")).toHaveTextContent(
      "The decision does not wait for review",
    );
    expect(screen.queryByTestId("superseded-notice")).toBeNull();
  });
});

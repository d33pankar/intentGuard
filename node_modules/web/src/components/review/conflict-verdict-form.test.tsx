import {
  auditEventsListQueryKey,
  customersGetQueryKey,
  identityConflictsGetQueryKey,
  identityConflictsListQueryKey,
  reviewsQueueConflictsQueryKey,
  reviewsSummaryQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { NOTE_WARNING, RESOLUTION_MAX_CHARS } from "@/lib/reviews";
import { ASHA, conflict } from "@/test/conflicts";

const create = vi.fn();
// The real query-key helpers stay: the cache is seeded with the keys other screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@intentguard/api-client")>()),
  reviewsCreateMutation: () => ({
    mutationFn: (options: unknown) => create(options),
  }),
}));

import { ConflictVerdictForm } from "./conflict-verdict-form";

/** What a resolution leaves stale on other screens: the conflict, its queue, the counts, the log. */
const CONFLICT_SCREENS = [
  identityConflictsGetQueryKey({ path: { conflict_id: "f1" } }),
  reviewsQueueConflictsQueryKey({ query: { q: ASHA.mid, limit: 50 } }),
  identityConflictsListQueryKey({ query: { status: "open" } }),
  reviewsSummaryQueryKey(),
  auditEventsListQueryKey({ query: { limit: 50 } }),
];
/** A resolution changes no customer: only a merge does. */
const CUSTOMER = customersGetQueryKey({ path: { mid: ASHA.mid } });

function renderForm() {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: 0 } },
  });
  for (const key of [...CONFLICT_SCREENS, CUSTOMER]) {
    client.setQueryData(key, { data: null });
  }
  const onReload = vi.fn();
  render(
    <QueryClientProvider client={client}>
      <ConflictVerdictForm conflict={conflict()} onReload={onReload} />
    </QueryClientProvider>,
  );
  return { client, onReload };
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

const submit = () => screen.getByRole("button", { name: "Record verdict" });

describe("ConflictVerdictForm", () => {
  beforeEach(() => {
    create.mockReset();
  });

  it("asks for a verdict before calling the API", async () => {
    const user = userEvent.setup();
    renderForm();

    await user.click(submit());

    expect(await screen.findByText("Choose a verdict")).toBeInTheDocument();
    expect(create).not.toHaveBeenCalled();
  });

  it("asks for the survivor only for the same customer, and requires one then", async () => {
    const user = userEvent.setup();
    renderForm();
    expect(screen.queryByLabelText("Survivor")).toBeNull();

    await user.click(screen.getByRole("radio", { name: "Same customer" }));
    const survivor = screen.getByLabelText("Survivor");
    // Every candidate, by MID and name.
    expect(
      within(survivor)
        .getAllByRole("option")
        .map((option) => option.textContent),
    ).toEqual([
      "Choose the survivor…",
      "MID-000007 · Asha",
      "MID-000008 · Asha K",
    ]);
    await user.click(submit());

    expect(
      await within(fieldOf(survivor)).findByRole("alert"),
    ).toHaveTextContent("Choose the customer that survives");
    expect(create).not.toHaveBeenCalled();

    await user.click(
      screen.getByRole("radio", { name: "Different customers" }),
    );
    expect(screen.queryByLabelText("Survivor")).toBeNull();
  });

  it("resolves as the same customer with the survivor and the note, then marks the conflict's screens stale", async () => {
    create.mockResolvedValue({ success: true, data: { id: "r1" } });
    const user = userEvent.setup();
    const { client } = renderForm();

    await user.click(screen.getByRole("radio", { name: "Same customer" }));
    await user.selectOptions(screen.getByLabelText("Survivor"), ASHA.mid);
    await user.type(
      screen.getByLabelText("Note (optional)"),
      "  Same person; a new email.  ",
    );
    await user.click(submit());

    await vi.waitFor(() =>
      expect(create).toHaveBeenCalledWith(
        expect.objectContaining({
          body: {
            kind: "conflict",
            conflict_id: "f1",
            verdict: "same_customer",
            survivor_mid: ASHA.mid,
            note: "Same person; a new email.",
          },
        }),
      ),
    );
    await vi.waitFor(() => {
      for (const key of CONFLICT_SCREENS) {
        expect(client.getQueryState(key)?.isInvalidated).toBe(true);
      }
    });
    expect(client.getQueryState(CUSTOMER)?.isInvalidated).toBe(false);
    // Recorded: nothing more to send while the page reads the conflict again.
    expect(submit()).toBeDisabled();
  });

  it("names no survivor for the other verdicts, even one chosen before", async () => {
    create.mockResolvedValue({ success: true, data: { id: "r1" } });
    const user = userEvent.setup();
    renderForm();

    await user.click(screen.getByRole("radio", { name: "Same customer" }));
    await user.selectOptions(screen.getByLabelText("Survivor"), ASHA.mid);
    await user.click(screen.getByRole("radio", { name: "Not actionable" }));
    await user.click(submit());

    await vi.waitFor(() =>
      expect(create).toHaveBeenCalledWith(
        expect.objectContaining({
          body: {
            kind: "conflict",
            conflict_id: "f1",
            verdict: "not_actionable",
            survivor_mid: null,
            note: "",
          },
        }),
      ),
    );
  });

  it("keeps a note within what the conflict's resolution holds, and warns against contact details", async () => {
    const user = userEvent.setup();
    renderForm();
    const note = screen.getByLabelText("Note (optional)");
    expect(
      within(fieldOf(note)).getByText(new RegExp(NOTE_WARNING)),
    ).toBeVisible();

    await user.click(
      screen.getByRole("radio", { name: "Different customers" }),
    );
    await user.click(note);
    await user.paste("x".repeat(RESOLUTION_MAX_CHARS + 1));
    await user.click(submit());

    expect(await within(fieldOf(note)).findByRole("alert")).toHaveTextContent(
      "A note is at most 500 characters",
    );
    expect(create).not.toHaveBeenCalled();
  });

  it("shows the API's field error under the field it names", async () => {
    create.mockRejectedValue(
      refused("invalid_input", "The verdict is incomplete", [
        {
          field: "body.survivor_mid",
          message: "The survivor must be one of the candidates",
        },
      ]),
    );
    const user = userEvent.setup();
    renderForm();

    await user.click(screen.getByRole("radio", { name: "Same customer" }));
    await user.selectOptions(screen.getByLabelText("Survivor"), ASHA.mid);
    await user.click(submit());

    expect(
      await within(fieldOf(screen.getByLabelText("Survivor"))).findByRole(
        "alert",
      ),
    ).toHaveTextContent("The survivor must be one of the candidates");
    expect(screen.getByTestId("conflict-notice")).toBeEmptyDOMElement();
  });

  it("says when someone resolved the conflict first, and reloads on request", async () => {
    create.mockRejectedValue(
      refused("conflict_already_resolved", "The conflict is already resolved"),
    );
    const user = userEvent.setup();
    const { client, onReload } = renderForm();

    await user.click(
      screen.getByRole("radio", { name: "Different customers" }),
    );
    await user.click(submit());

    const notice = await screen.findByTestId("conflict-resolved-notice");
    expect(notice).toHaveTextContent(
      "Someone resolved this conflict meanwhile; reload.",
    );
    // Sending a verdict again would only be refused again.
    expect(submit()).toBeDisabled();
    expect(client.getQueryState(CONFLICT_SCREENS[0])?.isInvalidated).toBe(
      false,
    );

    await user.click(within(notice).getByRole("button", { name: "Reload" }));

    expect(onReload).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("conflict-resolved-notice")).toBeNull();
  });

  it("shows any other refusal as the API words it", async () => {
    create.mockRejectedValue(
      refused("permission_denied", "You may not record verdicts"),
    );
    const user = userEvent.setup();
    renderForm();

    await user.click(screen.getByRole("radio", { name: "Not actionable" }));
    await user.click(submit());

    expect(await screen.findByTestId("conflict-notice")).toHaveTextContent(
      "You may not record verdicts",
    );
    expect(screen.queryByTestId("conflict-resolved-notice")).toBeNull();
  });
});

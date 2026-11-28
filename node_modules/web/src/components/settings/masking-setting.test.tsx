import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));
const updateOrganization = vi.fn();
vi.mock("@intentguard/api-client", () => ({
  orgsUpdateMutation: () => ({
    mutationFn: (options: unknown) => updateOrganization(options),
  }),
}));

import { MaskingSetting } from "./masking-setting";

/** The settings audit log, cached under the trail's operation id. */
const AUDIT_LOG = [{ _id: "auditEventsList", query: { limit: 50 } }];
/** The queue counts behind the sidebar badge, which every organization update marks stale. */
const QUEUE_COUNTS = [{ _id: "reviewsSummary" }];

const REFUSED = {
  success: false,
  error: {
    code: "forbidden",
    title: "Forbidden",
    detail: "Only owners and admins can change the organization",
  },
};

function renderSetting({ maskPii = false, canManage = true } = {}) {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: 0 } },
  });
  client.setQueryData(AUDIT_LOG, { pages: [], pageParams: [] });
  client.setQueryData(QUEUE_COUNTS, { data: null });
  render(
    <QueryClientProvider client={client}>
      <MaskingSetting maskPii={maskPii} canManage={canManage} />
    </QueryClientProvider>,
  );
  return client;
}

/** The organization as the API returns it after the update. */
function saved(maskPii: boolean) {
  return { success: true, data: { mask_pii: maskPii } };
}

const SWITCH_NAME = "Mask phones and emails in new text";
const toggle = () => screen.getByRole("switch", { name: SWITCH_NAME });
/** The switch behind the open dialog, which is modal: the page is hidden from assistive tech. */
const toggleBehindDialog = () =>
  screen.getByRole("switch", { name: SWITCH_NAME, hidden: true });

async function askToTurnOn(user: ReturnType<typeof userEvent.setup>) {
  await user.click(toggle());
  return screen.findByTestId("masking-dialog");
}

describe("MaskingSetting", () => {
  beforeEach(() => {
    refresh.mockReset();
    updateOrganization.mockReset();
  });

  it("asks before turning masking on: new text only, stored text kept as it is, no way back", async () => {
    const user = userEvent.setup();
    renderSetting();

    const dialog = await askToTurnOn(user);

    expect(
      within(dialog).getByRole("heading", { name: "Turn on masking?" }),
    ).toBeInTheDocument();
    expect(dialog).toHaveTextContent(
      "new transcripts, review notes and override reasons",
    );
    expect(dialog).toHaveTextContent("Text already stored is not rewritten.");
    expect(dialog).toHaveTextContent(
      "Masked text cannot be restored, even if masking is turned off later.",
    );
    expect(updateOrganization).not.toHaveBeenCalled();
    expect(toggleBehindDialog()).toHaveAttribute("aria-checked", "false");
  });

  it("turns masking on once confirmed, renders the page again and marks what an update leaves stale", async () => {
    updateOrganization.mockResolvedValue(saved(true));
    const user = userEvent.setup();
    const client = renderSetting();
    const dialog = await askToTurnOn(user);

    await user.click(
      within(dialog).getByRole("button", { name: "Turn on masking" }),
    );

    await vi.waitFor(() =>
      expect(screen.queryByTestId("masking-dialog")).toBeNull(),
    );
    expect(updateOrganization).toHaveBeenCalledTimes(1);
    expect(updateOrganization.mock.calls[0][0].body).toEqual({
      mask_pii: true,
    });
    expect(toggle()).toHaveAttribute("aria-checked", "true");
    expect(screen.getByText(/^Masking is on/)).toBeInTheDocument();
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(client.getQueryState(AUDIT_LOG)?.isInvalidated).toBe(true);
    expect(client.getQueryState(QUEUE_COUNTS)?.isInvalidated).toBe(true);
  });

  it("leaves masking off and asks the API nothing when the dialog is cancelled", async () => {
    const user = userEvent.setup();
    const client = renderSetting();
    const dialog = await askToTurnOn(user);

    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));

    await vi.waitFor(() =>
      expect(screen.queryByTestId("masking-dialog")).toBeNull(),
    );
    expect(updateOrganization).not.toHaveBeenCalled();
    expect(toggle()).toHaveAttribute("aria-checked", "false");
    expect(refresh).not.toHaveBeenCalled();
    expect(client.getQueryState(AUDIT_LOG)?.isInvalidated).toBe(false);
  });

  it("turns masking off without asking", async () => {
    updateOrganization.mockResolvedValue(saved(false));
    const user = userEvent.setup();
    const client = renderSetting({ maskPii: true });
    expect(toggle()).toHaveAttribute("aria-checked", "true");

    await user.click(toggle());

    await vi.waitFor(() =>
      expect(toggle()).toHaveAttribute("aria-checked", "false"),
    );
    expect(screen.queryByTestId("masking-dialog")).toBeNull();
    expect(updateOrganization).toHaveBeenCalledTimes(1);
    expect(updateOrganization.mock.calls[0][0].body).toEqual({
      mask_pii: false,
    });
    expect(screen.getByText(/^Masking is off/)).toBeInTheDocument();
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(client.getQueryState(AUDIT_LOG)?.isInvalidated).toBe(true);
  });

  it("shows a refusal in the dialog and leaves masking off", async () => {
    updateOrganization.mockRejectedValue(REFUSED);
    const user = userEvent.setup();
    const client = renderSetting();
    const dialog = await askToTurnOn(user);

    await user.click(
      within(dialog).getByRole("button", { name: "Turn on masking" }),
    );

    expect(
      await within(dialog).findByText(
        "Only owners and admins can change the organization",
      ),
    ).toBeInTheDocument();
    expect(screen.getByTestId("masking-dialog")).toBeInTheDocument();
    expect(toggleBehindDialog()).toHaveAttribute("aria-checked", "false");
    expect(refresh).not.toHaveBeenCalled();
    expect(client.getQueryState(AUDIT_LOG)?.isInvalidated).toBe(false);
  });

  it("starts the dialog over each time it opens", async () => {
    updateOrganization.mockRejectedValue(REFUSED);
    const user = userEvent.setup();
    renderSetting();
    let dialog = await askToTurnOn(user);
    await user.click(
      within(dialog).getByRole("button", { name: "Turn on masking" }),
    );
    await within(dialog).findByText(
      "Only owners and admins can change the organization",
    );

    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await vi.waitFor(() =>
      expect(screen.queryByTestId("masking-dialog")).toBeNull(),
    );
    dialog = await askToTurnOn(user);

    expect(within(dialog).getByTestId("masking-notice")).toBeEmptyDOMElement();
  });

  it("says why turning masking off was refused, and leaves it on", async () => {
    updateOrganization.mockRejectedValue(REFUSED);
    const user = userEvent.setup();
    renderSetting({ maskPii: true });

    await user.click(toggle());

    expect(
      await screen.findByText(
        "Only owners and admins can change the organization",
      ),
    ).toBeInTheDocument();
    expect(toggle()).toHaveAttribute("aria-checked", "true");
    expect(refresh).not.toHaveBeenCalled();
  });

  it("shows a member who may not change the organization the setting, read only", () => {
    renderSetting({ maskPii: true, canManage: false });

    expect(toggle()).toHaveAttribute("aria-checked", "true");
    expect(toggle()).toHaveAttribute("aria-disabled", "true");
  });
});

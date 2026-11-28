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

import { ReviewSettingsForm } from "./review-settings-form";

/** The settings audit log, cached under the trail's operation id. */
const AUDIT_LOG = [{ _id: "auditEventsList", query: { limit: 50 } }];
/** The queue counts behind the sidebar badge: a new SLA moves the overdue count. */
const QUEUE_COUNTS = [{ _id: "reviewsSummary" }];

function renderForm({
  reviewSlaHours = 48 as number | null,
  trainingConsent = false,
  dataOrigin = "real",
  canManage = true,
} = {}) {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: 0 } },
  });
  client.setQueryData(AUDIT_LOG, { pages: [], pageParams: [] });
  client.setQueryData(QUEUE_COUNTS, { data: null });
  render(
    <QueryClientProvider client={client}>
      <ReviewSettingsForm
        reviewSlaHours={reviewSlaHours}
        trainingConsent={trainingConsent}
        dataOrigin={dataOrigin}
        canManage={canManage}
      />
    </QueryClientProvider>,
  );
  return client;
}

const sla = () => screen.getByLabelText("Review SLA (hours)");
const consent = () =>
  screen.getByRole("checkbox", {
    name: "Labelled examples may be used to train models",
  });
const origin = () => screen.getByLabelText("Data origin");
const save = () => screen.getByRole("button", { name: "Save review settings" });

describe("ReviewSettingsForm", () => {
  beforeEach(() => {
    refresh.mockReset();
    updateOrganization.mockReset();
    updateOrganization.mockResolvedValue({ success: true, data: null });
  });

  it("starts from the organization's current settings", () => {
    renderForm({
      reviewSlaHours: null,
      trainingConsent: true,
      dataOrigin: "synthetic",
    });

    // No SLA reads as an empty field.
    expect(sla()).toHaveValue(null);
    expect(consent()).toHaveAttribute("aria-checked", "true");
    expect(origin()).toHaveValue("synthetic");
  });

  it("saves only the three review fields, renders the page again and marks the audit log and the queue stale", async () => {
    const user = userEvent.setup();
    const client = renderForm();

    await user.clear(sla());
    await user.type(sla(), "24");
    await user.click(consent());
    await user.selectOptions(origin(), "synthetic");
    await user.click(save());

    expect(await screen.findByText("Saved.")).toBeInTheDocument();
    expect(updateOrganization).toHaveBeenCalledTimes(1);
    expect(updateOrganization.mock.calls[0][0].body).toEqual({
      review_sla_hours: 24,
      training_consent: true,
      data_origin: "synthetic",
    });
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(client.getQueryState(AUDIT_LOG)?.isInvalidated).toBe(true);
    expect(client.getQueryState(QUEUE_COUNTS)?.isInvalidated).toBe(true);
  });

  it("sends 0 for an empty SLA: the organization keeps none", async () => {
    const user = userEvent.setup();
    renderForm();

    await user.clear(sla());
    await user.click(save());

    await vi.waitFor(() => expect(updateOrganization).toHaveBeenCalled());
    expect(updateOrganization.mock.calls[0][0].body).toEqual({
      review_sla_hours: 0,
      training_consent: false,
      data_origin: "real",
    });
  });

  it("refuses more hours than the API allows before asking it", async () => {
    const user = userEvent.setup();
    renderForm();

    await user.clear(sla());
    await user.type(sla(), "721");
    await user.click(save());

    const field = sla().closest('[data-slot="field"]') as HTMLElement;
    expect(await within(field).findByRole("alert")).toHaveTextContent(
      "At most 720 hours (30 days)",
    );
    expect(updateOrganization).not.toHaveBeenCalled();
  });

  it("shows the API's field error under its field and leaves the audit log as it was", async () => {
    updateOrganization.mockRejectedValue({
      success: false,
      error: {
        code: "invalid_input",
        title: "Invalid input",
        detail: "Invalid input",
        fields: [
          {
            field: "body.payload.review_sla_hours",
            message: "Input should be less than or equal to 720",
          },
        ],
      },
    });
    const user = userEvent.setup();
    const client = renderForm();

    await user.click(save());

    const field = sla().closest('[data-slot="field"]') as HTMLElement;
    expect(await within(field).findByRole("alert")).toHaveTextContent(
      "Input should be less than or equal to 720",
    );
    expect(refresh).not.toHaveBeenCalled();
    expect(client.getQueryState(AUDIT_LOG)?.isInvalidated).toBe(false);
  });

  it("says why a save was refused", async () => {
    updateOrganization.mockRejectedValue({
      success: false,
      error: {
        code: "forbidden",
        title: "Forbidden",
        detail: "Only owners and admins can change the organization",
      },
    });
    const user = userEvent.setup();
    renderForm();

    await user.click(save());

    expect(
      await screen.findByText(
        "Only owners and admins can change the organization",
      ),
    ).toBeInTheDocument();
  });

  it("shows a member who may not change the organization its settings, read only", () => {
    renderForm({ canManage: false });

    expect(sla()).toBeDisabled();
    expect(origin()).toBeDisabled();
    expect(consent()).toHaveAttribute("aria-disabled", "true");
    expect(save()).toBeDisabled();
  });
});

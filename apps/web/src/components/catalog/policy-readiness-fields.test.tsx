import type { PolicyOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { policiesCreate } = vi.hoisted(() => ({ policiesCreate: vi.fn() }));
vi.mock("@intentguard/api-client", () => ({
  policiesCreateMutation: () => ({
    mutationFn: (options: unknown) => policiesCreate(options),
  }),
  // No model is named, so the form reads neither a model nor its runs.
  modelsGetOptions: () => ({ queryKey: ["model"], queryFn: vi.fn() }),
  experimentRunsListOptions: () => ({ queryKey: ["runs"], queryFn: vi.fn() }),
  experimentRunsGetOptions: () => ({ queryKey: ["run"], queryFn: vi.fn() }),
}));

import {
  CUTOFF_HOURS_RULE,
  MIN_CHANNELS_RULE,
  readinessBody,
  storedReadiness,
} from "./policy-readiness-fields";
import { PolicyVersionForm } from "./policy-version-form";

/** A version that waits for two channels, at most a day. */
const CURRENT: PolicyOut = {
  id: "p1",
  campaign_id: "c1",
  version: 1,
  threshold: 0.5,
  review_low: 0.4,
  review_high: 0.6,
  cost_false_stop: 1,
  cost_false_continue: 1,
  fusion: "average",
  config: {},
  note: "",
  created_by: null,
  created_at: "2026-11-22T00:00:00Z",
  model_version: null,
  score_kind: "raw",
  cost_review: 0,
  source_run_id: null,
  channel_weights: {},
  expected_channels: [],
  within_channel: "latest",
  review_on_conflict: true,
  min_channels: 2,
  cutoff_hours: 24,
  learned: null,
};

function renderForm(
  current: PolicyOut | null = CURRENT,
  windowed = true,
): void {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: 0 } },
  });
  render(
    <QueryClientProvider client={client}>
      <PolicyVersionForm
        campaignId="c1"
        windowed={windowed}
        current={current ?? undefined}
      />
    </QueryClientProvider>,
  );
}

const save = () => screen.getByRole("button", { name: /save as new version/i });
const channels = () => screen.getByLabelText("Channels needed before deciding");
const cutoff = () => screen.getByLabelText("Decide anyway after (hours)");

/** The readiness the form posted last. */
function posted(): { min_channels: unknown; cutoff_hours: unknown } {
  const [options] = policiesCreate.mock.calls.at(-1) ?? [];
  const body = (options as { body: Record<string, unknown> }).body;
  return { min_channels: body.min_channels, cutoff_hours: body.cutoff_hours };
}

describe("PolicyReadinessFields", () => {
  beforeEach(() => {
    policiesCreate.mockReset();
    policiesCreate.mockResolvedValue({ success: true, data: { version: 2 } });
  });

  it("prefills a windowed campaign's readiness, says what it does, and keeps it on an unchanged save", async () => {
    const user = userEvent.setup();
    renderForm();

    expect(channels()).toHaveValue(2);
    expect(cutoff()).toHaveValue(24);
    const readiness = screen.getByTestId("policy-readiness");
    expect(readiness).toHaveTextContent(
      "The window waits for this many channels with a usable score, or until this many hours after its first communication arrived",
    );
    expect(readiness).toHaveTextContent("An opt-out never waits");
    await user.click(save());

    await vi.waitFor(() => expect(policiesCreate).toHaveBeenCalled());
    expect(posted()).toEqual({ min_channels: 2, cutoff_hours: 24 });
  });

  it("sends what the member entered, as numbers", async () => {
    const user = userEvent.setup();
    renderForm();
    await user.clear(channels());
    await user.type(channels(), "4");
    await user.clear(cutoff());
    await user.type(cutoff(), "720");
    await user.click(save());

    await vi.waitFor(() => expect(policiesCreate).toHaveBeenCalled());
    expect(posted()).toEqual({ min_channels: 4, cutoff_hours: 720 });
  });

  it("starts a campaign's first version from the API's defaults", async () => {
    const user = userEvent.setup();
    renderForm(null);

    expect(channels()).toHaveValue(1);
    expect(cutoff()).toHaveValue(72);
    await user.click(save());

    await vi.waitFor(() => expect(policiesCreate).toHaveBeenCalled());
    expect(posted()).toEqual({ min_channels: 1, cutoff_hours: 72 });
  });

  it.each([
    ["0", "1"],
    ["5", "1"],
    ["1.5", "1"],
    ["", "1"],
  ])("refuses %s channels before calling the API", async (value) => {
    const user = userEvent.setup();
    renderForm();
    await user.clear(channels());
    if (value) {
      await user.type(channels(), value);
    }
    await user.click(save());

    expect(await screen.findByRole("alert")).toHaveTextContent(
      MIN_CHANNELS_RULE,
    );
    expect(channels()).toHaveAttribute("aria-invalid", "true");
    expect(policiesCreate).not.toHaveBeenCalled();
  });

  it.each([
    "0",
    "721",
    "2.5",
    "",
  ])("refuses a cutoff of %s hours before calling the API", async (value) => {
    const user = userEvent.setup();
    renderForm();
    await user.clear(cutoff());
    if (value) {
      await user.type(cutoff(), value);
    }
    await user.click(save());

    expect(await screen.findByRole("alert")).toHaveTextContent(
      CUTOFF_HOURS_RULE,
    );
    expect(cutoff()).toHaveAttribute("aria-invalid", "true");
    expect(policiesCreate).not.toHaveBeenCalled();
  });

  it.each([
    ["min_channels", "Channels needed before deciding"],
    ["cutoff_hours", "Decide anyway after (hours)"],
  ])("shows the API's refusal of %s on its field", async (field, label) => {
    policiesCreate.mockRejectedValue({
      success: false,
      error: {
        code: "invalid_input",
        title: "Invalid input",
        detail: "The cutoff cannot be used",
        fields: [{ field: `body.payload.${field}`, message: "out of bounds" }],
      },
    });
    const user = userEvent.setup();
    renderForm();
    await user.click(save());

    const input = screen.getByLabelText(label);
    await vi.waitFor(() =>
      expect(input).toHaveAttribute("aria-invalid", "true"),
    );
    expect(
      within(input.closest("[data-slot=field]") as HTMLElement).getByRole(
        "alert",
      ),
    ).toHaveTextContent("out of bounds");
  });

  it("shows a per-communication campaign neither field, and sends its stored readiness unchanged", async () => {
    const user = userEvent.setup();
    renderForm(CURRENT, false);

    expect(screen.queryByTestId("policy-readiness")).toBeNull();
    expect(
      screen.queryByLabelText("Channels needed before deciding"),
    ).toBeNull();
    expect(screen.getByTestId("policy-fusion-scope")).toHaveTextContent(
      "nor how many it waits for",
    );
    await user.click(save());

    await vi.waitFor(() => expect(policiesCreate).toHaveBeenCalled());
    expect(posted()).toEqual({ min_channels: 2, cutoff_hours: 24 });
  });

  it("keeps the stored readiness for a per-communication campaign whatever the values say", () => {
    expect(
      readinessBody({ min_channels: 3, cutoff_hours: 5 }, CURRENT, false),
    ).toEqual({ min_channels: 2, cutoff_hours: 24 });
    expect(
      readinessBody({ min_channels: 3, cutoff_hours: 5 }, CURRENT, true),
    ).toEqual({ min_channels: 3, cutoff_hours: 5 });
    expect(storedReadiness(undefined)).toEqual({
      min_channels: 1,
      cutoff_hours: 72,
    });
  });
});

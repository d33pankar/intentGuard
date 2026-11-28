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

import { fusionDefaults } from "./policy-fusion-fields";
import { PolicyVersionForm } from "./policy-version-form";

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
  min_channels: 1,
  cutoff_hours: 72,
  learned: null,
};

function renderForm(
  current: PolicyOut | undefined = CURRENT,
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
        current={current}
      />
    </QueryClientProvider>,
  );
}

const save = () => screen.getByRole("button", { name: /save as new version/i });

/** The body the form posted last. */
function posted(): Record<string, unknown> {
  const [options] = policiesCreate.mock.calls.at(-1) ?? [];
  return (options as { body: Record<string, unknown> }).body;
}

describe("PolicyFusionFields", () => {
  beforeEach(() => {
    policiesCreate.mockReset();
    policiesCreate.mockResolvedValue({ success: true, data: { version: 2 } });
  });

  /** A refusal of the API's, naming `field`. */
  function refusal(field: string, message: string) {
    return {
      success: false,
      error: {
        code: "invalid_input",
        title: "Invalid input",
        detail: "The policy version cannot be used",
        fields: [{ field, message }],
      },
    };
  }

  /** A weighted, mean, conflict-off version, as stored: two channels named. */
  const STORED: PolicyOut = {
    ...CURRENT,
    fusion: "weighted",
    channel_weights: { call: 2, form: 0 },
    expected_channels: ["form", "email"],
    within_channel: "mean",
    review_on_conflict: false,
  };

  /** The fusion fields of a version as sent or stored. */
  const fusionOf = (body: Partial<PolicyOut> | Record<string, unknown>) => ({
    fusion: body.fusion,
    channel_weights: body.channel_weights,
    expected_channels: body.expected_channels,
    within_channel: body.within_channel,
    review_on_conflict: body.review_on_conflict,
  });

  it("offers average and weighted only, and sends no weights for average", async () => {
    const user = userEvent.setup();
    renderForm();
    const fusion = screen.getByLabelText(/fusion/i);

    expect(
      within(fusion)
        .getAllByRole("option")
        .map((o) => o.getAttribute("value")),
    ).toEqual(["average", "weighted"]);
    expect(screen.queryByTestId("policy-weights")).toBeNull();
    expect(screen.getByTestId("policy-fusion-scope")).toHaveTextContent(
      "This campaign decides once per window over every channel it heard from there.",
    );

    await user.click(save());
    await vi.waitFor(() => expect(policiesCreate).toHaveBeenCalled());
    expect(posted()).toMatchObject({
      fusion: "average",
      channel_weights: {},
      expected_channels: [],
      within_channel: "latest",
      review_on_conflict: true,
    });
  });

  it("prefills a weighted version's weights, expected channels, rule and switch, and sends them", async () => {
    const user = userEvent.setup();
    renderForm(STORED);

    // A channel the version does not name weighs 1.
    expect(screen.getByLabelText("Call weight")).toHaveValue(2);
    expect(screen.getByLabelText("Email weight")).toHaveValue(1);
    expect(screen.getByLabelText("Chat weight")).toHaveValue(1);
    expect(screen.getByLabelText("Feedback form weight")).toHaveValue(0);
    expect(screen.getByRole("checkbox", { name: "Email" })).toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Feedback form" }),
    ).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Call" })).not.toBeChecked();
    expect(screen.getByLabelText("Within a channel")).toHaveValue("mean");
    const conflict = screen.getByRole("checkbox", {
      name: "Send conflicting channels to review",
    });
    expect(conflict).not.toBeChecked();

    await user.clear(screen.getByLabelText("Email weight"));
    await user.type(screen.getByLabelText("Email weight"), "0.5");
    await user.click(screen.getByRole("checkbox", { name: "Call" }));
    await user.click(conflict);
    await user.click(save());

    await vi.waitFor(() => expect(policiesCreate).toHaveBeenCalled());
    expect(fusionOf(posted())).toEqual({
      fusion: "weighted",
      // The stored channels and the changed one; chat stays unnamed, at 1.
      channel_weights: { call: 2, email: 0.5, form: 0 },
      // The stored order kept, the new channel after it.
      expected_channels: ["form", "email", "call"],
      within_channel: "mean",
      review_on_conflict: true,
    });
  });

  it("sends a stored weighted, mean, conflict-off version back unchanged when nothing is edited", async () => {
    const user = userEvent.setup();
    renderForm(STORED);
    await user.click(save());

    await vi.waitFor(() => expect(policiesCreate).toHaveBeenCalled());
    expect(fusionOf(posted())).toEqual(fusionOf(STORED));
  });

  it("keeps a version's source run and its fusion fields on an unchanged save", async () => {
    const user = userEvent.setup();
    renderForm({ ...STORED, source_run_id: "r-thresh" });
    await user.click(save());

    await vi.waitFor(() => expect(policiesCreate).toHaveBeenCalled());
    expect(posted().source_run_id).toBe("r-thresh");
    expect(fusionOf(posted())).toEqual(fusionOf(STORED));
  });

  it("saves under average with a bad weight left hidden, sending the stored weights", async () => {
    const user = userEvent.setup();
    renderForm(STORED);
    await user.clear(screen.getByLabelText("Chat weight"));
    await user.type(screen.getByLabelText("Chat weight"), "-1");
    await user.selectOptions(screen.getByLabelText(/fusion/i), "average");
    expect(screen.queryByTestId("policy-weights")).toBeNull();
    await user.click(save());

    await vi.waitFor(() => expect(policiesCreate).toHaveBeenCalled());
    expect(posted()).toMatchObject({
      fusion: "average",
      channel_weights: { call: 2, form: 0 },
    });
  });

  it("refuses a blank weight, never reading it as 0, and one over a million", async () => {
    const user = userEvent.setup();
    renderForm(STORED);
    await user.clear(screen.getByLabelText("Email weight"));
    await user.clear(screen.getByLabelText("Chat weight"));
    await user.type(screen.getByLabelText("Chat weight"), "1000001");
    await user.click(save());

    const alerts = await within(
      screen.getByTestId("policy-weights"),
    ).findAllByRole("alert");
    expect(alerts.map((a) => a.textContent)).toEqual([
      "Give the Email weight (1 counts it as much as the others)",
      "The Chat weight is at most 1,000,000",
    ]);
    expect(policiesCreate).not.toHaveBeenCalled();
  });

  it("shows the weights once weighted is chosen, and refuses them all at 0 before calling the API", async () => {
    const user = userEvent.setup();
    renderForm();
    await user.selectOptions(screen.getByLabelText(/fusion/i), "weighted");

    const weights = screen.getByTestId("policy-weights");
    for (const label of [
      "Call weight",
      "Email weight",
      "Chat weight",
      "Feedback form weight",
    ]) {
      const field = within(weights).getByLabelText(label);
      await user.clear(field);
      await user.type(field, "0");
    }
    await user.click(save());

    expect(await within(weights).findByRole("alert")).toHaveTextContent(
      "The weights cannot all be 0",
    );
    expect(policiesCreate).not.toHaveBeenCalled();
  });

  it("refuses a negative weight before calling the API", async () => {
    const user = userEvent.setup();
    renderForm({ ...CURRENT, fusion: "weighted" });
    await user.clear(screen.getByLabelText("Chat weight"));
    await user.type(screen.getByLabelText("Chat weight"), "-1");
    await user.click(save());

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The Chat weight is 0 or more",
    );
    expect(policiesCreate).not.toHaveBeenCalled();
  });

  it("shows the API's refusal of the weights on the weights", async () => {
    policiesCreate.mockRejectedValue(
      refusal("channel_weights", "the weights cannot all be 0"),
    );
    const user = userEvent.setup();
    renderForm({ ...CURRENT, fusion: "weighted" });
    await user.click(save());

    expect(
      await within(screen.getByTestId("policy-weights")).findByRole("alert"),
    ).toHaveTextContent("the weights cannot all be 0");
  });

  it("shows the API's refusal of the fusion on the Fusion select", async () => {
    policiesCreate.mockRejectedValue({
      success: false,
      error: {
        code: "invalid_input",
        title: "Invalid input",
        detail: "Unknown fusion",
        fields: [{ field: "fusion", message: "average or weighted" }],
      },
    });
    const user = userEvent.setup();
    renderForm();
    await user.click(save());

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "average or weighted",
    );
    expect(screen.getByLabelText(/fusion/i)).toHaveAttribute(
      "aria-invalid",
      "true",
    );
  });

  it("refuses a weight between 0 and 0.000001 before calling the API, and takes 0 and the floor", async () => {
    const user = userEvent.setup();
    renderForm(STORED);
    await user.clear(screen.getByLabelText("Email weight"));
    await user.type(screen.getByLabelText("Email weight"), "0.0000005");
    await user.click(save());

    expect(
      await within(screen.getByTestId("policy-weights")).findByRole("alert"),
    ).toHaveTextContent("The Email weight is 0, or at least 0.000001");
    expect(policiesCreate).not.toHaveBeenCalled();

    await user.clear(screen.getByLabelText("Email weight"));
    await user.type(screen.getByLabelText("Email weight"), "0.000001");
    await user.click(save());
    await vi.waitFor(() => expect(policiesCreate).toHaveBeenCalled());
    expect(posted().channel_weights).toEqual({
      call: 2,
      email: 0.000001,
      form: 0,
    });
  });

  it("shows the API's refusal of a weight under the floor on that channel, by the field or by its message", async () => {
    const user = userEvent.setup();
    renderForm(STORED);
    policiesCreate.mockRejectedValueOnce(
      refusal(
        "channel_weights",
        "the weight of chat must be 0 or a number from 1e-06 to 1e+06",
      ),
    );
    await user.click(save());

    await vi.waitFor(() =>
      expect(screen.getByLabelText("Chat weight")).toHaveAttribute(
        "aria-invalid",
        "true",
      ),
    );
    expect(screen.getByRole("alert")).toHaveTextContent(
      "the weight of chat must be 0 or a number from 1e-06 to 1e+06",
    );
  });

  it("shows the API's refusal of one channel's weight on that channel", async () => {
    policiesCreate.mockRejectedValue(
      refusal(
        "body.channel_weights.call",
        "Input should be less than or equal to 1000000",
      ),
    );
    const user = userEvent.setup();
    renderForm(STORED);
    await user.click(save());

    await vi.waitFor(() =>
      expect(screen.getByLabelText("Call weight")).toHaveAttribute(
        "aria-invalid",
        "true",
      ),
    );
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Input should be less than or equal to 1000000",
    );
  });

  it.each([
    [
      "expected_channels",
      "a channel is expected once",
      "policy-expected-channels",
    ],
    ["within_channel", "latest or mean", null],
  ])("shows the API's refusal of %s on its field", async (field, message, testId) => {
    policiesCreate.mockRejectedValue(refusal(field, message));
    const user = userEvent.setup();
    renderForm(STORED);
    await user.click(save());

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(message);
    if (testId) {
      expect(screen.getByTestId(testId)).toContainElement(alert);
    } else {
      expect(screen.getByLabelText("Within a channel")).toHaveAttribute(
        "aria-invalid",
        "true",
      );
    }
  });

  it("shows a per-communication campaign no fusion controls, and sends its stored fields unchanged", async () => {
    const user = userEvent.setup();
    renderForm(STORED, false);

    expect(screen.getByTestId("policy-fusion-scope")).toHaveTextContent(
      "This campaign decides per communication, so it never reads how a window's channels are fused",
    );
    expect(screen.queryByLabelText(/fusion/i)).toBeNull();
    expect(screen.queryByTestId("policy-fusion-fields")).toBeNull();
    await user.click(save());

    await vi.waitFor(() => expect(policiesCreate).toHaveBeenCalled());
    expect(fusionOf(posted())).toEqual(fusionOf(STORED));
  });

  it("sends a per-communication campaign's stored learned fusion as average, how it fuses", async () => {
    const user = userEvent.setup();
    renderForm({ ...CURRENT, fusion: "learned" }, false);
    await user.click(save());

    await vi.waitFor(() => expect(policiesCreate).toHaveBeenCalled());
    expect(posted().fusion).toBe("average");
  });

  it("offers average for a version stored with learned, which fuses as average", () => {
    expect(fusionDefaults({ ...CURRENT, fusion: "learned" }).fusion).toBe(
      "average",
    );
    expect(fusionDefaults(undefined)).toEqual({
      fusion: "average",
      channel_weights: { call: 1, email: 1, chat: 1, form: 1 },
      expected_channels: [],
      within_channel: "latest",
      review_on_conflict: true,
    });
  });
});

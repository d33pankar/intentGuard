import type { ModelVersionOut, PolicyOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

/*
 * The policy form and slice 4.9's learned fusion: its numbers read-only,
 * `learned` offered only with them, an unchanged save that keeps them
 * verbatim, and "Fill from a run" from a fusion run, both methods.
 */

const { policiesCreate, modelsGet, runsList, runsGet } = vi.hoisted(() => ({
  policiesCreate: vi.fn(),
  modelsGet: vi.fn(),
  runsList: vi.fn(),
  runsGet: vi.fn(),
}));
vi.mock("@intentguard/api-client", () => ({
  policiesCreateMutation: () => ({
    mutationFn: (options: unknown) => policiesCreate(options),
  }),
  modelsGetOptions: (options: { path: { model_id: string } }) => ({
    queryKey: [{ _id: "modelsGet", path: options.path }],
    queryFn: () => modelsGet(options.path.model_id),
  }),
  experimentRunsListOptions: (options: { query: Record<string, unknown> }) => ({
    queryKey: [{ _id: "experimentRunsList", query: options.query }],
    queryFn: () => runsList(options.query),
  }),
  experimentRunsGetOptions: (options: { path: { run_id: string } }) => ({
    queryKey: [{ _id: "experimentRunsGet", path: options.path }],
    queryFn: () => runsGet(options.path.run_id),
  }),
}));

import {
  fusionRunDetail,
  learnedBlock,
  listedRun,
  runFusion,
  runPage,
  thresholdRunDetail,
} from "@/test/experiments";
import { builtin, calibration } from "@/test/models";
import { PolicyVersionForm } from "./policy-version-form";

const ACME = { id: "m3", name: "acme-tfidf", version: "v2", kind: "linear" };

const MODELS: ModelVersionOut[] = [
  {
    id: "m3",
    name: "acme-tfidf",
    label: "Acme TF-IDF",
    kind: "linear",
    version: "v2",
    description: "",
    status: "active",
    is_default: false,
    prompt_styles: [],
    default_prompt_style: "",
    created_at: "2026-10-30T10:00:00Z",
    family: "tfidf",
    owned: true,
    artifact_sha256: "",
    calibrated: true,
  },
];

/** A monthly campaign's version on the organization's model, fused by average. */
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
  model_version: ACME,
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

/** A version that fuses by the numbers a fusion run fitted, as the API serves it. */
const LEARNED: PolicyOut = {
  ...CURRENT,
  fusion: "learned",
  score_kind: "calibrated",
  source_run_id: "r-fusion-0001",
  // The stored block names its schema `schema`; `PolicyOut.learned` calls it `schema_version`.
  config: { learned: learnedBlock(), reviewed_by: "ops" },
  learned: {
    schema_version: 1,
    channels: ["call", "email", "form"],
    intercept: -1.25,
    score: { call: 2.5, email: 1.75, form: 0.5 },
    presence: { call: 0.1, email: -0.2, form: 0.05 },
    fitted_by: "r-fusion-0001",
  },
};

const FUSION_RUN = fusionRunDetail();
const THRESHOLD_RUN = thresholdRunDetail();
const LISTED = {
  threshold: [
    listedRun({
      id: THRESHOLD_RUN.id,
      name: THRESHOLD_RUN.name,
      kind: "threshold",
      registered_model: ACME,
      prompt_style: "",
      created_at: "2026-11-20T10:00:00Z",
    }),
  ],
  fusion: [
    listedRun({
      id: FUSION_RUN.id,
      name: FUSION_RUN.name,
      kind: "fusion",
      registered_model: ACME,
      prompt_style: "",
      created_at: "2026-11-23T10:00:00Z",
    }),
  ],
};

function renderForm(
  current: PolicyOut,
  { windowed = true, canResearch = true } = {},
) {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: 0 } },
  });
  const onCreated = vi.fn();
  render(
    <QueryClientProvider client={client}>
      <PolicyVersionForm
        campaignId="c1"
        windowed={windowed}
        current={current}
        models={MODELS}
        canResearch={canResearch}
        onCreated={onCreated}
      />
    </QueryClientProvider>,
  );
  return onCreated;
}

/** The body the form posted last. */
function posted(): Record<string, unknown> {
  const [options] = policiesCreate.mock.calls.at(-1) ?? [];
  return (options as { body: Record<string, unknown> }).body;
}

const status = () => screen.getByTestId("policy-source-status");
const fusionSelect = () => screen.getByLabelText("Fusion");
const optionsOf = (select: HTMLElement) =>
  within(select)
    .getAllByRole("option")
    .map((o) => o.getAttribute("value"));

/** Fills the form from the fusion run's choice `kind`. */
async function fillFromFusion(
  user: ReturnType<typeof userEvent.setup>,
  kind: "weighted" | "learned",
) {
  const run = await screen.findByLabelText("Run");
  await vi.waitFor(() =>
    expect(within(run).getAllByRole("option")).toHaveLength(3),
  );
  await user.selectOptions(run, FUSION_RUN.id);
  const choice = screen.getByLabelText("Choice");
  await vi.waitFor(() => expect(choice).not.toBeDisabled());
  await user.selectOptions(choice, kind);
  await user.click(screen.getByRole("button", { name: "Fill the numbers" }));
}

describe("PolicyVersionForm's learned fusion (slice 4.9)", () => {
  beforeEach(() => {
    policiesCreate.mockReset();
    policiesCreate.mockResolvedValue({ success: true, data: { version: 2 } });
    modelsGet.mockReset();
    modelsGet.mockImplementation(async (id: string) => ({
      success: true,
      data: builtin({ id, name: "acme-tfidf", calibrations: [calibration()] }),
    }));
    runsList.mockReset();
    runsList.mockImplementation(async (query: { kind: string }) =>
      runPage(query.kind === "fusion" ? LISTED.fusion : LISTED.threshold),
    );
    runsGet.mockReset();
    runsGet.mockImplementation(async (id: string) => ({
      success: true,
      data: id === FUSION_RUN.id ? FUSION_RUN : THRESHOLD_RUN,
    }));
  });

  it("shows a learned version's numbers read-only, never as fields to type", () => {
    renderForm(LEARNED, { canResearch: false });

    expect(fusionSelect()).toHaveValue("learned");
    expect(optionsOf(fusionSelect())).toEqual([
      "average",
      "weighted",
      "learned",
    ]);
    const numbers = screen.getByTestId("policy-learned");
    expect(within(numbers).getByTestId("learned-intercept")).toHaveTextContent(
      "-1.25",
    );
    expect(
      within(numbers)
        .getAllByTestId("learned-channel")
        .map((row) => row.textContent),
    ).toEqual(["Call2.50.1", "Email1.75-0.2", "Feedback form0.50.05"]);
    // Without research access the fitting run is named by its id, not linked.
    expect(within(numbers).getByTestId("learned-fitted-by")).toHaveTextContent(
      "run r-fusion",
    );
    expect(within(numbers).queryByRole("link")).toBeNull();
    expect(within(numbers).queryByRole("spinbutton")).toBeNull();
    expect(within(numbers).queryByRole("textbox")).toBeNull();
    expect(screen.queryByTestId("policy-weights")).toBeNull();
  });

  it("links the fitting run for a member who reads research runs", () => {
    renderForm(LEARNED);

    expect(
      within(screen.getByTestId("policy-learned")).getByRole("link", {
        name: "the fusion run r-fusion",
      }),
    ).toHaveAttribute("href", "/experiments/runs/r-fusion-0001");
  });

  it("keeps the block, its config and its run verbatim on an unchanged save", async () => {
    const user = userEvent.setup();
    const onCreated = renderForm(LEARNED, { canResearch: false });
    expect(status()).toHaveTextContent(
      "this version names it too while its threshold, band, costs, fusion, weights, rule within a channel, conflict setting, score and model stay as they are.",
    );

    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );

    await vi.waitFor(() => expect(onCreated).toHaveBeenCalled());
    const body = posted();
    expect(body.fusion).toBe("learned");
    expect(body.config).toBe(LEARNED.config);
    expect(body.config).toEqual({
      learned: learnedBlock(),
      reviewed_by: "ops",
    });
    expect(body).not.toHaveProperty("learned");
    expect(body.source_run_id).toBe("r-fusion-0001");
    expect(body.score_kind).toBe("calibrated");
  });

  it("offers learned only when the version carries its numbers", () => {
    renderForm({ ...CURRENT, fusion: "weighted" });

    expect(optionsOf(fusionSelect())).toEqual(["average", "weighted"]);
    expect(screen.queryByTestId("policy-learned")).toBeNull();
  });

  it("offers a windowed campaign the model's threshold and fusion runs, newest first", async () => {
    renderForm(CURRENT);
    const run = await screen.findByLabelText("Run");

    await vi.waitFor(() =>
      expect(optionsOf(run)).toEqual(["", FUSION_RUN.id, THRESHOLD_RUN.id]),
    );
    expect(runsList).toHaveBeenCalledWith({
      kind: "fusion",
      model_version_id: "m3",
      limit: 100,
    });
    expect(runsList).toHaveBeenCalledWith({
      kind: "threshold",
      model_version_id: "m3",
      limit: 100,
    });
    expect(
      within(run).getByRole("option", { name: /h3-acme/ }).textContent,
    ).toContain("· fusion ·");
  });

  it("offers a per-communication campaign no fusion run: it never reads a fusion", async () => {
    renderForm(CURRENT, { windowed: false });
    const run = await screen.findByLabelText("Run");

    await vi.waitFor(() =>
      expect(optionsOf(run)).toEqual(["", THRESHOLD_RUN.id]),
    );
    expect(runsList).not.toHaveBeenCalledWith(
      expect.objectContaining({ kind: "fusion" }),
    );
  });

  it("fills weighted's weights, the run's band, its rules and the score from a fusion run, and names the run", async () => {
    const user = userEvent.setup();
    const onCreated = renderForm({
      ...CURRENT,
      threshold: 0.45,
      review_low: 0.3,
      review_high: 0.7,
      within_channel: "mean",
      review_on_conflict: false,
    });

    await fillFromFusion(user, "weighted");

    expect(fusionSelect()).toHaveValue("weighted");
    expect(screen.getByLabelText("Call weight")).toHaveValue(2);
    expect(screen.getByLabelText("Email weight")).toHaveValue(0.5);
    expect(screen.getByLabelText("Feedback form weight")).toHaveValue(1);
    expect(screen.getByLabelText("Chat weight")).toHaveValue(1);
    // Every method of the run decided with its band, each channel's newest
    // communication and conflicts sent to review.
    expect(screen.getByLabelText(/^threshold/i)).toHaveValue(0.5);
    expect(screen.getByLabelText(/review low/i)).toHaveValue(0.4);
    expect(screen.getByLabelText(/review high/i)).toHaveValue(0.6);
    expect(screen.getByLabelText("Within a channel")).toHaveValue("latest");
    expect(
      screen.getByRole("checkbox", {
        name: "Send conflicting channels to review",
      }),
    ).toBeChecked();
    expect(screen.getByLabelText("Score")).toHaveValue("calibrated");
    expect(status()).toHaveTextContent(
      "Filled from h3-acme (r-fusion) (Weighted: call 2, email 0.5, form 1). Editing the threshold, the band, a weight, the fusion, the rule within a channel, the conflict setting, the score or the model clears the run",
    );

    // A cost is not the fusion run's: the run stays named.
    await user.type(screen.getByLabelText("Cost of a review"), "5");
    expect(status()).toHaveTextContent("Filled from h3-acme (r-fusion)");

    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );
    await vi.waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(posted()).toMatchObject({
      fusion: "weighted",
      channel_weights: { call: 2, email: 0.5, form: 1 },
      threshold: 0.5,
      review_low: 0.4,
      review_high: 0.6,
      within_channel: "latest",
      review_on_conflict: true,
      score_kind: "calibrated",
      model_version_id: "m3",
      source_run_id: FUSION_RUN.id,
      cost_review: 5,
      config: {},
    });
  });

  it("decides as the run recorded it did: its rule within a channel and its conflict setting", async () => {
    const recorded = runFusion();
    runsGet.mockResolvedValue({
      success: true,
      data: fusionRunDetail({
        fusion: {
          ...recorded,
          settings: {
            ...recorded.settings,
            band: { threshold: 0.55, review_low: 0.35, review_high: 0.65 },
            within_channel: "mean",
            review_on_conflict: false,
          },
        },
      }),
    });
    const user = userEvent.setup();
    const onCreated = renderForm(CURRENT);

    await fillFromFusion(user, "weighted");

    expect(screen.getByLabelText("Within a channel")).toHaveValue("mean");
    expect(
      screen.getByRole("checkbox", {
        name: "Send conflicting channels to review",
      }),
    ).not.toBeChecked();
    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );
    await vi.waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(posted()).toMatchObject({
      threshold: 0.55,
      review_low: 0.35,
      review_high: 0.65,
      within_channel: "mean",
      review_on_conflict: false,
      source_run_id: FUSION_RUN.id,
    });
  });

  it.each([
    ["the threshold", "the threshold"],
    ["the rule within a channel", "the rule within a channel"],
    ["the conflict setting", "the conflict setting"],
  ])("clears a fusion fill once %s is edited", async (_, edited) => {
    const user = userEvent.setup();
    renderForm(CURRENT);
    await fillFromFusion(user, "learned");

    if (edited === "the threshold") {
      await user.type(screen.getByLabelText(/^threshold/i), "5");
    } else if (edited === "the rule within a channel") {
      await user.selectOptions(
        screen.getByLabelText("Within a channel"),
        "mean",
      );
    } else {
      await user.click(
        screen.getByRole("checkbox", {
          name: "Send conflicting channels to review",
        }),
      );
    }

    expect(status()).toHaveTextContent(
      `You changed ${edited}, so this version no longer names h3-acme (r-fusion)`,
    );
  });

  it("clears a weighted fill once a weight is edited", async () => {
    const user = userEvent.setup();
    const onCreated = renderForm(CURRENT);
    await fillFromFusion(user, "weighted");

    await user.type(screen.getByLabelText("Call weight"), "5");

    expect(status()).toHaveTextContent(
      "You changed a weight, so this version no longer names h3-acme (r-fusion): it states its numbers by hand.",
    );
    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );
    await vi.waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(posted()).toMatchObject({ fusion: "weighted", source_run_id: null });
  });

  it("fills learned's numbers verbatim into config.learned, shows them read-only, and names the run", async () => {
    const user = userEvent.setup();
    const onCreated = renderForm({
      ...CURRENT,
      config: { reviewed_by: "ops" },
    });

    await fillFromFusion(user, "learned");

    expect(fusionSelect()).toHaveValue("learned");
    expect(
      within(screen.getByTestId("policy-learned")).getByTestId(
        "learned-intercept",
      ),
    ).toHaveTextContent("-1.25");
    expect(status()).toHaveTextContent(
      "Filled from h3-acme (r-fusion) (Learned: fitted at C = 1 on 30 train rows). Editing the threshold, the band, the fusion, the rule within a channel, the conflict setting, the score or the model clears the run",
    );

    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );
    await vi.waitFor(() => expect(onCreated).toHaveBeenCalled());
    const body = posted();
    expect(body).toMatchObject({
      fusion: "learned",
      score_kind: "calibrated",
      model_version_id: "m3",
      source_run_id: FUSION_RUN.id,
    });
    const config = body.config as Record<string, unknown>;
    expect(config.reviewed_by).toBe("ops");
    expect(config.learned).toBe(FUSION_RUN.fusion?.choices.learned.learned);
    expect(config.learned).toEqual(learnedBlock());
  });

  it("clears a learned fill when the fusion changes, and sends the stored config", async () => {
    const user = userEvent.setup();
    const onCreated = renderForm(CURRENT);
    await fillFromFusion(user, "learned");

    await user.selectOptions(fusionSelect(), "average");

    expect(status()).toHaveTextContent(
      "You changed the fusion, so this version no longer names h3-acme (r-fusion)",
    );
    expect(screen.queryByTestId("policy-learned")).toBeNull();
    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );
    await vi.waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(posted()).toMatchObject({
      fusion: "average",
      source_run_id: null,
      config: {},
    });
  });

  it("offers only the weights of a fusion run that did not fit learned numbers, and says why", async () => {
    const block = runFusion({
      choices: {
        ...runFusion().choices,
        learned: {
          status: "not_run",
          reason: "train holds no DISENGAGED case",
          fit_rows: { INTERESTED: 9 },
          candidates: [],
        },
      },
    });
    runsGet.mockResolvedValue({
      success: true,
      data: fusionRunDetail({ fusion: block }),
    });
    const user = userEvent.setup();
    renderForm(CURRENT);
    const run = await screen.findByLabelText("Run");
    await vi.waitFor(() => expect(optionsOf(run)).toHaveLength(3));

    await user.selectOptions(run, FUSION_RUN.id);

    const choice = screen.getByLabelText("Choice");
    await vi.waitFor(() => expect(choice).not.toBeDisabled());
    expect(optionsOf(choice)).toEqual(["", "weighted"]);
    expect(
      screen.getByTestId("policy-source-learned-not-run"),
    ).toHaveTextContent(
      "This run did not fit learned numbers (train holds no DISENGAGED case): only its weights can fill the version.",
    );
  });

  it.each([
    [
      { threshold: 0.5, review_low: 0.4 },
      "latest",
      "This run does not record its band (review high missing), so no version can decide as it did: its numbers cannot fill the version.",
    ],
    [
      { threshold: 0.5, review_low: 0.4, review_high: 0.6 },
      "oldest",
      "This run read each channel by a rule this form does not know (oldest), so no version can decide as it did: its numbers cannot fill the version.",
    ],
  ])("says why a run whose settings the form cannot hold fills nothing (%o, %s)", async (band, within_channel, why) => {
    const recorded = runFusion();
    runsGet.mockResolvedValue({
      success: true,
      data: fusionRunDetail({
        fusion: {
          ...recorded,
          settings: { ...recorded.settings, band, within_channel },
        },
      }),
    });
    const user = userEvent.setup();
    renderForm(CURRENT);
    const run = await screen.findByLabelText("Run");
    await vi.waitFor(() => expect(optionsOf(run)).toHaveLength(3));

    await user.selectOptions(run, FUSION_RUN.id);
    const choice = screen.getByLabelText("Choice");
    await vi.waitFor(() => expect(choice).not.toBeDisabled());
    await user.selectOptions(choice, "weighted");

    const button = screen.getByRole("button", { name: "Fill the numbers" });
    expect(button).toBeDisabled();
    const note = screen.getByTestId("policy-source-undecidable");
    expect(note).toHaveTextContent(why);
    expect(button).toHaveAttribute("aria-describedby", note.id);
  });

  it("shows the API's refusal of the learned numbers on the Fusion select", async () => {
    policiesCreate.mockRejectedValue({
      success: false,
      error: {
        code: "learned_config_invalid",
        title: "The learned fusion's numbers cannot be used",
        detail: "The learned fusion's numbers cannot be used",
        fields: [
          { field: "config.learned", message: "the intercept is not a number" },
        ],
      },
    });
    const user = userEvent.setup();
    renderForm(LEARNED);

    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The learned numbers cannot be used (the intercept is not a number): fill them again from a fusion run, or choose another fusion.",
    );
  });

  it("explains a fusion run's refused weights on the run it names", async () => {
    policiesCreate.mockRejectedValue({
      success: false,
      error: {
        code: "policy_run_mismatch",
        title: "The policy version's numbers are not its run's",
        detail: "The weights are not the ones the run chose",
        fields: [
          {
            field: "channel_weights",
            message: "must be the weights the run chose",
          },
        ],
      },
    });
    const user = userEvent.setup();
    renderForm(CURRENT);
    await fillFromFusion(user, "weighted");

    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );

    expect(
      await screen.findByTestId("policy-source-refused"),
    ).toHaveTextContent(
      "The weights are not the ones the run chose: fill again from it, or edit a weight to state them by hand.",
    );
  });
});

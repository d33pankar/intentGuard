import type { ModelVersionOut, PolicyOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { policiesCreate, modelsGet, runsList, runsGet } = vi.hoisted(() => ({
  policiesCreate: vi.fn(),
  // The scoring model's detail, for its calibrations (ADR-0031).
  modelsGet: vi.fn(),
  // "Fill from a run" (ADR-0033): the model's threshold runs and a run's choices.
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

import { listedRun, runPage, thresholdRunDetail } from "@/test/experiments";
import { builtin, calibration } from "@/test/models";
import {
  defaultsFrom,
  modelChoices,
  PolicyVersionForm,
  policySchema,
} from "./policy-version-form";

function model(fields: Partial<ModelVersionOut>): ModelVersionOut {
  return {
    id: "m1",
    name: "baseline",
    label: "Baseline (TF-IDF)",
    kind: "baseline",
    version: "1.0",
    description: "",
    status: "active",
    is_default: true,
    prompt_styles: [],
    default_prompt_style: "",
    created_at: "2026-10-30T10:00:00Z",
    family: "baseline",
    owned: false,
    artifact_sha256: "",
    calibrated: false,
    ...fields,
  };
}

/** The built-in default, a second built-in, the organization's active model and its candidate. */
const MODELS = [
  model({}),
  model({
    id: "m2",
    name: "zeroshot",
    label: "Zero-shot NLI",
    is_default: false,
  }),
  model({
    id: "m3",
    name: "acme-tfidf",
    version: "v2",
    label: "Acme TF-IDF",
    is_default: false,
    owned: true,
  }),
  model({
    id: "m4",
    name: "demo-tfidf",
    version: "wts-train-1",
    label: "Demo TF-IDF",
    status: "candidate",
    is_default: false,
    owned: true,
  }),
];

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
  created_at: "2026-10-29T00:00:00Z",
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

const ACME = { id: "m3", name: "acme-tfidf", version: "v2", kind: "linear" };

function wrap(children: ReactNode) {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: 0 } },
  });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

describe("policySchema", () => {
  it("orders the review band around the threshold", () => {
    const bad = policySchema.safeParse({
      ...defaultsFrom(undefined),
      threshold: 0.3,
      review_low: 0.4,
      review_high: 0.6,
    });
    expect(bad.success).toBe(false);
    expect(bad.error?.issues.map((i) => i.path.join("."))).toContain(
      "review_low",
    );
    const good = policySchema.safeParse({
      ...defaultsFrom(undefined),
      threshold: "0.55",
      review_low: "0.35",
      review_high: "0.7",
    });
    expect(good.success).toBe(true);
    expect(good.data?.threshold).toBe(0.55);
  });
});

describe("modelChoices", () => {
  it("offers the active models, the default first and named, never a candidate", () => {
    expect(modelChoices(MODELS, null)).toEqual([
      {
        id: "m1",
        label: "Baseline (TF-IDF) (baseline 1.0), today's default, named",
      },
      { id: "m2", label: "Zero-shot NLI (zeroshot 1.0)" },
      { id: "m3", label: "Acme TF-IDF (acme-tfidf v2)" },
    ]);
  });

  it("keeps the current version's model offered when the list leaves it out", () => {
    const current = {
      id: "m8",
      name: "old-tfidf",
      version: "v1",
      kind: "linear",
    };
    expect(modelChoices([], current)).toEqual([
      { id: "m8", label: "old-tfidf v1" },
    ]);
  });
});

describe("PolicyVersionForm", () => {
  beforeEach(() => {
    policiesCreate.mockReset();
    modelsGet.mockReset();
    // No model is calibrated unless a test says so.
    modelsGet.mockImplementation(async (id: string) => ({
      success: true,
      data: builtin({ id, calibrations: [] }),
    }));
  });

  it("offers the default model first, then the active models, never a candidate", () => {
    render(
      wrap(
        <PolicyVersionForm campaignId="c1" current={CURRENT} models={MODELS} />,
      ),
    );
    const select = screen.getByLabelText("Model");

    expect(
      within(select)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual([
      "The default model: Baseline (TF-IDF) (baseline 1.0)",
      "Baseline (TF-IDF) (baseline 1.0), today's default, named",
      "Zero-shot NLI (zeroshot 1.0)",
      "Acme TF-IDF (acme-tfidf v2)",
    ]);
    expect(within(select).queryByRole("option", { name: /demo/i })).toBeNull();
    expect(select).toHaveValue("");
  });

  it("says when the models could not be read, so the choices are partial", () => {
    render(
      wrap(
        <PolicyVersionForm
          campaignId="c1"
          current={{ ...CURRENT, model_version: ACME }}
          models={[]}
          modelsError={{
            success: false,
            error: { code: "rate_limited", title: "Too many requests" },
          }}
        />,
      ),
    );

    expect(screen.getByTestId("policy-models-error")).toHaveTextContent(
      "The models could not be read (Too many requests): only the default model and this campaign's current one are offered.",
    );
    // The current model stays chosen: the form never changes it unasked.
    expect(screen.getByLabelText("Model")).toHaveValue("m3");
  });

  it("keeps the current version's model and names a chosen one", async () => {
    policiesCreate.mockResolvedValue({ success: true, data: { version: 2 } });
    const user = userEvent.setup();
    const onCreated = vi.fn();
    render(
      wrap(
        <PolicyVersionForm
          campaignId="c1"
          current={{ ...CURRENT, model_version: ACME }}
          models={MODELS}
          onCreated={onCreated}
        />,
      ),
    );
    expect(screen.getByLabelText("Model")).toHaveValue("m3");

    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );
    await vi.waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(policiesCreate.mock.calls[0][0].body).toMatchObject({
      model_version_id: "m3",
    });

    // Back to the default model: the version names none.
    await user.selectOptions(screen.getByLabelText("Model"), "");
    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );
    await vi.waitFor(() => expect(policiesCreate).toHaveBeenCalledTimes(2));
    expect(policiesCreate.mock.calls[1][0].body).toMatchObject({
      model_version_id: null,
    });
  });

  it("says a model is not active when the API refuses it, and reads the models again", async () => {
    // Once: `beforeEach` returns the reset mock, which vitest calls as its teardown.
    policiesCreate.mockRejectedValueOnce({
      success: false,
      error: {
        code: "invalid_input",
        title: "Invalid input",
        detail: "Invalid input",
        fields: [
          { field: "model_version_id", message: "is not an active model" },
        ],
      },
    });
    const client = new QueryClient({
      defaultOptions: { mutations: { retry: 0 } },
    });
    const modelsList = [{ _id: "modelsList" }];
    client.setQueryData(modelsList, { data: MODELS });
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={client}>
        <PolicyVersionForm campaignId="c1" current={CURRENT} models={MODELS} />
      </QueryClientProvider>,
    );

    await user.selectOptions(screen.getByLabelText("Model"), "m3");
    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The model you chose is not active any more, so the select is back to the default model, which this campaign uses now",
    );
    await vi.waitFor(() =>
      expect(client.getQueryState(modelsList)?.isInvalidated).toBe(true),
    );
  });

  it("shows and sends the default model after a refused one, keeping the error until the member chooses again", async () => {
    policiesCreate
      .mockRejectedValueOnce({
        success: false,
        error: {
          code: "invalid_input",
          title: "Invalid input",
          detail: "Invalid input",
          fields: [
            { field: "model_version_id", message: "is not an active model" },
          ],
        },
      })
      .mockResolvedValueOnce({ success: true, data: { version: 2 } });
    const client = new QueryClient({
      defaultOptions: { mutations: { retry: 0 } },
    });
    const user = userEvent.setup();
    const tree = (models: ModelVersionOut[]) => (
      <QueryClientProvider client={client}>
        <PolicyVersionForm campaignId="c1" current={CURRENT} models={models} />
      </QueryClientProvider>
    );
    const view = render(tree(MODELS));
    await user.selectOptions(screen.getByLabelText("Model"), "m3");
    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );
    await screen.findByRole("alert");

    // The refreshed list: the model was demoted meanwhile.
    view.rerender(
      tree(
        MODELS.map((m) => (m.id === "m3" ? { ...m, status: "candidate" } : m)),
      ),
    );
    const select = screen.getByLabelText("Model") as HTMLSelectElement;
    expect(select.value).toBe("");
    expect(select.selectedOptions[0]?.textContent).toMatch(
      /^The default model/,
    );
    // Another field changing leaves the model's error in place.
    await user.type(screen.getByLabelText(/note/i), "x");
    expect(screen.getByRole("alert")).toHaveTextContent(/not active any more/);

    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );
    await vi.waitFor(() => expect(policiesCreate).toHaveBeenCalledTimes(2));
    expect(policiesCreate.mock.calls[1][0].body).toMatchObject({
      model_version_id: null,
    });
  });

  it("goes back to the campaign's current model after a refused one, so a second save keeps it", async () => {
    policiesCreate
      .mockRejectedValueOnce({
        success: false,
        error: {
          code: "invalid_input",
          title: "Invalid input",
          detail: "Invalid input",
          fields: [
            { field: "model_version_id", message: "is not an active model" },
          ],
        },
      })
      .mockResolvedValueOnce({ success: true, data: { version: 3 } });
    const pinned: PolicyOut = { ...CURRENT, version: 2, model_version: ACME };
    const other = model({
      id: "m5",
      name: "acme-fasttext",
      version: "v1",
      label: "Acme fastText",
      is_default: false,
      owned: true,
    });
    const client = new QueryClient({
      defaultOptions: { mutations: { retry: 0 } },
    });
    const user = userEvent.setup();
    const tree = (models: ModelVersionOut[]) => (
      <QueryClientProvider client={client}>
        <PolicyVersionForm campaignId="c1" current={pinned} models={models} />
      </QueryClientProvider>
    );
    const view = render(tree([...MODELS, other]));
    await user.selectOptions(screen.getByLabelText("Model"), "m5");
    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "so the select is back to this campaign's current model",
    );
    // The refreshed list: the chosen model went inactive meanwhile.
    view.rerender(tree([...MODELS, { ...other, status: "candidate" }]));
    const select = screen.getByLabelText("Model") as HTMLSelectElement;
    expect(select.value).toBe("m3");

    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );
    await vi.waitFor(() => expect(policiesCreate).toHaveBeenCalledTimes(2));
    expect(policiesCreate.mock.calls[1][0].body).toMatchObject({
      model_version_id: "m3",
    });
  });

  it("clears the refused model's error once the member chooses again", async () => {
    policiesCreate.mockRejectedValueOnce({
      success: false,
      error: {
        code: "invalid_input",
        title: "Invalid input",
        detail: "Invalid input",
        fields: [
          { field: "model_version_id", message: "is not an active model" },
        ],
      },
    });
    const user = userEvent.setup();
    render(
      wrap(
        <PolicyVersionForm campaignId="c1" current={CURRENT} models={MODELS} />,
      ),
    );
    await user.selectOptions(screen.getByLabelText("Model"), "m3");
    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );
    await screen.findByRole("alert");

    await user.selectOptions(screen.getByLabelText("Model"), "m2");

    await vi.waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });

  it("prefills from the current version and posts a new one", async () => {
    policiesCreate.mockResolvedValue({ success: true, data: { version: 2 } });
    const user = userEvent.setup();
    const onCreated = vi.fn();
    render(
      wrap(
        <PolicyVersionForm
          campaignId="c1"
          windowed
          onCreated={onCreated}
          current={{
            id: "p1",
            campaign_id: "c1",
            version: 1,
            threshold: 0.5,
            review_low: 0.4,
            review_high: 0.6,
            cost_false_stop: 1,
            cost_false_continue: 2,
            fusion: "weighted",
            config: { k: "v" },
            note: "",
            created_by: null,
            created_at: "2026-10-29T00:00:00Z",
            model_version: null,
            score_kind: "raw",
            cost_review: 0.2,
            source_run_id: null,
            channel_weights: {},
            expected_channels: [],
            within_channel: "latest",
            review_on_conflict: true,
            min_channels: 1,
            cutoff_hours: 72,
            learned: null,
          }}
        />,
      ),
    );
    expect(screen.getByLabelText(/cost of a false continue/i)).toHaveValue(2);
    expect(screen.getByLabelText(/fusion/i)).toHaveValue("weighted");
    await user.clear(screen.getByLabelText(/^threshold/i));
    await user.type(screen.getByLabelText(/^threshold/i), "0.55");
    await user.type(screen.getByLabelText(/note/i), "tighter");
    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );
    await vi.waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(policiesCreate).toHaveBeenCalledWith(
      expect.objectContaining({
        path: { campaign_id: "c1" },
        body: expect.objectContaining({
          threshold: 0.55,
          fusion: "weighted",
          note: "tighter",
          config: { k: "v" },
        }),
      }),
    );
  });

  it("marks the audit log stale once the version is saved", async () => {
    policiesCreate.mockResolvedValue({ success: true, data: { version: 2 } });
    const client = new QueryClient({
      defaultOptions: { mutations: { retry: 0 } },
    });
    // The settings audit log, cached under the trail's operation id.
    const auditLog = [{ _id: "auditEventsList", query: { limit: 50 } }];
    client.setQueryData(auditLog, { pages: [], pageParams: [] });
    const onCreated = vi.fn();
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={client}>
        <PolicyVersionForm
          campaignId="c1"
          current={undefined}
          onCreated={onCreated}
        />
      </QueryClientProvider>,
    );

    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );

    await vi.waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(client.getQueryState(auditLog)?.isInvalidated).toBe(true);
  });

  it("blocks an inverted band before calling the API", async () => {
    const user = userEvent.setup();
    render(wrap(<PolicyVersionForm campaignId="c1" current={undefined} />));
    await user.clear(screen.getByLabelText(/review high/i));
    await user.type(screen.getByLabelText(/review high/i), "0.2");
    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /review high must be at least the threshold/i,
    );
    expect(policiesCreate).not.toHaveBeenCalled();
  });
});

describe("PolicyVersionForm's score kind", () => {
  beforeEach(() => {
    policiesCreate.mockReset();
    modelsGet.mockReset();
    // The default baseline is calibrated; the zero-shot model only for a
    // style it does not score with; the organization's model not at all.
    modelsGet.mockImplementation(async (id: string) => ({
      success: true,
      data:
        id === "m1"
          ? builtin({ id, calibrations: [calibration()] })
          : id === "m2"
            ? builtin({
                id,
                name: "zeroshot",
                default_prompt_style: "direct",
                prompt_styles: ["direct", "literal"],
                calibrations: [calibration({ prompt_style: "literal" })],
              })
            : builtin({ id, name: "acme-tfidf", calibrations: [] }),
    }));
  });

  function options(select: HTMLElement): string[] {
    return within(select)
      .getAllByRole("option")
      .map((o) => o.getAttribute("value") ?? "");
  }

  it("offers raw scores only while the version names no model, and reads no model for it", () => {
    render(
      wrap(
        <PolicyVersionForm campaignId="c1" current={CURRENT} models={MODELS} />,
      ),
    );

    expect(options(screen.getByLabelText("Score"))).toEqual(["raw"]);
    expect(screen.getByTestId("policy-score-kind-note")).toHaveTextContent(
      "Only raw scores are offered: a version on calibrated scores names its model.",
    );
    expect(modelsGet).not.toHaveBeenCalled();
  });

  it("offers calibrated scores once the default model is named, and sends it named", async () => {
    policiesCreate.mockResolvedValue({ success: true, data: { version: 2 } });
    const user = userEvent.setup();
    const onCreated = vi.fn();
    render(
      wrap(
        <PolicyVersionForm
          campaignId="c1"
          current={CURRENT}
          models={MODELS}
          onCreated={onCreated}
        />,
      ),
    );
    const select = screen.getByLabelText("Score");

    await user.selectOptions(screen.getByLabelText("Model"), "m1");
    await vi.waitFor(() =>
      expect(options(select)).toEqual(["raw", "calibrated"]),
    );
    expect(select).toHaveValue("raw");
    expect(screen.getByTestId("policy-score-kind-note")).toHaveTextContent(
      "Baseline (TF-IDF) (baseline 1.0), today's default, named is calibrated (Isotonic, fitted on wts-synthetic v1).",
    );
    expect(modelsGet).toHaveBeenCalledWith("m1");

    await user.selectOptions(select, "calibrated");
    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );
    await vi.waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(policiesCreate.mock.calls[0][0].body).toMatchObject({
      score_kind: "calibrated",
      model_version_id: "m1",
    });
  });

  it("offers raw scores only for a model calibrated for another style, or not at all", async () => {
    const user = userEvent.setup();
    render(
      wrap(
        <PolicyVersionForm campaignId="c1" current={CURRENT} models={MODELS} />,
      ),
    );
    const select = screen.getByLabelText("Score");

    await user.selectOptions(screen.getByLabelText("Model"), "m2");
    await vi.waitFor(() =>
      expect(screen.getByTestId("policy-score-kind-note")).toHaveTextContent(
        "Only raw scores are offered: Zero-shot NLI (zeroshot 1.0) has no calibration for the direct prompt style, its default.",
      ),
    );
    expect(options(select)).toEqual(["raw"]);

    await user.selectOptions(screen.getByLabelText("Model"), "m3");
    await vi.waitFor(() =>
      expect(screen.getByTestId("policy-score-kind-note")).toHaveTextContent(
        "Only raw scores are offered: Acme TF-IDF (acme-tfidf v2) has no calibration.",
      ),
    );
    expect(options(select)).toEqual(["raw"]);
  });

  it("keeps a current version's calibrated scores, and warns when its model has no calibration", async () => {
    render(
      wrap(
        <PolicyVersionForm
          campaignId="c1"
          current={{
            ...CURRENT,
            model_version: ACME,
            score_kind: "calibrated",
          }}
          models={MODELS}
        />,
      ),
    );

    // The form never changes the kind unasked; it says the save would be refused.
    expect(screen.getByLabelText("Score")).toHaveValue("calibrated");
    expect(
      await screen.findByTestId("policy-score-kind-warning"),
    ).toHaveTextContent("its model has no calibration");
  });

  it("warns that calibrated scores with no model named would be refused", async () => {
    const user = userEvent.setup();
    render(
      wrap(
        <PolicyVersionForm
          campaignId="c1"
          current={{
            ...CURRENT,
            model_version: {
              id: "m1",
              name: "baseline",
              version: "1.0",
              kind: "baseline",
            },
            score_kind: "calibrated",
          }}
          models={MODELS}
        />,
      ),
    );

    await user.selectOptions(screen.getByLabelText("Model"), "");

    expect(screen.getByTestId("policy-score-kind-warning")).toHaveTextContent(
      "it names no model",
    );
  });

  it.each([
    [
      "calibrated needs model_version_id",
      "",
      "Calibrated scores need the version to name its model",
    ],
    [
      "the policy's model has no calibration",
      "m1",
      "Baseline (TF-IDF) (baseline 1.0), today's default, named has no calibration for its default prompt style, so calibrated scores were refused",
    ],
  ])("explains a refused calibrated version (%s) and reads the models again", async (message, model, explained) => {
    policiesCreate.mockRejectedValue({
      success: false,
      error: {
        code: "validation_error",
        title: "Invalid input",
        detail: "Refused",
        fields: [{ field: "score_kind", message }],
      },
    });
    const client = new QueryClient({
      defaultOptions: { mutations: { retry: 0 } },
    });
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={client}>
        <PolicyVersionForm
          campaignId="c1"
          current={{
            ...CURRENT,
            model_version: model
              ? { id: "m1", name: "baseline", version: "1.0", kind: "baseline" }
              : null,
            score_kind: "calibrated",
          }}
          models={MODELS}
        />
      </QueryClientProvider>,
    );
    const listed = [{ _id: "modelsList" }];
    client.setQueryData(listed, { data: [] });

    await user.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );

    expect(await screen.findByRole("alert")).toHaveTextContent(explained);
    expect(client.getQueryState(listed)?.isInvalidated).toBe(true);
    expect(screen.getByLabelText("Score")).toHaveValue("calibrated");
  });
});

describe("PolicyVersionForm's cost of a review and source run", () => {
  /** The organization's model's threshold run, and one that chose for another prompt style. */
  const RUN = thresholdRunDetail();
  const LISTED = [
    listedRun({
      id: RUN.id,
      name: RUN.name,
      kind: "threshold",
      registered_model: ACME,
      prompt_style: "",
    }),
    listedRun({
      id: "r-styled-0001",
      name: "h2-acme-direct",
      kind: "threshold",
      registered_model: ACME,
      prompt_style: "direct",
    }),
  ];
  const ON_ACME: PolicyOut = { ...CURRENT, model_version: ACME };

  beforeEach(() => {
    policiesCreate.mockReset();
    modelsGet.mockReset();
    runsList.mockReset();
    runsGet.mockReset();
    modelsGet.mockImplementation(async (id: string) => ({
      success: true,
      data: builtin({ id, name: "acme-tfidf", calibrations: [calibration()] }),
    }));
    runsList.mockResolvedValue(runPage(LISTED));
    runsGet.mockResolvedValue({ success: true, data: RUN });
  });

  function save() {
    return userEvent.click(
      screen.getByRole("button", { name: /save as new version/i }),
    );
  }

  function status() {
    return screen.getByTestId("policy-source-status");
  }

  /** Fills the form from the run's three-way band chosen by expected loss at 1 : 1. */
  /** Fills the form from the run's choice at `index`: by default the three-way band chosen by expected loss at 1 : 1. */
  async function fillFromBand(
    user: ReturnType<typeof userEvent.setup>,
    index = "2",
  ) {
    const run = await screen.findByLabelText("Run");
    await vi.waitFor(() =>
      expect(within(run).getAllByRole("option")).toHaveLength(2),
    );
    await user.selectOptions(run, RUN.id);
    const choice = screen.getByLabelText("Choice");
    await vi.waitFor(() => expect(choice).not.toBeDisabled());
    await user.selectOptions(choice, index);
    await user.click(screen.getByRole("button", { name: "Fill the numbers" }));
  }

  it("shows and sends the cost of a review, 0 unless stated", async () => {
    policiesCreate.mockResolvedValue({ success: true, data: { version: 2 } });
    const user = userEvent.setup();
    const onCreated = vi.fn();
    render(
      wrap(
        <PolicyVersionForm
          campaignId="c1"
          current={CURRENT}
          models={MODELS}
          onCreated={onCreated}
        />,
      ),
    );
    const cost = screen.getByLabelText("Cost of a review");
    expect(cost).toHaveValue(0);

    await user.clear(cost);
    await user.type(cost, "0.2");
    await save();

    await vi.waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(policiesCreate.mock.calls[0][0].body).toMatchObject({
      cost_review: 0.2,
      source_run_id: null,
    });
  });

  it("refuses a negative cost of a review before calling the API", async () => {
    const user = userEvent.setup();
    render(wrap(<PolicyVersionForm campaignId="c1" current={CURRENT} />));
    const cost = screen.getByLabelText("Cost of a review");

    await user.clear(cost);
    await user.type(cost, "-1");
    await save();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Costs are non-negative",
    );
    expect(policiesCreate).not.toHaveBeenCalled();
  });

  it("offers the model's threshold runs for its own style, and a run's choices but never its analytic row", async () => {
    const user = userEvent.setup();
    render(
      wrap(
        <PolicyVersionForm
          campaignId="c1"
          current={ON_ACME}
          models={MODELS}
          canResearch
        />,
      ),
    );
    const run = await screen.findByLabelText("Run");
    await vi.waitFor(() =>
      expect(
        within(run)
          .getAllByRole("option")
          .map((o) => o.getAttribute("value")),
      ).toEqual(["", RUN.id]),
    );
    expect(runsList).toHaveBeenCalledWith({
      kind: "threshold",
      model_version_id: "m3",
      limit: 100,
    });
    expect(screen.getByTestId("policy-source")).toHaveTextContent(
      "1 of its threshold runs chose for another prompt style",
    );

    await user.selectOptions(run, RUN.id);
    const choice = screen.getByLabelText("Choice");
    await vi.waitFor(() => expect(choice).not.toBeDisabled());
    const offered = within(choice)
      .getAllByRole("option")
      .map((o) => o.textContent ?? "");

    expect(runsGet).toHaveBeenCalledWith(RUN.id);
    expect(offered).toHaveLength(7);
    expect(offered).toContain(
      "1 : 1 · Three-way, review 0.1 · Expected loss · band 0.35 – 0.6",
    );
    expect(offered.some((label) => label.includes("C_FC / (C_FS"))).toBe(false);
  });

  it("fills the threshold, band, costs and score from a choice, and names the run", async () => {
    policiesCreate.mockResolvedValue({ success: true, data: { version: 2 } });
    const user = userEvent.setup();
    const onCreated = vi.fn();
    render(
      wrap(
        <PolicyVersionForm
          campaignId="c1"
          current={ON_ACME}
          models={MODELS}
          canResearch
          onCreated={onCreated}
        />,
      ),
    );

    await fillFromBand(user);

    expect(screen.getByLabelText(/^threshold/i)).toHaveValue(0.6);
    expect(screen.getByLabelText(/review low/i)).toHaveValue(0.35);
    expect(screen.getByLabelText(/review high/i)).toHaveValue(0.6);
    expect(screen.getByLabelText(/cost of a false stop/i)).toHaveValue(1);
    expect(screen.getByLabelText(/cost of a false continue/i)).toHaveValue(1);
    expect(screen.getByLabelText("Cost of a review")).toHaveValue(0.1);
    expect(screen.getByLabelText("Score")).toHaveValue("calibrated");
    expect(status()).toHaveTextContent(
      "Filled from h2-acme (r-thresh) (1 : 1 · Three-way, review 0.1 · Expected loss · band 0.35 – 0.6). Editing the threshold, the band, a cost, the score or the model clears the run",
    );
    expect(
      within(status()).getByRole("link", { name: "h2-acme (r-thresh)" }),
    ).toHaveAttribute("href", `/experiments/runs/${RUN.id}`);

    await save();
    await vi.waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(policiesCreate.mock.calls[0][0].body).toMatchObject({
      threshold: 0.6,
      review_low: 0.35,
      review_high: 0.6,
      cost_false_stop: 1,
      cost_false_continue: 1,
      cost_review: 0.1,
      score_kind: "calibrated",
      model_version_id: "m3",
      source_run_id: RUN.id,
    });
  });

  it("clears the run once a filled number is edited, and says the numbers are by hand", async () => {
    policiesCreate.mockResolvedValue({ success: true, data: { version: 2 } });
    const user = userEvent.setup();
    const onCreated = vi.fn();
    render(
      wrap(
        <PolicyVersionForm
          campaignId="c1"
          current={ON_ACME}
          models={MODELS}
          canResearch
          onCreated={onCreated}
        />,
      ),
    );
    await fillFromBand(user);

    await user.type(screen.getByLabelText("Cost of a review"), "5");

    expect(status()).toHaveTextContent(
      "You changed the cost of a review, so this version no longer names h2-acme (r-thresh): it states its numbers by hand. Its costs are recorded with the version; the engine never reads them. Fill again to name a run.",
    );
    await save();
    await vi.waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(policiesCreate.mock.calls[0][0].body).toMatchObject({
      cost_review: 0.15,
      source_run_id: null,
    });
  });

  it("keeps the current version's run while its numbers stand, and clears it with the model", async () => {
    policiesCreate.mockResolvedValue({ success: true, data: { version: 2 } });
    const user = userEvent.setup();
    const onCreated = vi.fn();
    render(
      wrap(
        <PolicyVersionForm
          campaignId="c1"
          current={{ ...ON_ACME, source_run_id: RUN.id }}
          models={MODELS}
          onCreated={onCreated}
        />,
      ),
    );

    // Without research access: no picker, no run read, the run named by its id.
    expect(screen.queryByLabelText("Run")).toBeNull();
    expect(runsList).not.toHaveBeenCalled();
    expect(status()).toHaveTextContent(
      "The current version's numbers come from run r-thresh: this version names it too while its threshold, band, costs, score and model stay as they are.",
    );
    expect(within(status()).queryByRole("link")).toBeNull();
    await save();
    await vi.waitFor(() => expect(onCreated).toHaveBeenCalledTimes(1));
    expect(policiesCreate.mock.calls[0][0].body).toMatchObject({
      source_run_id: RUN.id,
    });

    await user.selectOptions(screen.getByLabelText("Model"), "m2");
    expect(status()).toHaveTextContent(
      "You changed the model, so this version no longer names run r-thresh: it states its numbers by hand.",
    );
    await save();
    await vi.waitFor(() => expect(onCreated).toHaveBeenCalledTimes(2));
    expect(policiesCreate.mock.calls[1][0].body).toMatchObject({
      model_version_id: "m2",
      source_run_id: null,
    });
  });

  it("says numbers are typed by hand without research access, and asks for a model with it", async () => {
    const { unmount } = render(
      wrap(
        <PolicyVersionForm campaignId="c1" current={CURRENT} models={MODELS} />,
      ),
    );
    expect(status()).toHaveTextContent(
      "The numbers are stated by hand: filling them from a run is for members who manage research.",
    );
    unmount();

    render(
      wrap(
        <PolicyVersionForm
          campaignId="c1"
          current={CURRENT}
          models={MODELS}
          canResearch
        />,
      ),
    );
    expect(screen.getByTestId("policy-source")).toHaveTextContent(
      "Name a model to fill from its threshold runs",
    );
    expect(screen.queryByLabelText("Run")).toBeNull();
    expect(runsList).not.toHaveBeenCalled();
  });

  it("says when the model has no threshold run for the style it scores with", async () => {
    runsList.mockResolvedValue(runPage([LISTED[1]]));
    render(
      wrap(
        <PolicyVersionForm
          campaignId="c1"
          current={ON_ACME}
          models={MODELS}
          canResearch
        />,
      ),
    );

    expect(await screen.findByTestId("policy-source-empty")).toHaveTextContent(
      "No threshold run of this model is recorded for the prompt style it scores with: type the numbers by hand.",
    );
  });

  it.each([
    [
      "holds no choice of this threshold, band, costs and score kind",
      "The run holds no choice of exactly this threshold, band, costs and score",
    ],
    [
      "chose for another prompt style",
      "The run chose for another prompt style than the one the model scores with",
    ],
  ])("explains a refused run (%s) on its field", async (message, explained) => {
    policiesCreate.mockRejectedValueOnce({
      success: false,
      error: {
        code: "policy_run_mismatch",
        title: "The policy version's numbers are not its run's",
        detail: "Refused",
        fields: [{ field: "source_run_id", message }],
      },
    });
    render(
      wrap(
        <PolicyVersionForm
          campaignId="c1"
          current={{ ...ON_ACME, source_run_id: RUN.id }}
          models={MODELS}
        />,
      ),
    );

    await save();

    expect(
      await screen.findByTestId("policy-source-refused"),
    ).toHaveTextContent(explained);
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(screen.getByLabelText("Model")).toHaveValue("m3");
  });

  it("explains a refused run's model on the Model select, without resetting it", async () => {
    policiesCreate.mockRejectedValueOnce({
      success: false,
      error: {
        code: "policy_run_mismatch",
        title: "The policy version's numbers are not its run's",
        detail: "The policy's model is not the run's",
        fields: [
          {
            field: "model_version_id",
            message: "must be the model the run chose for",
          },
        ],
      },
    });
    render(
      wrap(
        <PolicyVersionForm
          campaignId="c1"
          current={{ ...ON_ACME, source_run_id: RUN.id }}
          models={MODELS}
        />,
      ),
    );

    await save();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The run chose for another model than this one",
    );
    expect(screen.getByLabelText("Model")).toHaveValue("m3");
  });

  it("fills a two-way threshold, its band closed on it, and says the tie rule chose it", async () => {
    policiesCreate.mockResolvedValue({ success: true, data: { version: 2 } });
    const user = userEvent.setup();
    const onCreated = vi.fn();
    render(
      wrap(
        <PolicyVersionForm
          campaignId="c1"
          current={ON_ACME}
          models={MODELS}
          canResearch
          onCreated={onCreated}
        />,
      ),
    );

    await fillFromBand(user, "0");

    expect(screen.getByLabelText(/^threshold/i)).toHaveValue(0.4245);
    expect(screen.getByLabelText(/review low/i)).toHaveValue(0.4245);
    expect(screen.getByLabelText(/review high/i)).toHaveValue(0.4245);
    expect(screen.getByLabelText("Cost of a review")).toHaveValue(0);
    expect(status()).toHaveAttribute("role", "status");
    expect(status()).toHaveTextContent(
      "(1 : 1 · Two-way · Expected loss · threshold 0.4245 · tied with 2 more)",
    );
    await save();
    await vi.waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(policiesCreate.mock.calls[0][0].body).toMatchObject({
      threshold: 0.4245,
      review_low: 0.4245,
      review_high: 0.4245,
      cost_review: 0,
      source_run_id: RUN.id,
    });
  });

  it.each([
    ["the threshold", /^threshold/i, "0.5"],
    ["review low", /review low/i, "0.3"],
    ["review high", /review high/i, "0.9"],
    ["the cost of a false stop", /cost of a false stop/i, "3"],
    ["the cost of a false continue", /cost of a false continue/i, "3"],
    ["the cost of a review", "Cost of a review", "0.4"],
  ])("clears the filled run when %s is edited", async (named, label, typed) => {
    policiesCreate.mockResolvedValue({ success: true, data: { version: 2 } });
    const user = userEvent.setup();
    render(
      wrap(
        <PolicyVersionForm
          campaignId="c1"
          current={ON_ACME}
          models={MODELS}
          canResearch
        />,
      ),
    );
    await fillFromBand(user);
    const input = screen.getByLabelText(label);

    await user.clear(input);
    await user.type(input, typed);

    expect(status()).toHaveTextContent(
      `You changed ${named}, so this version no longer names`,
    );
    await save();
    await vi.waitFor(() => expect(policiesCreate).toHaveBeenCalled());
    expect(policiesCreate.mock.calls[0][0].body.source_run_id).toBeNull();
  });

  it.each([
    ["the score", "Score", "raw"],
    ["the model", "Model", "m2"],
  ])("clears the filled run when %s is changed", async (named, label, chosen) => {
    policiesCreate.mockResolvedValue({ success: true, data: { version: 2 } });
    const user = userEvent.setup();
    render(
      wrap(
        <PolicyVersionForm
          campaignId="c1"
          current={ON_ACME}
          models={MODELS}
          canResearch
        />,
      ),
    );
    await fillFromBand(user);

    await user.selectOptions(screen.getByLabelText(label), chosen);

    expect(status()).toHaveTextContent(
      `You changed ${named}, so this version no longer names`,
    );
    await save();
    await vi.waitFor(() => expect(policiesCreate).toHaveBeenCalled());
    expect(policiesCreate.mock.calls[0][0].body.source_run_id).toBeNull();
  });

  it("clears the filled run when a refused model sends the select back, so the next save names no run", async () => {
    policiesCreate
      .mockRejectedValueOnce({
        success: false,
        error: {
          code: "invalid_input",
          title: "Invalid input",
          detail: "Invalid input",
          fields: [
            { field: "model_version_id", message: "is not an active model" },
          ],
        },
      })
      .mockResolvedValueOnce({ success: true, data: { version: 2 } });
    const user = userEvent.setup();
    render(
      wrap(
        <PolicyVersionForm
          campaignId="c1"
          current={CURRENT}
          models={MODELS}
          canResearch
        />,
      ),
    );
    await user.selectOptions(screen.getByLabelText("Model"), "m3");
    await fillFromBand(user);

    await save();

    expect(
      await screen.findByText(/no longer names the run filled for it/),
    ).toHaveTextContent(
      "The model you chose is not active any more, so the select is back to the default model, which this campaign uses now, and the version no longer names the run filled for it: choose another model, or fill again.",
    );
    expect(screen.getByLabelText("Model")).toHaveValue("");
    expect(status()).toHaveTextContent(
      "You changed the model, so this version no longer names h2-acme (r-thresh)",
    );
    await save();
    await vi.waitFor(() => expect(policiesCreate).toHaveBeenCalledTimes(2));
    expect(policiesCreate.mock.calls[1][0].body).toMatchObject({
      model_version_id: null,
      source_run_id: null,
    });
  });

  it("shows and sends a filled run's calibrated scores while the model's calibrations are unread", async () => {
    modelsGet.mockReset();
    modelsGet.mockRejectedValue({
      success: false,
      error: { code: "rate_limited", title: "Too many requests" },
    });
    policiesCreate.mockResolvedValue({ success: true, data: { version: 2 } });
    const user = userEvent.setup();
    const onCreated = vi.fn();
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
    });
    render(
      <QueryClientProvider client={client}>
        <PolicyVersionForm
          campaignId="c1"
          current={ON_ACME}
          models={MODELS}
          canResearch
          onCreated={onCreated}
        />
      </QueryClientProvider>,
    );

    await fillFromBand(user);

    const score = screen.getByLabelText("Score") as HTMLSelectElement;
    await vi.waitFor(() => expect(score.value).toBe("calibrated"));
    await save();
    await vi.waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(policiesCreate.mock.calls[0][0].body.score_kind).toBe("calibrated");
  });
});

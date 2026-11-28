import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { promotionPage } from "@/test/model-api";
import {
  builtin,
  CHECKSUM,
  calibration,
  campaignUsing,
  candidate,
  evaluationRun,
  promotion,
} from "@/test/models";

const mocks = vi.hoisted(() => ({
  model: vi.fn(),
  models: vi.fn(),
  campaigns: vi.fn(),
  runs: vi.fn(),
  promotions: vi.fn(),
  history: vi.fn(),
  promote: vi.fn(),
  demote: vi.fn(),
}));
// Real query keys, answers from the mocks (`withModelApi`).
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const { withModelApi } = await import("@/test/model-api");
  return withModelApi(await importOriginal(), mocks);
});

import { ModelDetail } from "./model-detail";

interface Rights {
  canPromote?: boolean;
  canReadRuns?: boolean;
  canViewAudit?: boolean;
  initialTab?: "overview" | "comparison";
}

function renderDetail(rights: Rights = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <ModelDetail
        modelId="m9"
        canPromote={rights.canPromote ?? false}
        canReadRuns={rights.canReadRuns ?? false}
        canViewAudit={rights.canViewAudit ?? false}
        initialTab={rights.initialTab}
      />
    </QueryClientProvider>,
  );
}

const OWNER: Rights = { canPromote: true, canReadRuns: true };

/**
 * The comparison tab mounts two cards that each read the campaigns and the
 * backfills, and a cold, parallel run (a fresh worker importing the page's
 * whole tree) can take longer than the defaults: each wait gets a patient
 * timeout instead of a fixed pause, and the test the room to use them.
 */
const SLOW = { timeout: 10_000 };
const TEST_TIMEOUT = 30_000;

describe("ModelDetail", () => {
  beforeEach(() => {
    for (const mock of Object.values(mocks)) {
      mock.mockReset();
    }
    mocks.model.mockResolvedValue({ success: true, data: candidate() });
    mocks.models.mockResolvedValue({ success: true, data: [candidate()] });
    mocks.campaigns.mockResolvedValue({ success: true, data: [] });
    // The val split holds the run; the test split none.
    mocks.runs.mockImplementation(
      async (options: { query: { split: string } }) => ({
        success: true,
        data: {
          items: options.query.split === "val" ? [evaluationRun()] : [],
          next_cursor: null,
        },
      }),
    );
    mocks.promotions.mockResolvedValue({
      success: true,
      data: { items: [], next_cursor: null },
    });
    mocks.history.mockResolvedValue({
      success: true,
      data: { items: [], next_cursor: null },
    });
  });

  it(
    "offers the comparison tab with research.manage, and opens on it when a link asks",
    { timeout: TEST_TIMEOUT },
    async () => {
      renderDetail({ canReadRuns: true, initialTab: "comparison" });

      const tabs = await screen.findByTestId("model-tabs", {}, SLOW);
      expect(
        within(tabs)
          .getAllByRole("tab")
          .map((tab) => tab.textContent),
      ).toEqual(["Overview", "Comparison"]);
      expect(
        await screen.findByTestId("model-comparison", {}, SLOW),
      ).toBeInTheDocument();
      // Under the comparison, the form to score a past period with this model (slice 4.11).
      expect(
        await screen.findByTestId("score-past-period", {}, SLOW),
      ).toBeInTheDocument();
      expect(
        await screen.findByTestId("backfills-empty", {}, SLOW),
      ).toBeInTheDocument();
      expect(screen.queryByTestId("model-checksum")).toBeNull();

      await userEvent.click(
        within(tabs).getByRole("tab", { name: "Overview" }),
      );
      expect(
        await screen.findByTestId("model-checksum", {}, SLOW),
      ).toBeInTheDocument();
      expect(screen.queryByTestId("model-comparison")).toBeNull();
      expect(screen.queryByTestId("score-past-period")).toBeNull();
    },
  );

  it(
    "opens on the overview, and offers no comparison without research.manage",
    { timeout: TEST_TIMEOUT },
    async () => {
      renderDetail({ canReadRuns: true });
      expect(
        await screen.findByTestId("model-checksum", {}, SLOW),
      ).toBeInTheDocument();
      expect(screen.queryByTestId("model-comparison")).toBeNull();
      expect(screen.queryByTestId("score-past-period")).toBeNull();
      cleanup();

      renderDetail();
      expect(
        await screen.findByTestId("model-checksum", {}, SLOW),
      ).toBeInTheDocument();
      expect(screen.queryByTestId("model-tabs")).toBeNull();
      expect(screen.queryByRole("tab", { name: "Comparison" })).toBeNull();
    },
  );

  it("shows the candidate's checksum, metrics, configuration and status", async () => {
    renderDetail();

    expect(await screen.findByTestId("model-title")).toHaveTextContent(
      "Demo TF-IDF (benchmark train split)",
    );
    expect(screen.getByTestId("model-status")).toHaveTextContent("Candidate");
    expect(screen.getByTestId("model-status-note")).toHaveTextContent(
      /A candidate never decides/,
    );
    expect(screen.getByTestId("model-checksum")).toHaveTextContent(CHECKSUM);
    expect(screen.getByTestId("model-artifact")).toHaveTextContent("6.0 KiB");
    expect(screen.getByTestId("metric-accuracy")).toHaveTextContent(
      "Accuracy0.4120.216 – 0.64",
    );
    expect(screen.getByTestId("model-metrics")).toHaveTextContent(
      "wts-synthetic v1 · val split · run r1",
    );
    expect(screen.getByTestId("model-config")).toHaveTextContent("items22");
  });

  it("shows an LLM scorer's provider, host, model id and prompt version, and no bundle or training configuration", async () => {
    mocks.model.mockResolvedValue({
      success: true,
      data: candidate({
        name: "acme-llm",
        version: "v1",
        label: "Acme LLM",
        kind: "llm",
        family: "llm",
        artifact_sha256: "",
        artifact_size: null,
        config: {
          prompt_version: "wts-llm-1",
          provider: "openai_compatible",
          host: "llm-stub:8090",
          model: "stub-model",
        },
        metrics: {},
        llm: {
          provider: "openai_compatible",
          host: "llm-stub:8090",
          model: "stub-model",
          prompt_version: "wts-llm-1",
          credential_id: "k1",
        },
      }),
    });
    renderDetail();

    const card = await screen.findByTestId("model-artifact");
    expect(card).toHaveTextContent(
      /^Version.*An LLM scorer: a provider's model answers/,
    );
    expect(screen.getByTestId("model-llm-provider")).toHaveTextContent(
      "OpenAI-compatible",
    );
    expect(screen.getByTestId("model-llm-host")).toHaveTextContent(
      "llm-stub:8090",
    );
    expect(screen.getByTestId("model-llm-model")).toHaveTextContent(
      "stub-model",
    );
    expect(screen.getByTestId("model-llm-prompt")).toHaveTextContent(
      "wts-llm-1",
    );
    expect(
      within(card).getByRole("link", { name: "Settings, LLM providers" }),
    ).toHaveAttribute("href", "/settings/llm-providers");
    expect(screen.getByTestId("model-detail")).toHaveTextContent(
      "acme-llm v1 · LLM · your organization's",
    );
    expect(screen.queryByTestId("model-checksum")).toBeNull();
    expect(screen.queryByTestId("model-config")).toBeNull();
  });

  it("shows no LLM fields for any other model", async () => {
    renderDetail();
    await screen.findByTestId("model-artifact");
    expect(screen.queryByTestId("model-llm-provider")).toBeNull();
  });

  it("lists the campaigns whose current policy names it, and asks for exactly those", async () => {
    mocks.model.mockResolvedValue({
      success: true,
      data: candidate({ status: "active" }),
    });
    mocks.campaigns.mockResolvedValue({
      success: true,
      data: [campaignUsing()],
    });
    renderDetail();

    const card = await screen.findByTestId("model-campaigns");
    expect(
      await within(card).findByRole("link", { name: "Gold Card · Default" }),
    ).toHaveAttribute("href", "/campaigns/c1");
    expect(mocks.campaigns).toHaveBeenCalledWith({
      query: { model_version_id: "m9" },
    });
  });

  it("shows the promotion history, naming the evidence runs it read", async () => {
    mocks.promotions.mockResolvedValue({
      success: true,
      data: {
        items: [
          promotion({
            id: "pr2",
            action: "demote",
            from_status: "active",
            to_status: "candidate",
            reason: "Moved the campaign back first",
            evidence_run_ids: [],
          }),
          promotion({ evidence_run_ids: ["r1", "rx-unknown-run"] }),
          promotion({
            id: "pr0",
            action: "disable",
            actor: null,
            reason: "Operator check",
            evidence_run_ids: [],
          }),
        ],
        next_cursor: null,
      },
    });
    renderDetail(OWNER);

    const entries = await screen.findAllByTestId("promotion-entry");
    expect(entries).toHaveLength(3);
    expect(entries[0]).toHaveTextContent(
      /Demoted Active → Candidate · owner@lab.test/,
    );
    expect(entries[0]).toHaveTextContent("Moved the campaign back first");
    await vi.waitFor(() =>
      expect(entries[1]).toHaveTextContent(
        "Evidence: demo-candidate · val · n=17",
      ),
    );
    // A run the page did not read is named by its id.
    expect(entries[1]).toHaveTextContent("Evidence: run rx-unkno");
    expect(entries[2]).toHaveTextContent("An operator (model_status)");
  });

  it("says a built-in's operator reason is not shown, rather than showing an empty one", async () => {
    mocks.promotions.mockResolvedValue({
      success: true,
      data: {
        // The API answers a built-in's reasons empty (ADR-0030).
        items: [
          promotion({
            id: "pr3",
            action: "disable",
            actor: null,
            reason: "",
            evidence_run_ids: [],
          }),
        ],
        next_cursor: null,
      },
    });
    renderDetail(OWNER);

    const [entry] = await screen.findAllByTestId("promotion-entry");
    expect(
      within(entry).getByTestId("promotion-reason-withheld"),
    ).toHaveTextContent(
      "The operator's reason is not shown for built-in models.",
    );
    expect(within(entry).queryByTestId("promotion-reason")).toBeNull();
  });

  it("offers an owner or an admin the promotion of the organization's candidate, with its runs", async () => {
    renderDetail(OWNER);

    expect(
      await screen.findByRole("button", { name: "Promote" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Demote" })).toBeNull();
    // Each split is asked of the API: other runs never crowd them out.
    for (const split of ["val", "test"]) {
      expect(mocks.runs).toHaveBeenCalledWith({
        query: { model_version_id: "m9", kind: "eval", split, limit: 100 },
      });
    }
  });

  it("lists the runs that name the version, each linked to its page, for a research manager", async () => {
    mocks.runs.mockImplementation(
      async (options: { query: { split?: string } }) => ({
        success: true,
        data: {
          // The card asks for every run naming the version, whatever its split.
          items: options.query.split
            ? []
            : [
                evaluationRun({
                  id: "r5",
                  name: "h1-eval",
                  split: "test",
                  purpose: "final",
                }),
                evaluationRun({ id: "r1" }),
              ],
          next_cursor: null,
        },
      }),
    );
    renderDetail({ canReadRuns: true });

    const card = await screen.findByTestId("model-runs");
    const rows = await within(card).findAllByTestId("model-run-row");
    expect(
      rows.map((row) => within(row).getByRole("link").getAttribute("href")),
    ).toEqual(["/experiments/runs/r5", "/experiments/runs/r1"]);
    expect(rows[0]).toHaveTextContent("Final");
    expect(rows[1]).toHaveTextContent("n=17 · accuracy 0.412 · macro F1 0.333");
    expect(mocks.runs).toHaveBeenCalledWith({
      query: { model_version_id: "m9", limit: 50 },
    });
    // The run its figures come from is linked to its page too.
    expect(screen.getByTestId("model-metrics-run")).toHaveAttribute(
      "href",
      "/experiments/runs/r1",
    );
  });

  it("shows the version's calibration, or says it has none", async () => {
    mocks.model.mockResolvedValue({
      success: true,
      data: candidate({ calibrated: true, calibrations: [calibration()] }),
    });
    renderDetail();

    const card = await screen.findByTestId("model-calibration");
    expect(within(card).getByTestId("calibration-method")).toHaveTextContent(
      /^Isotonic/,
    );
    // Without research.manage the run is named, not linked, and no runs card is read.
    expect(within(card).queryByTestId("calibration-run-link")).toBeNull();
    expect(screen.queryByTestId("model-runs")).toBeNull();
  });

  it("calls a project candidate trained from a bundle the project's, never promoted here", async () => {
    mocks.model.mockResolvedValue({
      success: true,
      data: candidate({ owned: false, family: "onnx_classifier" }),
    });
    renderDetail(OWNER);

    expect(await screen.findByTestId("model-owner")).toHaveTextContent(
      "The project (trained)",
    );
    expect(screen.getByTestId("model-status-note")).toHaveTextContent(
      "It is the project's trained model, registered from the command line, so no organization promotes it here.",
    );
    expect(screen.queryByRole("button", { name: "Promote" })).toBeNull();
  });

  it("reads the history a page at a time", async () => {
    mocks.promotions.mockImplementation(async (pageParam: unknown) =>
      pageParam === "c2"
        ? promotionPage([promotion({ id: "pr0", reason: "The first one" })])
        : promotionPage(
            [promotion({ id: "pr1", reason: "The newest one" })],
            "c2",
          ),
    );
    const user = userEvent.setup();
    renderDetail();

    expect(await screen.findAllByTestId("promotion-entry")).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Load more" }));

    const entries = await screen.findAllByTestId("promotion-entry");
    expect(entries.map((e) => e.textContent)).toEqual([
      expect.stringContaining("The newest one"),
      expect.stringContaining("The first one"),
    ]);
    // The first page names the path; the next, the cursor.
    expect(mocks.promotions.mock.calls.map(([param]) => param)).toEqual([
      { path: { model_id: "m9" }, query: {} },
      "c2",
    ]);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("says a member who cannot read runs cannot choose evidence, rather than that none exists", async () => {
    const user = userEvent.setup();
    renderDetail({ canPromote: true, canReadRuns: false });

    await user.click(await screen.findByRole("button", { name: "Promote" }));
    const dialog = await screen.findByTestId("promote-dialog");

    expect(within(dialog).getByTestId("evidence-runs")).toHaveTextContent(
      "Your role cannot read experiment runs (research.manage)",
    );
    expect(within(dialog).getByTestId("evidence-runs")).not.toHaveTextContent(
      /No recorded val or test evaluation/,
    );
    expect(mocks.runs).not.toHaveBeenCalled();
  });

  it("offers the demotion of an active version", async () => {
    mocks.model.mockResolvedValue({
      success: true,
      data: candidate({ status: "active" }),
    });
    renderDetail(OWNER);

    expect(
      await screen.findByRole("button", { name: "Demote" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Promote" })).toBeNull();
  });

  it("offers neither to a member without models.promote, nor reads the runs without research.manage", async () => {
    renderDetail();

    await screen.findByTestId("model-title");
    expect(screen.queryByRole("button", { name: "Promote" })).toBeNull();
    expect(mocks.runs).not.toHaveBeenCalled();
  });

  it("never offers to promote or demote a built-in", async () => {
    mocks.model.mockResolvedValue({ success: true, data: builtin() });
    renderDetail(OWNER);

    expect(await screen.findByTestId("model-title")).toHaveTextContent(
      "Baseline (TF-IDF)",
    );
    expect(
      screen.queryByRole("button", { name: /promote|demote/i }),
    ).toBeNull();
    expect(screen.getByTestId("model-artifact")).toHaveTextContent(
      "A built-in: its scorer is this build's code",
    );
    expect(screen.queryByTestId("model-checksum")).toBeNull();
    expect(screen.getByTestId("model-campaigns")).toHaveTextContent(
      "As the default, it also scores every campaign whose policy names no model.",
    );
  });

  it("shows the version's audit history to an audit.view holder", async () => {
    renderDetail({ canViewAudit: true });

    await screen.findByTestId("model-title");
    await vi.waitFor(() =>
      expect(mocks.history).toHaveBeenCalledWith(
        expect.objectContaining({
          query: expect.objectContaining({
            subject_type: "model_version",
            subject_id: "m9",
          }),
        }),
      ),
    );
  });

  it("says a version it cannot read is not found", async () => {
    mocks.model.mockRejectedValue({
      success: false,
      error: {
        code: "not_found",
        title: "Not found",
        detail: "Model not found",
      },
    });
    renderDetail();

    expect(await screen.findByText("Model not found")).toBeInTheDocument();
  });
});

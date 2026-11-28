import type { ExperimentRunDetailOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  COMMIT,
  CONFIG_SHA,
  DATA_SHA,
  interval,
  notRunDetail,
  runCalibration,
  runDetail,
  runThreshold,
  thresholdChoice,
  thresholdComparison,
  thresholdFigures,
  thresholdRunDetail,
} from "@/test/experiments";

const api = vi.hoisted(() => ({ run: vi.fn() }));
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    experimentRunsGetOptions: (
      o: Parameters<typeof actual.experimentRunsGetOptions>[0],
    ) => ({
      ...actual.experimentRunsGetOptions(o),
      queryFn: () => api.run(o.path.run_id),
    }),
  };
});

import { RunDetail } from "./run-detail";

function showing(run: ExperimentRunDetailOut) {
  api.run.mockResolvedValue({ success: true, data: run });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <RunDetail runId={run.id} />
    </QueryClientProvider>,
  );
  return screen.findByTestId("run-detail");
}

describe("RunDetail", () => {
  beforeEach(() => {
    api.run.mockReset();
  });

  it("heads the page with the experiment, its kind and purpose", async () => {
    await showing(runDetail());

    expect(screen.getByTestId("run-title")).toHaveTextContent("phase1-parity");
    expect(screen.getByTestId("run-kind")).toHaveTextContent("Evaluation");
    expect(screen.getByTestId("run-purpose")).toHaveTextContent("Selection");
    expect(screen.getByRole("link", { name: "Experiments" })).toHaveAttribute(
      "href",
      "/experiments",
    );
    expect(screen.queryByTestId("run-test-looks")).toBeNull();
    expect(api.run).toHaveBeenCalledWith("r2");
  });

  it("shows the provenance: config and hash, dataset version and checksum, commit, model, seed, fingerprint", async () => {
    await showing(runDetail({ artifacts: { bundle_sha256: "e".repeat(64) } }));
    const card = screen.getByTestId("run-provenance");

    expect(within(card).getByTestId("run-config-path")).toHaveTextContent(
      "experiments/benchmark/phase1-parity.toml",
    );
    expect(within(card).getByTestId("run-config-sha256")).toHaveTextContent(
      CONFIG_SHA,
    );
    const version = within(card).getByTestId("run-dataset-version");
    expect(version).toHaveTextContent("wts-synthetic v1");
    expect(within(version).getByRole("link")).toHaveAttribute(
      "href",
      "/datasets/versions/dv1",
    );
    expect(within(card).getByTestId("run-data-sha256")).toHaveTextContent(
      DATA_SHA,
    );
    expect(within(card).getByTestId("run-commit")).toHaveTextContent(COMMIT);
    expect(within(card).getByTestId("run-tree")).toHaveTextContent(
      "clean tree",
    );
    expect(
      within(within(card).getByTestId("run-model")).getByRole("link", {
        name: "baseline 1.0",
      }),
    ).toHaveAttribute("href", "/models/m1");
    expect(within(card).getByTestId("run-seed")).toHaveTextContent("0");
    expect(within(card).getByTestId("run-bundle-sha256")).toHaveTextContent(
      "e".repeat(64),
    );
    expect(within(card).getByTestId("run-code-fingerprint")).toHaveTextContent(
      "apps/api/src/intentguard/scoring a319e52f",
    );
    expect(card).toHaveTextContent("threshold 0.5, review 0.4 – 0.6");
    expect(card).toHaveTextContent("The project");
  });

  it("says a run saved without a config can never be a final run, and a commit not recorded", async () => {
    await showing(
      runDetail({
        config_path: "",
        config_sha256: "",
        commit: "",
        dirty: null,
      }),
    );

    expect(screen.getByTestId("run-config-path")).toHaveTextContent(
      "can never be a final run",
    );
    expect(screen.getByTestId("run-commit")).toHaveTextContent("Not recorded");
    expect(screen.getByTestId("run-tree")).toHaveTextContent(
      "tree state not recorded",
    );
  });

  it("lists the figures with their intervals, and the false stops and continues", async () => {
    await showing(runDetail());

    expect(screen.getByTestId("run-figure-accuracy")).toHaveTextContent(
      "Accuracy0.6670.208 – 0.939Wilson, n = 3",
    );
    expect(screen.getByTestId("run-figure-macro_f1")).toHaveTextContent(
      "Macro F10.5560.200 – 1.000bootstrap, n = 3",
    );
    expect(screen.getByTestId("run-figure-false_stop_rate")).toHaveTextContent(
      "False stop rate0.000—",
    );
    expect(screen.getByTestId("run-false-counts")).toHaveTextContent(
      "0 false stops (Interested decided Disengaged) and 1 false continue",
    );
  });

  it("draws the confusion matrix, gold down and predicted across", async () => {
    await showing(runDetail());
    const matrix = screen.getByTestId("run-confusion");

    expect(
      within(matrix).getByTestId("confusion-DISENGAGED-INTERESTED"),
    ).toHaveTextContent("1");
    expect(
      within(matrix).getByTestId("confusion-INTERESTED-INTERESTED"),
    ).toHaveTextContent("1");
    expect(
      within(matrix)
        .getAllByRole("columnheader")
        .map((h) => h.textContent),
    ).toEqual([
      "Gold \\ predicted",
      "Interested",
      "Uncertain",
      "Disengaged",
      "Items",
    ]);
  });

  it("gives the accuracy per scenario with its items, and says the data names no style", async () => {
    await showing(runDetail());

    expect(
      screen.getByTestId("by-scenario-explicit_rejection"),
    ).toHaveTextContent("Explicit rejection1 of 20.500");
    expect(screen.getByTestId("by-style")).toHaveTextContent(
      "This dataset names no style for its items.",
    );
  });

  it("lists the item rows by key, labels and score, the wrong ones on their own when asked", async () => {
    const user = userEvent.setup();
    await showing(runDetail());
    const card = screen.getByTestId("run-rows");

    expect(card).toHaveTextContent("3 items, 1 wrong.");
    expect(within(card).getAllByTestId("run-row-item")).toHaveLength(3);
    expect(within(card).getAllByTestId("run-row-item")[1]).toHaveTextContent(
      "wts-009Explicit rejection—DisengagedDisengaged0.020opt out",
    );

    await user.click(
      within(card).getByRole("checkbox", {
        name: "Only the items it got wrong",
      }),
    );

    const wrong = within(card).getAllByTestId("run-row-item");
    expect(wrong).toHaveLength(1);
    expect(wrong[0]).toHaveAttribute("data-wrong", "true");
    expect(wrong[0]).toHaveTextContent("wts-010");
  });

  it("says how often the owner read the test split, for a test-split run", async () => {
    await showing(
      runDetail({
        split: "test",
        purpose: "final",
        selected_by_id: "r1",
        test_looks: 2,
      }),
    );
    const note = screen.getByTestId("run-test-looks");

    expect(note).toHaveTextContent(
      "The project has read the test split of wts-synthetic v1 2 times.",
    );
    expect(within(note).getByRole("link")).toHaveAttribute(
      "href",
      "/experiments/runs/r1",
    );
  });

  it("says whether a reproduction repeated its final run", async () => {
    await showing(
      runDetail({
        split: "test",
        purpose: "reproduction",
        selected_by_id: "r1",
        reproduced: false,
        test_looks: 3,
        is_project: false,
      }),
    );

    expect(screen.getByTestId("run-test-looks")).toHaveTextContent(
      "Your organization has read the test split of wts-synthetic v1 3 times.",
    );
    expect(screen.getByTestId("run-reproduced")).toHaveTextContent(
      "Not reproduced: its rows differ from the final run's.",
    );
  });

  it("shows a train run that ran: its training block, its probe and its artifacts", async () => {
    await showing(
      runDetail({
        kind: "train",
        artifacts: {
          training: { rung: "tfidf", family: "tfidf", seed: 0, items: 22 },
          probe: {
            steps: 1,
            seconds_per_step: 0.2,
            planned_steps: 1,
            predicted_seconds: 0.2,
            limit_seconds: 1800,
          },
          bundle_sha256: "f".repeat(64),
          bundle_size: 6144,
          checks: { parity: true },
        },
      }),
    );

    expect(screen.getByTestId("run-training-block")).toHaveTextContent(
      "items22",
    );
    expect(screen.getByTestId("run-probe")).toHaveTextContent(
      "Timed1 steps at 0.2 s per step",
    );
    expect(screen.getByTestId("run-probe-predicted")).toHaveTextContent("0 s");
    const artifacts = screen.getByTestId("run-artifact-entries");
    expect(artifacts).toHaveTextContent("bundle_size6144");
    expect(artifacts).toHaveTextContent('checks{"parity":true}');
    // The bundle's checksum stands in the provenance, not twice.
    expect(artifacts).not.toHaveTextContent("bundle_sha256");
    expect(screen.getByTestId("run-bundle-sha256")).toHaveTextContent(
      "f".repeat(64),
    );
    expect(screen.queryByTestId("run-not-run")).toBeNull();
  });

  it("keeps the environment behind a disclosure, and says a dirty tree", async () => {
    const user = userEvent.setup();
    await showing(runDetail({ dirty: true }));

    expect(screen.getByTestId("run-tree")).toHaveTextContent(
      "uncommitted changes (dirty)",
    );
    const environment = screen.getByTestId("run-environment");
    await user.click(within(environment).getByText(/^Environment/));
    expect(environment).toHaveAttribute("open");
    expect(environment).toHaveTextContent("python3.14.7");
    expect(environment).not.toHaveTextContent("code_fingerprint");
  });

  it("shows a probe-refused train run as not run, with the probe's figures alone", async () => {
    await showing(notRunDetail());

    expect(screen.getByTestId("run-not-run")).toHaveTextContent("Not run");
    const card = screen.getByTestId("run-not-run-card");
    expect(within(card).getByTestId("run-probe")).toHaveTextContent(
      "Timed20 steps at 4.1 s per step",
    );
    expect(within(card).getByTestId("run-probe-predicted")).toHaveTextContent(
      "2.7 h",
    );
    expect(card).toHaveTextContent("Limit30 min");
    expect(screen.queryByTestId("run-figures-card")).toBeNull();
    expect(screen.queryByTestId("run-confusion")).toBeNull();
    expect(screen.queryByTestId("run-rows")).toBeNull();
    expect(screen.getByTestId("run-training-block")).toHaveTextContent(
      "rungsetfit",
    );
  });

  it("shows a calibrate run's calibration with its reliability table, before and after", async () => {
    await showing(
      runDetail({ kind: "calibrate", calibration: runCalibration() }),
    );
    const card = screen.getByTestId("run-calibration");

    expect(
      within(card).getByTestId("run-calibration-method"),
    ).toHaveTextContent("Platt");
    expect(card).toHaveTextContent(
      "9 items the model judged; the figures are over 9 items Interested or Disengaged",
    );
    expect(card).toHaveTextContent("6 items guards decided, 7 Uncertain items");
    expect(card).toHaveTextContent("5 folds · 10 bins · seed 0");
    expect(
      within(card).getByTestId("run-calibration-targets"),
    ).toHaveTextContent("Interested 1, Disengaged 0");
    expect(card).toHaveTextContent("1 / (1 + exp(−(4.2 × score − 2.1)))");
    expect(within(card).getByTestId("calibration-brier")).toHaveTextContent(
      "Brier scoren = 90.2100.110 – 0.3300.1400.060 – 0.250",
    );
    const bins = within(card).getAllByTestId("reliability-bin");
    expect(bins).toHaveLength(10);
    // Before: four items in 0.1–0.2, none Interested; after, they moved to 0.0–0.1.
    expect(bins[1]).toHaveTextContent("0.1–0.240.1500.0000empty");
    expect(bins[0]).toHaveTextContent("0.0–0.10empty40.0200.000");
  });

  it("shows no thresholds for a run of another kind", async () => {
    await showing(runDetail());

    expect(screen.queryByTestId("run-threshold")).toBeNull();
  });

  it("shows a threshold selection's choices per cost ratio, with its scores, items and ties", async () => {
    await showing(thresholdRunDetail());
    const card = screen.getByTestId("run-threshold");

    expect(screen.getByTestId("run-kind")).toHaveTextContent("Threshold");
    expect(within(card).getByTestId("threshold-stage")).toHaveTextContent(
      "Selection: chosen on these rows",
    );
    expect(within(card).getByTestId("threshold-source")).toHaveAttribute(
      "href",
      "/experiments/runs/r-source-0001",
    );
    expect(within(card).getByTestId("threshold-score-kind")).toHaveTextContent(
      "Calibrated scores",
    );
    expect(within(card).getByTestId("threshold-calibration")).toHaveTextContent(
      "Platt: 1 / (1 + exp(−(4.2 × score − 2.1)))",
    );
    expect(within(card).getByTestId("threshold-counts")).toHaveTextContent(
      "8 stop-or-continue items (3 Interested, 5 Disengaged) of 17; 9 Uncertain items counted apart",
    );
    expect(card).toHaveTextContent(
      "2 stop-or-continue items guards decided, the same under every policy",
    );
    expect(card).toHaveTextContent("7 thresholds and 28 bands");
    // The tie rule, stated once beside the candidates.
    expect(card).toHaveTextContent(
      "A tie goes to the threshold nearest 0.5, then the lower",
    );
    // The generic figures are the config's own policy, not a chosen one.
    expect(screen.getByTestId("run-own-policy-note")).toHaveTextContent(
      "scored under its config's own policy (threshold 0.5, review 0.4 – 0.6), not under any threshold or band chosen",
    );
    // Each ratio's table is named by its heading.
    expect(
      within(card).getByRole("table", { name: /^5 : 1/ }),
    ).toBeInTheDocument();
    expect(within(card).getByTestId("threshold-settings")).toHaveTextContent(
      "C_FS : C_FC of 1 and 5 to 1; a review costs 0.1; by expected loss and accuracy",
    );

    const ratios = within(card).getAllByTestId("threshold-ratio");
    expect(ratios.map((r) => r.getAttribute("data-ratio"))).toEqual(["1", "5"]);
    const first = within(ratios[0]).getAllByTestId("threshold-choice");
    expect(
      first.map(
        (row) =>
          `${row.getAttribute("data-policy")}/${row.getAttribute("data-objective")}`,
      ),
    ).toEqual([
      "two_way/expected_loss",
      "two_way/accuracy",
      "three_way/expected_loss",
      "three_way/accuracy",
      "analytic/analytic",
    ]);
    // The two-way threshold tied with two other candidates; the band did not tie.
    expect(within(first[0]).getByTestId("threshold-values")).toHaveTextContent(
      "0.4245tied with 2 more",
    );
    expect(within(first[2]).queryByTestId("threshold-tied")).toBeNull();
    expect(first[2]).toHaveTextContent("Three-way, review 0.1");
    expect(within(first[2]).getByTestId("threshold-values")).toHaveTextContent(
      "0.35 – 0.6",
    );
    expect(within(first[2]).getByTestId("threshold-loss")).toHaveTextContent(
      "0.0500[0.0000, 0.1500]",
    );
    expect(within(first[2]).getByTestId("threshold-reviews")).toHaveTextContent(
      "4 of 80.500 [0.215, 0.785]",
    );
    expect(within(first[2]).getByTestId("threshold-forced")).toHaveTextContent(
      "2 of 9",
    );
    expect(first[0]).toHaveTextContent("Two-wayby expected loss");
    expect(first[4]).toHaveTextContent("Analyticat C_FC / (C_FS + C_FC)");

    const second = within(ratios[1]).getAllByTestId("threshold-choice");
    expect(
      within(second[1]).getByTestId("threshold-false-stops"),
    ).toHaveTextContent("1 of 30.333 [0.061, 0.792]");
    expect(
      within(second[1]).getByTestId("threshold-false-continues"),
    ).toHaveTextContent("1 of 50.200 [0.036, 0.624]");
    // A loss above 1 is drawn against the ratio's largest bound, never off the bar.
    expect(within(second[0]).getByTestId("threshold-loss")).toHaveTextContent(
      "0.6250[0.0000, 1.8750]",
    );
    expect(within(card).queryByTestId("threshold-comparisons")).toBeNull();
  });

  it("shows a threshold test run's frozen choices and its comparisons with their verdicts", async () => {
    await showing(
      thresholdRunDetail({
        split: "test",
        purpose: "final",
        selected_by_id: "r-threshold-0001",
        threshold: runThreshold({
          stage: "test",
          source_run_id: null,
          candidates: null,
          choices: runThreshold().choices.map((c) => ({ ...c, tied: null })),
          comparisons: [
            thresholdComparison(),
            thresholdComparison({
              chosen_by: "analytic",
              difference: {
                estimate: -0.25,
                low: -0.5,
                high: -0.125,
                n: 8,
                method: "percentile_bootstrap",
                confidence: 0.95,
              },
              verdict: "supported",
            }),
          ],
        }),
      }),
    );
    const card = screen.getByTestId("run-threshold");

    expect(within(card).getByTestId("threshold-stage")).toHaveTextContent(
      "Test: the selection's choices, frozen",
    );
    expect(within(card).getByTestId("threshold-source")).toHaveAttribute(
      "href",
      "/experiments/runs/r-threshold-0001",
    );
    expect(within(card).queryByTestId("threshold-tied")).toBeNull();
    expect(card).not.toHaveTextContent("Candidates");
    const rows = within(
      within(card).getByTestId("threshold-comparisons"),
    ).getAllByTestId("threshold-comparison");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent(
      "5 : 1Two-wayExpected loss against accuracy",
    );
    expect(
      within(rows[0]).getByTestId("threshold-difference"),
    ).toHaveTextContent("-0.1250[-0.5000, 0.2500], bootstrap, n = 8");
    expect(within(rows[0]).getByTestId("threshold-verdict")).toHaveAttribute(
      "data-verdict",
      "inconclusive",
    );
    expect(within(rows[1]).getByTestId("threshold-verdict")).toHaveTextContent(
      "Supported",
    );
    expect(rows[1]).toHaveTextContent("C_FC / (C_FS + C_FC) against accuracy");
  });

  it("gives a negative verdict the weight of a positive one, and an inconclusive one recedes", async () => {
    await showing(
      thresholdRunDetail({
        split: "test",
        purpose: "final",
        threshold: runThreshold({
          stage: "test",
          candidates: null,
          comparisons: [
            thresholdComparison({ verdict: "supported" }),
            thresholdComparison({ verdict: "not_supported" }),
            thresholdComparison({ verdict: "inconclusive" }),
          ],
        }),
      }),
    );
    const [supported, notSupported, inconclusive] =
      screen.getAllByTestId("threshold-verdict");

    expect(notSupported.className).toBe(supported.className);
    expect(inconclusive.className).not.toBe(supported.className);
    expect(
      within(screen.getByTestId("run-threshold")).getByRole("table", {
        name: "Against the accuracy choice",
      }),
    ).toBeInTheDocument();
  });

  it("prints losses and differences at the recorded four places, bounds in brackets", async () => {
    await showing(
      thresholdRunDetail({
        split: "test",
        purpose: "final",
        threshold: runThreshold({
          stage: "test",
          candidates: null,
          choices: [
            thresholdChoice({
              tied: null,
              figures: thresholdFigures({
                loss: interval(0.0125, 0.0004, 0.0375, "percentile_bootstrap"),
              }),
            }),
          ],
          comparisons: [
            thresholdComparison({
              difference: interval(
                -0.0021,
                -0.0042,
                -0.0004,
                "percentile_bootstrap",
                500,
              ),
              verdict: "supported",
            }),
          ],
        }),
      }),
    );

    expect(screen.getByTestId("threshold-loss")).toHaveTextContent(
      "0.0125[0.0004, 0.0375]",
    );
    // A bound just below zero never reads as -0.000 beside "excludes zero".
    expect(screen.getByTestId("threshold-difference")).toHaveTextContent(
      "-0.0021[-0.0042, -0.0004], bootstrap, n = 500",
    );
  });

  it("says a run that chose no band has no three-way band", async () => {
    await showing(
      thresholdRunDetail({
        threshold: runThreshold({
          settings: {
            cost_ratios: [1, 5],
            review_costs: [],
            objectives: ["expected_loss", "accuracy"],
          },
        }),
      }),
    );

    expect(screen.getByTestId("threshold-settings")).toHaveTextContent(
      "C_FS : C_FC of 1 and 5 to 1; no three-way band; by expected loss and accuracy",
    );
  });

  it("says when the run is not found", async () => {
    api.run.mockImplementation(async () => {
      throw {
        success: false,
        error: { code: "not_found", title: "Experiment run not found" },
      };
    });
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <RunDetail runId="nope" />
      </QueryClientProvider>,
    );

    expect(
      await screen.findByText("Experiment run not found"),
    ).toBeInTheDocument();
  });
});

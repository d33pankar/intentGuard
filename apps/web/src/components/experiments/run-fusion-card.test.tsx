import type { ExperimentRunDetailOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  fusionFiguresOf,
  fusionRunDetail,
  fusionTestBlock,
  runFusion,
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
  return screen.findByTestId("run-fusion");
}

/** The table's rows by pattern, each row's text. */
function rowsOf(card: HTMLElement) {
  return within(within(card).getByTestId("fusion-table")).getAllByTestId(
    "fusion-pattern-row",
  );
}

describe("a fusion run's page (slice 4.9)", () => {
  beforeEach(() => {
    api.run.mockReset();
  });

  it("shows the block's settings and costs, never the generic item cards", async () => {
    const card = await showing(fusionRunDetail());

    expect(screen.getByTestId("run-kind")).toHaveTextContent("Fusion");
    expect(within(card).getByTestId("fusion-stage")).toHaveTextContent(
      "Selection: weights chosen on val, learned fitted on train",
    );
    expect(within(card).getByTestId("fusion-score-kind")).toHaveTextContent(
      "Calibrated scores",
    );
    expect(within(card).getByTestId("fusion-counts")).toHaveTextContent(
      "train: 20 cases, 60 texts (7 Disengaged, 7 Interested, 6 Uncertain)",
    );
    expect(within(card).getByTestId("fusion-band")).toHaveTextContent(
      "threshold 0.5, review 0.4 – 0.6, for every method",
    );
    expect(within(card).getByTestId("fusion-within-channel")).toHaveTextContent(
      "The channel's newest scored communication",
    );
    expect(within(card).getByTestId("fusion-conflicts")).toHaveTextContent(
      "An Interested and a Disengaged channel in one case go to review",
    );
    expect(within(card).getByTestId("fusion-costs")).toHaveTextContent(
      "C_FS : C_FC of 5 to 1; a review costs 0.2",
    );
    expect(within(card).getByTestId("fusion-grid")).toHaveTextContent(
      "0, 0.5, 1 and 2 per channel (call, email, form), not all 0",
    );
    expect(within(card).getByTestId("fusion-regularization")).toHaveTextContent(
      "C of 0.01, 0.1, 1, 10 and 100",
    );
    expect(within(card).queryByTestId("fusion-selection-run")).toBeNull();
    // A fusion run records no item rows: the generic cards would be empty.
    expect(screen.getByTestId("run-fusion-scope-note")).toBeInTheDocument();
    expect(screen.queryByTestId("run-figures-card")).toBeNull();
    expect(screen.queryByTestId("run-threshold")).toBeNull();
    expect(screen.queryByText("wtsm-001")).toBeNull();
    expect(screen.queryByText("wtsm-001-call")).toBeNull();
  });

  it("shows the weights chosen and the learned numbers fitted, with their candidates", async () => {
    const card = await showing(fusionRunDetail());

    expect(within(card).getByTestId("fusion-weights")).toHaveTextContent(
      "call 2, email 0.5, form 1",
    );
    expect(within(card).getByTestId("fusion-weighted")).toHaveTextContent(
      "Val loss 0.2143, chosen by expected loss from 63 grid points, tied with 2 more.",
    );
    const learned = within(card).getByTestId("fusion-learned");
    expect(
      within(learned).getByTestId("fusion-learned-choice"),
    ).toHaveTextContent("Fitted at C = 1 on 30 train rows, val loss 0.1875.");
    expect(within(learned).getByTestId("fusion-fit-rows")).toHaveTextContent(
      "Fitted on 30 train rows (18 Disengaged, 12 Interested): each a case under a pattern that reaches the band",
    );
    expect(within(learned).getByTestId("learned-intercept")).toHaveTextContent(
      "-1.25",
    );
    const channels = within(learned).getAllByTestId("learned-channel");
    expect(
      channels.map((row) => [
        row.getAttribute("data-channel"),
        within(row).getByTestId("learned-score").textContent,
        within(row).getByTestId("learned-presence").textContent,
      ]),
    ).toEqual([
      ["call", "2.5", "0.1"],
      ["email", "1.75", "-0.2"],
      ["form", "0.5", "0.05"],
    ]);
    expect(
      within(learned).getByRole("link", { name: "the fusion run r-fusion" }),
    ).toHaveAttribute("href", "/experiments/runs/r-fusion-0001");
    expect(within(learned).getByTestId("fusion-candidates")).toHaveTextContent(
      "C = 1: val loss 0.1875 (chosen)",
    );
    expect(within(learned).getByTestId("fusion-candidates")).toHaveTextContent(
      "C = 100: refused (no fit converged)",
    );
    // Nothing on the page is a number a member could type into a policy.
    expect(within(card).queryByRole("textbox")).toBeNull();
    expect(within(card).queryByRole("spinbutton")).toBeNull();
  });

  it("lays the seven patterns out as rows, every pattern last, with three method groups", async () => {
    const card = await showing(fusionRunDetail());
    const rows = rowsOf(card);

    expect(rows.map((row) => row.getAttribute("data-pattern"))).toEqual([
      "call",
      "email",
      "form",
      "call+email",
      "call+form",
      "email+form",
      "call+email+form",
      "all",
    ]);
    expect(rows[3]).toHaveTextContent("Call and email");
    expect(rows[6]).toHaveTextContent("All three");
    expect(rows[7]).toHaveTextContent("Every pattern");
    expect(
      within(card)
        .getAllByTestId("fusion-method-group")
        .map((group) => group.textContent),
    ).toEqual(["Average", "Weighted", "Learned"]);

    // Weighted under call and email: accuracy with its Wilson interval, and the loss.
    const callEmail = rows[3];
    const accuracy = within(callEmail)
      .getAllByTestId("fusion-accuracy")
      .find((cell) => cell.getAttribute("data-method") === "weighted");
    expect(accuracy).toHaveTextContent("0.550[0.190, 0.850]");
    const loss = within(callEmail)
      .getAllByTestId("fusion-loss")
      .find((cell) => cell.getAttribute("data-method") === "weighted");
    expect(loss).toHaveTextContent("0.2400");
    expect(rows[3]).toHaveTextContent("4 cases");
    // Each accuracy cell names its interval: Wilson's on a pattern, a case bootstrap over every pattern.
    const onPattern = within(rows[3]).getAllByTestId("fusion-interval-method");
    expect(onPattern.map((cell) => cell.textContent)).toEqual([
      "Wilson",
      "Wilson",
      "Wilson",
    ]);
    const overAll = within(rows[7]).getAllByTestId("fusion-interval-method");
    expect(overAll.map((cell) => cell.textContent)).toEqual([
      "case bootstrap",
      "case bootstrap",
      "case bootstrap",
    ]);
    expect(rows[7]).toHaveTextContent("4 cases, 28 case patterns");
    // A pattern with no stop-or-continue case has no loss.
    expect(within(rows[2]).getAllByTestId("fusion-loss")[0]).toHaveTextContent(
      "—",
    );
  });

  it("gives every method's counts over every pattern", async () => {
    const card = await showing(fusionRunDetail());
    const overall = within(card).getAllByTestId("fusion-overall-row");

    expect(overall.map((row) => row.getAttribute("data-method"))).toEqual([
      "average",
      "weighted",
      "learned",
    ]);
    expect(
      within(overall[0]).getByTestId("fusion-false-continues"),
    ).toHaveTextContent("1");
    expect(within(overall[0]).getByTestId("fusion-forced")).toHaveTextContent(
      "1 of 1",
    );
  });

  it("says why learned was not run, and shows its group as not run", async () => {
    const block = runFusion({
      figures: fusionFiguresOf(["average", "weighted"]),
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
    const card = await showing(fusionRunDetail({ fusion: block }));

    expect(
      within(card).getByTestId("fusion-learned-not-run"),
    ).toHaveTextContent("Not run: train holds no DISENGAGED case.");
    expect(within(card).queryByTestId("learned-coefficients")).toBeNull();
    expect(within(card).getByTestId("fusion-fit-rows")).toHaveTextContent(
      "Train held 9 rows to fit on (9 Interested)",
    );
    expect(
      within(card)
        .getAllByTestId("fusion-method-group")
        .map((group) => group.textContent),
    ).toEqual(["Average", "Weighted", "Learned (not run)"]);
    for (const row of rowsOf(card)) {
      const learned = within(row)
        .getAllByTestId("fusion-cell")
        .filter((cell) => cell.getAttribute("data-method") === "learned");
      expect(learned).toHaveLength(1);
      expect(learned[0]).toHaveTextContent("Not run");
    }
    expect(
      within(card)
        .getAllByTestId("fusion-overall-row")
        .map((row) => row.getAttribute("data-method")),
    ).toEqual(["average", "weighted"]);
  });

  it("shows a test run's frozen choices, its selection run and the comparisons with their verdicts", async () => {
    const card = await showing(
      fusionRunDetail({
        id: "r-fusion-test",
        split: "test",
        purpose: "final",
        fusion: fusionTestBlock(),
      }),
    );

    expect(within(card).getByTestId("fusion-stage")).toHaveTextContent(
      "Test: the selection's choices, frozen",
    );
    expect(within(card).getByTestId("fusion-selection-run")).toHaveAttribute(
      "href",
      "/experiments/runs/r-fusion-0001",
    );
    expect(within(card).getByTestId("fusion-counts")).toHaveTextContent(
      "test: 24 cases, 72 texts",
    );
    const comparisons = within(card).getAllByTestId("fusion-comparison");
    expect(comparisons.map((c) => c.getAttribute("data-method"))).toEqual([
      "weighted",
      "learned",
    ]);
    expect(comparisons[0]).toHaveTextContent("Weighted minus average");
    expect(
      within(comparisons[0]).getByTestId("fusion-difference"),
    ).toHaveTextContent("-0.0625[-0.1875, 0.0625], bootstrap, n = 16");
    const verdicts = within(card).getAllByTestId("fusion-verdict");
    expect(verdicts.map((v) => v.textContent)).toEqual([
      "Inconclusive",
      "Not supported",
    ]);
    // Neutral words and tones: a verdict never says a method won, nor wears a status colour.
    expect(card).not.toHaveTextContent(/\bwins?\b|\bbeats?\b/i);
    for (const verdict of verdicts) {
      expect(verdict.className).not.toMatch(/emerald|red-|amber/);
    }
  });

  it("never makes up a band number the run did not record, and names its other rules", async () => {
    const recorded = runFusion();
    const card = await showing(
      fusionRunDetail({
        fusion: runFusion({
          settings: {
            ...recorded.settings,
            band: { threshold: 0.55 },
            within_channel: "mean",
            review_on_conflict: false,
          },
        }),
      }),
    );

    expect(within(card).getByTestId("fusion-band")).toHaveTextContent(
      "threshold 0.55, review not recorded – not recorded, for every method",
    );
    expect(within(card).getByTestId("fusion-within-channel")).toHaveTextContent(
      "The newest 20 scored communications per channel, averaged",
    );
    expect(within(card).getByTestId("fusion-conflicts")).toHaveTextContent(
      "Fused like any other case",
    );
  });

  it("says beside the verdicts that a provisional version's data is model-made, and not otherwise", async () => {
    const test = {
      id: "r-fusion-test",
      split: "test",
      purpose: "final",
      fusion: fusionTestBlock(),
    };
    const card = await showing(fusionRunDetail(test));

    const comparisons = within(card).getByTestId("fusion-comparisons");
    expect(
      within(comparisons).getByTestId("fusion-provisional"),
    ).toHaveTextContent("Provisional: model-written and model-labelled data.");
  });

  it("shows no provisional note for a version people labelled", async () => {
    const card = await showing(
      fusionRunDetail({
        id: "r-fusion-test",
        split: "test",
        purpose: "final",
        fusion: fusionTestBlock(),
        data_version: {
          id: "dv10",
          dataset_name: "wts-multichannel",
          version: 1,
          content_sha256: "c".repeat(64),
          provisional: false,
        },
      }),
    );

    expect(within(card).getByTestId("fusion-comparisons")).toBeInTheDocument();
    expect(within(card).queryByTestId("fusion-provisional")).toBeNull();
  });

  it("shows no fusion block for a run of another kind", async () => {
    api.run.mockResolvedValue({
      success: true,
      data: fusionRunDetail({ kind: "eval", fusion: null }),
    });
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <RunDetail runId="r-fusion-0001" />
      </QueryClientProvider>,
    );

    await screen.findByTestId("run-detail");
    expect(screen.queryByTestId("run-fusion")).toBeNull();
    expect(screen.queryByTestId("run-fusion-scope-note")).toBeNull();
    expect(screen.getByTestId("run-figures-card")).toBeInTheDocument();
  });
});

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  hypothesis,
  hypothesisAnalysis,
  hypothesisResult,
} from "@/test/experiments";

const api = vi.hoisted(() => ({ hypotheses: vi.fn() }));
// The real query key, the answer from the mock.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    experimentsHypothesesOptions: (
      o?: Parameters<typeof actual.experimentsHypothesesOptions>[0],
    ) => ({
      ...actual.experimentsHypothesesOptions(o),
      queryFn: () => api.hypotheses(),
    }),
  };
});

import { HypothesesPanel } from "./hypotheses-panel";

function renderPanel() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <HypothesesPanel />
    </QueryClientProvider>,
  );
}

const H2 = hypothesis({
  id: "H2",
  title: "Cost-chosen thresholds against accuracy-chosen ones",
  metric: "Test loss, cost-chosen minus accuracy-chosen threshold",
  protocol: "experiments/h2/README.md",
  analyses: [
    hypothesisAnalysis({
      dataset: "wts-calls",
      provisional: true,
      verdict: "mixed",
      supported: 1,
      inconclusive: 1,
      results: [
        hypothesisResult({
          key: "h2.wts-calls.baseline.5to1.loss_difference",
          label: "baseline at 5:1",
          estimate: -0.667,
          low: -1.274,
          high: -0.098,
          n: 51,
          runs: [
            {
              id: "run-h2",
              purpose: "final",
              model: "baseline",
              commit: "c".repeat(40),
            },
          ],
        }),
        hypothesisResult({
          key: "h2.wts-calls.baseline.2to1.loss_difference",
          label: "baseline at 2:1",
          verdict: "inconclusive",
          estimate: -0.078,
          low: -0.372,
          high: 0.196,
          n: 51,
        }),
      ],
    }),
  ],
});

describe("HypothesesPanel", () => {
  beforeEach(() => {
    api.hypotheses.mockReset();
    api.hypotheses.mockResolvedValue({
      success: true,
      data: { items: [hypothesis(), H2] },
    });
  });

  it("shows each hypothesis with its question, primary figure and protocol", async () => {
    renderPanel();

    const sections = await screen.findAllByTestId("hypothesis");
    expect(sections.map((s) => s.getAttribute("data-hypothesis"))).toEqual([
      "H1",
      "H2",
    ]);
    expect(
      within(sections[0]).getByRole("heading", { level: 3 }),
    ).toHaveTextContent(
      "H1 A trained model against the baseline and zero-shot",
    );
    expect(sections[0]).toHaveTextContent(
      "Primary figure: Macro F1, SetFit minus the other model (paired bootstrap)",
    );
    expect(sections[0]).toHaveTextContent("experiments/h1/README.md");
  });

  it("counts the verdicts it shows from the data, claiming no mix of its own", async () => {
    renderPanel();

    // H1 holds one supported and one inconclusive verdict, H2's analysis the same.
    expect(await screen.findByTestId("hypotheses-totals")).toHaveTextContent(
      "Of 4 verdicts, 2 supported, 2 inconclusive and 0 not supported.",
    );
    expect(screen.getByTestId("hypotheses-card")).not.toHaveTextContent(
      /most are inconclusive/i,
    );
  });

  it("gives each dataset version its verdict and tally, and says provisional where it is", async () => {
    renderPanel();

    const [h1] = await screen.findAllByTestId("hypothesis");
    const [frozen, calls] = within(h1).getAllByTestId("hypothesis-analysis");
    expect(frozen).toHaveAttribute("data-dataset", "wts-synthetic");
    expect(
      within(frozen).getAllByTestId("hypothesis-verdict")[0],
    ).toHaveTextContent(/^Inconclusive$/);
    expect(within(frozen).queryByTestId("run-provisional")).toBeNull();
    expect(calls).toHaveTextContent("wts-calls v0");
    expect(within(calls).getByTestId("run-provisional")).toBeInTheDocument();
    expect(
      within(calls).getAllByTestId("hypothesis-verdict")[0],
    ).toHaveTextContent("Supported (provisional)");
    expect(calls).toHaveTextContent(
      "1 supported, 0 inconclusive, 0 not supported",
    );
  });

  it("lists each result with its figure, interval and n, and links its runs", async () => {
    renderPanel();

    const sections = await screen.findAllByTestId("hypothesis");
    const results = within(sections[1]).getAllByTestId("hypothesis-result");
    expect(results.map((r) => r.getAttribute("data-key"))).toEqual([
      "h2.wts-calls.baseline.5to1.loss_difference",
      "h2.wts-calls.baseline.2to1.loss_difference",
    ]);
    expect(
      within(results[0]).getByTestId("hypothesis-figure"),
    ).toHaveTextContent("-0.667 [-1.274, -0.098]");
    expect(results[0]).toHaveTextContent("51");
    expect(
      within(results[0]).getByRole("link", { name: /Final, baseline/ }),
    ).toHaveAttribute("href", "/experiments/runs/run-h2");
    expect(
      within(results[1]).getByTestId("hypothesis-verdict"),
    ).toHaveTextContent("Inconclusive (provisional)");
  });

  it("links every run behind a comparison, the compared model's too", async () => {
    renderPanel();

    const [h1] = await screen.findAllByTestId("hypothesis");
    const [result] = within(
      within(h1).getAllByTestId("hypothesis-analysis")[1],
    ).getAllByTestId("hypothesis-result");
    expect(
      within(result)
        .getAllByRole("link")
        .map((link) => link.getAttribute("href")),
    ).toEqual([
      "/experiments/runs/run-setfit",
      "/experiments/runs/run-baseline",
    ]);
  });

  it("says so when no summary is committed", async () => {
    api.hypotheses.mockResolvedValue({ success: true, data: { items: [] } });

    renderPanel();

    expect(await screen.findByTestId("hypotheses-empty")).toBeInTheDocument();
  });

  it("says why it shows nothing when the API refuses", async () => {
    api.hypotheses.mockRejectedValue({
      success: false,
      error: {
        code: "forbidden",
        title: "Forbidden",
        detail: "Your role cannot read the research runs",
      },
    });

    renderPanel();

    expect(
      await screen.findByText(/cannot read the research runs/),
    ).toBeInTheDocument();
  });
});

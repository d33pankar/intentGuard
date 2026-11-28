import type {
  HypothesisAnalysisOut,
  HypothesisOut,
  HypothesisResultOut,
  HypothesisRunOut,
} from "@intentguard/api-client";
import { counted } from "@/lib/batches";
import { runPurposeLabel } from "@/lib/experiments/vocabulary";
import { labelOf } from "@/lib/format";

/*
 * The thesis hypotheses' verdicts as the Experiments page words them (slice
 * 4.12). The API is the authority: the committed summaries are written from the
 * run exports and held to them by a test, so nothing here computes a figure.
 */

const VERDICT_LABELS: Readonly<Record<string, string>> = {
  supported: "Supported",
  "not supported": "Not supported",
  inconclusive: "Inconclusive",
  mixed: "Mixed",
};

/** A verdict as the protocol names it, or `mixed` when an analysis' results differ. */
export function verdictLabel(verdict: string): string {
  return labelOf(VERDICT_LABELS, verdict);
}

/** The dataset version an analysis reads: "wts-calls v0". */
export function analysisName(analysis: HypothesisAnalysisOut): string {
  return `${analysis.dataset} v${analysis.dataset_version}`;
}

/** How many of an analysis' results ended each way: "3 supported, 9 inconclusive, 0 not supported". */
export function tallyText(analysis: HypothesisAnalysisOut): string {
  return [
    `${analysis.supported} supported`,
    `${analysis.inconclusive} inconclusive`,
    `${analysis.not_supported} not supported`,
  ].join(", ");
}

// The summaries hold figures at the precision their protocol prints: three
// places, or four for H3's losses. Three at least, so 0.1 reads 0.100.
const FIGURE = new Intl.NumberFormat("en", {
  minimumFractionDigits: 3,
  maximumFractionDigits: 4,
});

export function formatEstimate(value: number): string {
  return FIGURE.format(value);
}

/** A result's figure with its 95% interval: "0.363 [0.260, 0.475]". */
export function resultFigure(
  result: Pick<HypothesisResultOut, "estimate" | "low" | "high">,
): string {
  const [estimate, low, high] = [result.estimate, result.low, result.high].map(
    formatEstimate,
  );
  return `${estimate} [${low}, ${high}]`;
}

/** A run behind a result, in words: "Final, h1-calls-setfit". */
export function runLinkLabel(run: HypothesisRunOut): string {
  return `${runPurposeLabel(run.purpose)}, ${run.model}`;
}

/** How many verdicts the summaries hold in all, and how each ended. */
export interface VerdictTotals {
  total: number;
  supported: number;
  inconclusive: number;
  notSupported: number;
}

/** The verdicts of every analysis of every hypothesis, counted from the data shown. */
export function verdictTotals(
  hypotheses: readonly HypothesisOut[],
): VerdictTotals {
  const totals = { total: 0, supported: 0, inconclusive: 0, notSupported: 0 };
  for (const analysis of hypotheses.flatMap((h) => h.analyses)) {
    totals.supported += analysis.supported;
    totals.inconclusive += analysis.inconclusive;
    totals.notSupported += analysis.not_supported;
  }
  totals.total = totals.supported + totals.inconclusive + totals.notSupported;
  return totals;
}

/** "Of 30 verdicts, 5 are supported, 25 inconclusive and 0 not supported." */
export function totalsText(totals: VerdictTotals): string {
  return `Of ${counted(totals.total, "verdict", "verdicts")}, ${totals.supported} supported, ${totals.inconclusive} inconclusive and ${totals.notSupported} not supported.`;
}

import type {
  CalibrationMetricsOut,
  IntervalOut,
  ReliabilityBinOut,
} from "@intentguard/api-client";
import { IntervalBar, ShareBar } from "@/components/experiments/share-bar";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { annotationLabelName } from "@/lib/datasets/vocabulary";
import {
  edgeDigits,
  labelsText,
  reliabilityRows,
} from "@/lib/experiments/calibration";
import { formatFigure, formatInterval } from "@/lib/experiments/metrics";

/*
 * A calibration's figures (ADR-0031), on a run's page and a model's: the
 * Brier score and the expected calibration error before (the raw score) and
 * after (the calibrated score, out of fold), each with its interval, and the
 * reliability table. Tables and CSS bars only; lower is better for both.
 */

function IntervalCell({ interval }: { interval: IntervalOut }) {
  return (
    <TableCell className="tabular-nums">
      <span className="flex items-center gap-3">
        <span className="w-12 text-right">
          {formatFigure(interval.estimate)}
        </span>
        <span className="text-xs text-muted-foreground">
          {formatInterval(interval)}
        </span>
      </span>
      <span className="mt-1 block">
        <IntervalBar value={interval.estimate} interval={interval} />
      </span>
    </TableCell>
  );
}

/** Brier and ECE, before and after, with their 95% bootstrap intervals. */
export function CalibrationFiguresTable({
  metrics,
}: {
  metrics: CalibrationMetricsOut;
}) {
  const rows = [
    { key: "brier", label: "Brier score", figure: metrics.brier },
    { key: "ece", label: "Expected calibration error", figure: metrics.ece },
  ] as const;
  return (
    <div className="space-y-2">
      <p
        className="text-xs text-muted-foreground"
        data-testid="calibration-scored"
      >
        Before and after score the{" "}
        {labelsText(metrics.scored_labels, annotationLabelName)} items the model
        judged only ({metrics.n} of them), whatever the method was fitted to:
        the figures of every calibration compare alike.
      </p>
      <Table data-testid="calibration-figures">
        <TableHeader>
          <TableRow>
            <TableHead>Figure (lower is better)</TableHead>
            <TableHead>Before (raw)</TableHead>
            <TableHead>After (calibrated, out of fold)</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map(({ key, label, figure }) => (
            <TableRow key={key} data-testid={`calibration-${key}`}>
              <TableCell>
                {label}
                <span className="block text-xs text-muted-foreground">
                  n = {figure.before.n}
                </span>
              </TableCell>
              <IntervalCell interval={figure.before} />
              <IntervalCell interval={figure.after} />
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

function BinCells({ bin }: { bin: ReliabilityBinOut | null }) {
  if (bin === null || bin.count === 0) {
    return (
      <>
        <TableCell className="text-right text-muted-foreground tabular-nums">
          0
        </TableCell>
        <TableCell className="text-muted-foreground" colSpan={2}>
          empty
        </TableCell>
      </>
    );
  }
  return (
    <>
      <TableCell className="text-right tabular-nums">{bin.count}</TableCell>
      <TableCell className="text-right tabular-nums">
        {bin.predicted === null ? "—" : formatFigure(bin.predicted)}
      </TableCell>
      <TableCell className="min-w-28 tabular-nums">
        {bin.observed === null ? (
          "—"
        ) : (
          <span className="flex items-center gap-2">
            <span className="w-12 text-right">
              {formatFigure(bin.observed)}
            </span>
            <ShareBar value={bin.observed} />
          </span>
        )}
      </TableCell>
    </>
  );
}

/**
 * Each equal-width bin of predictions: how many fell in it, their mean, and
 * the share of their items that were Interested, before and after. A
 * calibrated model's observed share tracks its mean prediction.
 */
export function ReliabilityTable({
  metrics,
}: {
  metrics: CalibrationMetricsOut;
}) {
  const rows = reliabilityRows(metrics.reliability);
  const digits = edgeDigits(rows);
  return (
    <Table data-testid="reliability-table">
      <TableHeader>
        <TableRow>
          <TableHead rowSpan={2} className="align-bottom">
            Bin
          </TableHead>
          <TableHead colSpan={3} className="text-center">
            Before (raw)
          </TableHead>
          <TableHead colSpan={3} className="text-center">
            After (calibrated)
          </TableHead>
        </TableRow>
        <TableRow>
          {["before", "after"].map((side) => (
            <BinHeads key={side} />
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((row) => (
          <TableRow
            key={`${row.low}-${row.high}`}
            data-testid="reliability-bin"
          >
            <TableCell className="whitespace-nowrap font-mono text-xs">
              {row.low.toFixed(digits)}–{row.high.toFixed(digits)}
            </TableCell>
            <BinCells bin={row.before} />
            <BinCells bin={row.after} />
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function BinHeads() {
  return (
    <>
      <TableHead className="text-right">Items</TableHead>
      <TableHead className="text-right">Mean prediction</TableHead>
      <TableHead>Observed Interested</TableHead>
    </>
  );
}

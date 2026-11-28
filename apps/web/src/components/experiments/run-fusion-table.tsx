import type {
  FusionComparisonOut,
  FusionFiguresOut,
  RunFusionOut,
} from "@intentguard/api-client";
import { Fragment, useId } from "react";
import { VerdictBadge } from "@/components/experiments/run-threshold-card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { counted } from "@/lib/batches";
import {
  ALL_PATTERNS,
  FUSION_METHODS,
  figuresFor,
  fusionMethodLabel,
  methodsDecided,
  patternLabel,
  tablePatterns,
} from "@/lib/experiments/fusion";
import { formatFigure, intervalMethodLabel } from "@/lib/experiments/metrics";
import { formatBounds, formatLoss } from "@/lib/experiments/thresholds";
import { cn } from "@/lib/utils";

/*
 * A fusion run's figures (slice 4.9): per pattern of a case's channels, and
 * over every pattern, what average, weighted and learned decided, with the
 * action's accuracy (Wilson interval) and the normalized loss; on test, each
 * method against average. Neutral tones and tables only: the decision
 * colours belong to decision pills.
 */

const GROUP = "border-l";

/** The methods the table shows as column groups: the three, any the block adds after them. */
function shownMethods(block: Pick<RunFusionOut, "figures">): string[] {
  const decided = methodsDecided(block);
  return [
    ...FUSION_METHODS,
    ...decided.filter(
      (m) => !(FUSION_METHODS as readonly string[]).includes(m),
    ),
  ];
}

/** One method's accuracy and loss over a pattern; "Not run" across both for a method not decided. */
function MethodCells({
  figures,
  method,
  decided,
}: {
  figures: FusionFiguresOut | null;
  method: string;
  decided: boolean;
}) {
  if (!decided) {
    return (
      <TableCell
        colSpan={2}
        className={cn(GROUP, "text-center text-muted-foreground")}
        data-testid="fusion-cell"
        data-method={method}
        data-not-run="true"
      >
        Not run
      </TableCell>
    );
  }
  const accuracy = figures?.accuracy ?? null;
  const interval = figures?.interval ?? null;
  return (
    <>
      <TableCell
        className={cn(GROUP, "text-right tabular-nums")}
        data-testid="fusion-accuracy"
        data-method={method}
      >
        {accuracy ? (
          <>
            {formatFigure(accuracy.estimate)}
            <span className="block text-xs text-muted-foreground">
              {formatBounds(accuracy, formatFigure)}
              {interval ? (
                <span
                  className="block"
                  data-testid="fusion-interval-method"
                  data-interval={interval}
                >
                  {intervalMethodLabel(interval)}
                </span>
              ) : null}
            </span>
          </>
        ) : (
          <span className="text-muted-foreground">no case</span>
        )}
      </TableCell>
      <TableCell
        className="text-right tabular-nums"
        data-testid="fusion-loss"
        data-method={method}
      >
        {figures?.loss === null || figures?.loss === undefined ? (
          <span
            className="text-muted-foreground"
            title="No case labelled Interested or Disengaged under this pattern"
          >
            —
          </span>
        ) : (
          formatLoss(figures.loss)
        )}
      </TableCell>
    </>
  );
}

/** The method-by-pattern table: the seven patterns as rows, every pattern last. */
export function FusionPatternTable({ block }: { block: RunFusionOut }) {
  const headingId = useId();
  const methods = shownMethods(block);
  const decided = new Set(methodsDecided(block));
  return (
    <section className="space-y-2" data-testid="fusion-table">
      <h3 id={headingId} className="text-sm font-medium">
        By pattern of channels
      </h3>
      <p className="text-xs text-muted-foreground">
        Each case decided as if only these of its channels had been heard from.
        Accuracy is the share of cases whose action (continue, stop, review) the
        case&apos;s label calls for: a pattern&apos;s interval is Wilson&apos;s
        over its cases, and every pattern&apos;s a case bootstrap, which draws
        each case&apos;s seven rows together (its n is the cases). The loss is
        normalized over the cases labelled Interested or Disengaged (a dash
        where a pattern has none).
      </p>
      <div className="overflow-x-auto">
        <Table aria-labelledby={headingId}>
          <TableHeader>
            <TableRow>
              <TableHead rowSpan={2} className="align-bottom">
                Pattern
              </TableHead>
              {methods.map((method) => (
                <TableHead
                  key={method}
                  colSpan={2}
                  scope="colgroup"
                  className={cn(GROUP, "text-center")}
                  data-testid="fusion-method-group"
                  data-method={method}
                >
                  {fusionMethodLabel(method)}
                  {decided.has(method) ? "" : " (not run)"}
                </TableHead>
              ))}
            </TableRow>
            <TableRow>
              {methods.map((method) => (
                <Fragment key={method}>
                  <TableHead className={cn(GROUP, "text-right")}>
                    Accuracy (95% interval)
                  </TableHead>
                  <TableHead className="text-right">Loss</TableHead>
                </Fragment>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {tablePatterns(block).map((pattern) => {
              const average = figuresFor(block.figures, "average", pattern);
              return (
                <TableRow
                  key={pattern}
                  data-testid="fusion-pattern-row"
                  data-pattern={pattern}
                  className={cn(
                    pattern === ALL_PATTERNS && "border-t-2 font-medium",
                  )}
                >
                  <TableCell>
                    {patternLabel(pattern)}
                    {average === null ? null : (
                      <span className="block text-xs font-normal text-muted-foreground">
                        {counted(average.cases, "case", "cases")}
                        {pattern === ALL_PATTERNS
                          ? `, ${average.n.toLocaleString("en")} case patterns`
                          : ""}
                      </span>
                    )}
                  </TableCell>
                  {methods.map((method) => (
                    <MethodCells
                      key={method}
                      method={method}
                      decided={decided.has(method)}
                      figures={figuresFor(block.figures, method, pattern)}
                    />
                  ))}
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </div>
    </section>
  );
}

/** Over every pattern, per method: its false stops, false continues, reviews and Uncertain cases forced. */
export function FusionOverallTable({ block }: { block: RunFusionOut }) {
  const headingId = useId();
  const rows = methodsDecided(block).flatMap((method) => {
    const figures = figuresFor(block.figures, method, ALL_PATTERNS);
    return figures ? [figures] : [];
  });
  if (rows.length === 0) {
    return null;
  }
  return (
    <section className="space-y-2" data-testid="fusion-overall">
      <h3 id={headingId} className="text-sm font-medium">
        Over every pattern
      </h3>
      <Table aria-labelledby={headingId}>
        <TableHeader>
          <TableRow>
            <TableHead>Method</TableHead>
            <TableHead className="text-right">Case patterns</TableHead>
            <TableHead className="text-right">False stops</TableHead>
            <TableHead className="text-right">False continues</TableHead>
            <TableHead className="text-right">Reviews</TableHead>
            <TableHead className="text-right">Uncertain forced</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((figures) => (
            <TableRow
              key={figures.method}
              data-testid="fusion-overall-row"
              data-method={figures.method}
            >
              <TableCell>{fusionMethodLabel(figures.method)}</TableCell>
              <TableCell className="text-right tabular-nums">
                {figures.n.toLocaleString("en")}
                <span className="block text-xs text-muted-foreground">
                  {figures.stop_or_continue.toLocaleString("en")} stop or
                  continue
                </span>
              </TableCell>
              <TableCell
                className="text-right tabular-nums"
                data-testid="fusion-false-stops"
              >
                {figures.false_stop}
              </TableCell>
              <TableCell
                className="text-right tabular-nums"
                data-testid="fusion-false-continues"
              >
                {figures.false_continue}
              </TableCell>
              <TableCell
                className="text-right tabular-nums"
                data-testid="fusion-reviews"
              >
                {figures.review}
              </TableCell>
              <TableCell
                className="text-right tabular-nums"
                data-testid="fusion-forced"
              >
                {figures.uncertain.forced} of {figures.uncertain.n}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </section>
  );
}

/** On test: each method's loss minus average's, with its bootstrap interval and verdict. */
export function FusionComparisonsTable({
  comparisons,
  provisional = false,
}: {
  comparisons: readonly FusionComparisonOut[];
  /** The run's dataset version is provisional: the verdicts stand on model-made data. */
  provisional?: boolean;
}) {
  const headingId = useId();
  return (
    <section className="space-y-2" data-testid="fusion-comparisons">
      <h3 id={headingId} className="text-sm font-medium">
        Against average
      </h3>
      <p className="text-xs text-muted-foreground">
        Each method&apos;s loss minus average&apos;s, paired by case over the
        patterns of the cases labelled Interested or Disengaged, with a
        bootstrap interval over cases. Supported: below zero and the interval
        excludes zero; not supported: above zero and the interval excludes zero;
        inconclusive otherwise.
      </p>
      {provisional ? (
        <p
          className="rounded-md border border-dashed px-3 py-2 text-sm"
          data-testid="fusion-provisional"
        >
          Provisional: model-written and model-labelled data. These verdicts are
          not citable until people annotate the cases.
        </p>
      ) : null}
      <Table aria-labelledby={headingId}>
        <TableHeader>
          <TableRow>
            <TableHead>Method</TableHead>
            <TableHead className="text-right">Cases</TableHead>
            <TableHead className="text-right">
              Difference in loss (95% interval)
            </TableHead>
            <TableHead>Verdict</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {comparisons.map((c) => (
            <TableRow
              key={`${c.method}-${c.against}`}
              data-testid="fusion-comparison"
              data-method={c.method}
            >
              <TableCell>
                {fusionMethodLabel(c.method)} minus{" "}
                {fusionMethodLabel(c.against).toLowerCase()}
              </TableCell>
              <TableCell className="text-right tabular-nums">
                {c.cases.toLocaleString("en")}
              </TableCell>
              <TableCell
                className="text-right tabular-nums"
                data-testid="fusion-difference"
              >
                {formatLoss(c.difference.estimate)}
                <span className="block text-xs text-muted-foreground">
                  {formatBounds(c.difference, formatLoss)},{" "}
                  {intervalMethodLabel(c.difference.method)}, n ={" "}
                  {c.difference.n}
                </span>
              </TableCell>
              <TableCell>
                <VerdictBadge verdict={c.verdict} testId="fusion-verdict" />
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </section>
  );
}

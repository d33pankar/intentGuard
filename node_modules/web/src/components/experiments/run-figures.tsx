import type { ExperimentRunDetailOut } from "@intentguard/api-client";
import { IntervalBar, ShareBar } from "@/components/experiments/share-bar";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { count } from "@/lib/datasets/json";
import {
  annotationLabelName,
  scenarioName,
  styleName,
} from "@/lib/datasets/vocabulary";
import {
  type BreakdownRow,
  breakdown,
  confusionMatrix,
  formatFigure,
  formatInterval,
  intervalMethodLabel,
  shareFigures,
} from "@/lib/experiments/metrics";
import { cn } from "@/lib/utils";

/*
 * A run's figures (`scoring.benchmark.metrics`): the headline shares with
 * their 95% intervals, the confusion matrix, and the accuracy per scenario
 * and per style. Tables and CSS bars only.
 */

type Run = Pick<ExperimentRunDetailOut, "metrics" | "rows" | "n">;

/** The headline shares, each with its interval drawn on [0, 1]. */
export function RunFiguresCard({ run }: { run: Run }) {
  const figures = shareFigures(run.metrics);
  const falseStops = count(run.metrics.false_stop);
  const falseContinues = count(run.metrics.false_continue);
  return (
    <Card data-testid="run-figures-card">
      <CardHeader>
        <CardTitle>Figures</CardTitle>
        <CardDescription>
          {run.n === null
            ? "Over the split's items."
            : `Over ${run.n.toLocaleString("en")} items.`}{" "}
          Each with its 95% interval: Wilson for the accuracy and the rates, a
          seeded bootstrap for macro F1.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {figures.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            This run records no figures.
          </p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Figure</TableHead>
                <TableHead className="text-right">Value</TableHead>
                <TableHead className="text-right">95% interval</TableHead>
                <TableHead className="w-40">
                  <span className="sr-only">On a scale from 0 to 1</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {figures.map((figure) => (
                <TableRow
                  key={figure.key}
                  data-testid={`run-figure-${figure.key}`}
                >
                  <TableCell>{figure.label}</TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatFigure(figure.value)}
                  </TableCell>
                  <TableCell className="text-right text-muted-foreground tabular-nums">
                    {figure.interval ? (
                      <>
                        {formatInterval(figure.interval)}
                        <span className="block text-xs">
                          {intervalMethodLabel(figure.interval.method)}
                          {figure.interval.n !== null
                            ? `, n = ${figure.interval.n}`
                            : ""}
                        </span>
                      </>
                    ) : (
                      "—"
                    )}
                  </TableCell>
                  <TableCell>
                    <IntervalBar
                      value={figure.value}
                      interval={figure.interval}
                    />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        {falseStops !== null || falseContinues !== null ? (
          <p
            className="mt-3 text-xs text-muted-foreground"
            data-testid="run-false-counts"
          >
            {falseStops ?? 0} false {falseStops === 1 ? "stop" : "stops"}{" "}
            (Interested decided Disengaged) and {falseContinues ?? 0} false{" "}
            {falseContinues === 1 ? "continue" : "continues"} (Disengaged
            decided Interested).
          </p>
        ) : null}
      </CardContent>
    </Card>
  );
}

/** Gold labels down, predicted across; the diagonal is what the model got right. */
export function ConfusionMatrixCard({ run }: { run: Run }) {
  const matrix = confusionMatrix(run.metrics);
  return (
    <Card data-testid="run-confusion">
      <CardHeader>
        <CardTitle>Confusion matrix</CardTitle>
        <CardDescription>
          Each row is a gold label, each column the label the run predicted.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {matrix === null ? (
          <p className="text-sm text-muted-foreground">
            This run records no confusion matrix.
          </p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Gold \ predicted</TableHead>
                {matrix.labels.map((label) => (
                  <TableHead key={label} className="text-right">
                    {annotationLabelName(label)}
                  </TableHead>
                ))}
                <TableHead className="text-right">Items</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {matrix.rows.map((row, i) => {
                const gold = matrix.labels[i];
                return (
                  <TableRow key={gold}>
                    <TableHead scope="row" className="font-medium">
                      {annotationLabelName(gold)}
                    </TableHead>
                    {row.map((cell, j) => (
                      <TableCell
                        key={matrix.labels[j]}
                        data-testid={`confusion-${gold}-${matrix.labels[j]}`}
                        className={cn(
                          "text-right tabular-nums",
                          i === j &&
                            "bg-brand-mist font-semibold text-brand-navy",
                          i !== j && cell === 0 && "text-muted-foreground",
                        )}
                      >
                        {cell}
                      </TableCell>
                    ))}
                    <TableCell className="text-right text-muted-foreground tabular-nums">
                      {row.reduce((sum, cell) => sum + cell, 0)}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  );
}

function BreakdownTable({
  title,
  column,
  rows,
  name,
  empty,
  testId,
}: {
  title: string;
  column: string;
  rows: BreakdownRow[];
  name: (value: string) => string;
  empty: string;
  testId: string;
}) {
  return (
    <section className="space-y-2" data-testid={testId}>
      <h3 className="text-sm font-medium">{title}</h3>
      {rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">{empty}</p>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>{column}</TableHead>
              <TableHead className="text-right">Right</TableHead>
              <TableHead className="text-right">Accuracy</TableHead>
              <TableHead className="w-32">
                <span className="sr-only">On a scale from 0 to 1</span>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((row) => (
              <TableRow key={row.value} data-testid={`${testId}-${row.value}`}>
                <TableCell>{name(row.value)}</TableCell>
                <TableCell className="text-right text-muted-foreground tabular-nums">
                  {row.n === null ? "—" : `${row.correct} of ${row.n}`}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatFigure(row.accuracy)}
                </TableCell>
                <TableCell>
                  <ShareBar value={row.accuracy} />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </section>
  );
}

/** The accuracy per scenario and per style, with how many items each holds. */
export function BreakdownCard({ run }: { run: Run }) {
  return (
    <Card data-testid="run-breakdown">
      <CardHeader>
        <CardTitle>By scenario and style</CardTitle>
        <CardDescription>
          The accuracy over each scenario&apos;s and each style&apos;s items.
          Small groups move a lot with one item.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-6 lg:grid-cols-2">
        <BreakdownTable
          title="By scenario"
          column="Scenario"
          rows={breakdown(run.metrics, run.rows, "scenario")}
          name={scenarioName}
          empty="This run records no scenarios."
          testId="by-scenario"
        />
        <BreakdownTable
          title="By style"
          column="Style"
          rows={breakdown(run.metrics, run.rows, "style")}
          name={styleName}
          empty="This dataset names no style for its items."
          testId="by-style"
        />
      </CardContent>
    </Card>
  );
}

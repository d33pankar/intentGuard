"use client";

import type { RunRowOut } from "@intentguard/api-client";
import { useId, useState } from "react";
import { ShareBar } from "@/components/experiments/share-bar";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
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
  annotationLabelName,
  scenarioName,
  styleName,
} from "@/lib/datasets/vocabulary";
import { formatFigure, isWrong } from "@/lib/experiments/metrics";
import { cn } from "@/lib/utils";

/** A guard's name in words: the rule that decided before any model. */
function guardText(guard: string | null): string {
  if (!guard) {
    return "—";
  }
  return guard.replace(/_/g, " ");
}

/**
 * Each item the run scored (ADR-0028): its key, scenario and style, the
 * gold and predicted labels, the score and the guard that decided, if one
 * did. Never its text: a run stores none.
 */
export function RunRowsCard({ rows }: { rows: readonly RunRowOut[] }) {
  const toggleId = useId();
  const [wrongOnly, setWrongOnly] = useState(false);
  const wrong = rows.filter(isWrong).length;
  const shown = wrongOnly ? rows.filter(isWrong) : rows;
  return (
    <Card data-testid="run-rows">
      <CardHeader>
        <CardTitle>Items</CardTitle>
        <CardDescription>
          {counted(rows.length, "item", "items")}, {wrong} wrong. Keys, labels
          and scores only: a run never stores a text.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            This run holds no item rows.
          </p>
        ) : (
          <>
            <div className="flex items-center gap-2">
              <Checkbox
                id={toggleId}
                checked={wrongOnly}
                onCheckedChange={(checked) => setWrongOnly(checked === true)}
              />
              <Label htmlFor={toggleId}>Only the items it got wrong</Label>
            </div>
            <Table data-testid="run-rows-table">
              <TableHeader>
                <TableRow>
                  <TableHead>Key</TableHead>
                  <TableHead>Scenario</TableHead>
                  <TableHead>Style</TableHead>
                  <TableHead>Gold</TableHead>
                  <TableHead>Predicted</TableHead>
                  <TableHead className="text-right">Score</TableHead>
                  <TableHead className="w-24">
                    <span className="sr-only">On a scale from 0 to 1</span>
                  </TableHead>
                  <TableHead>Guard</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {shown.map((row) => (
                  <TableRow
                    key={row.id}
                    data-testid="run-row-item"
                    data-wrong={isWrong(row) ? "true" : "false"}
                  >
                    <TableCell className="font-mono text-xs">
                      {row.id}
                    </TableCell>
                    <TableCell>{scenarioName(row.scenario)}</TableCell>
                    <TableCell className="text-muted-foreground">
                      {row.style ? styleName(row.style) : "—"}
                    </TableCell>
                    <TableCell>{annotationLabelName(row.expected)}</TableCell>
                    <TableCell
                      className={cn(
                        isWrong(row) && "font-semibold text-brand-navy",
                      )}
                    >
                      {annotationLabelName(row.predicted)}
                      {isWrong(row) ? (
                        <span className="sr-only"> (wrong)</span>
                      ) : null}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {formatFigure(row.score)}
                    </TableCell>
                    <TableCell>
                      <ShareBar value={row.score} />
                    </TableCell>
                    <TableCell className="text-muted-foreground">
                      {guardText(row.guard)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </>
        )}
      </CardContent>
    </Card>
  );
}

import type { RunCalibrationOut } from "@intentguard/api-client";
import {
  CalibrationFiguresTable,
  ReliabilityTable,
} from "@/components/experiments/calibration-figures";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { counted } from "@/lib/batches";
import { annotationLabelName } from "@/lib/datasets/vocabulary";
import {
  calibrationParamsText,
  targetsText,
} from "@/lib/experiments/calibration";
import {
  calibrationMethodLabel,
  calibrationMethodNote,
} from "@/lib/experiments/vocabulary";

const TERM = "text-muted-foreground";

/**
 * What a `calibrate` run fitted (ADR-0031): the method and its settings,
 * the numbers it applies, the items fitted on and left out, the figures
 * before and after, and the reliability table.
 */
export function RunCalibrationCard({
  calibration,
}: {
  calibration: RunCalibrationOut;
}) {
  const { method, settings, left_out: leftOut, metrics } = calibration;
  return (
    <Card data-testid="run-calibration">
      <CardHeader>
        <CardTitle>Calibration</CardTitle>
        <CardDescription>{calibrationMethodNote(method)}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        <dl className="grid grid-cols-[9rem_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm">
          <dt className={TERM}>Method</dt>
          <dd data-testid="run-calibration-method">
            {calibrationMethodLabel(method)}
          </dd>
          <dt className={TERM}>Fitted on</dt>
          <dd>
            {counted(calibration.n, "item", "items")} the model judged; the
            figures are over {counted(metrics.n, "item", "items")} Interested or
            Disengaged
          </dd>
          <dt className={TERM}>Fitted to</dt>
          <dd data-testid="run-calibration-targets">
            {targetsText(calibration.targets, annotationLabelName)}
          </dd>
          <dt className={TERM}>Left out</dt>
          <dd>
            {counted(
              leftOut.guard,
              "item a guard decided",
              "items guards decided",
            )}
            {leftOut.uncertain > 0
              ? `, ${counted(leftOut.uncertain, "Uncertain item", "Uncertain items")}`
              : ""}
          </dd>
          <dt className={TERM}>Folds, bins, seed</dt>
          <dd className="tabular-nums">
            {settings.folds} folds · {settings.bins} bins · seed {settings.seed}
          </dd>
          <dt className={TERM}>Applies</dt>
          <dd className="break-words font-mono text-xs leading-5">
            {calibrationParamsText(method, calibration.params)}
          </dd>
        </dl>
        <CalibrationFiguresTable metrics={metrics} />
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Reliability</h3>
          <ReliabilityTable metrics={metrics} />
        </section>
      </CardContent>
    </Card>
  );
}

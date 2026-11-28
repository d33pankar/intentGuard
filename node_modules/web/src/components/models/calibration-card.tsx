import type {
  CalibrationOut,
  ModelVersionDetailOut,
} from "@intentguard/api-client";
import Link from "next/link";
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
import { splitName } from "@/lib/datasets/versions";
import { annotationLabelName } from "@/lib/datasets/vocabulary";
import {
  ownStyle,
  styleClause,
  targetsText,
} from "@/lib/experiments/calibration";
import { runHref } from "@/lib/experiments/routes";
import {
  calibrationMethodLabel,
  calibrationMethodNote,
} from "@/lib/experiments/vocabulary";
import { formatDate } from "@/lib/format";
import { shortId } from "@/lib/models";

/*
 * A model version's calibrations (ADR-0031): one per prompt style, fitted
 * once on data the model did not train on and never replaced. Each says
 * what it was fitted on, its Brier score and expected calibration error
 * before and after with their intervals, and the run that fitted it.
 */

const TERM = "text-muted-foreground";

function FittedBy({
  calibration,
  canReadRuns,
}: {
  calibration: CalibrationOut;
  canReadRuns: boolean;
}) {
  return canReadRuns ? (
    <Link
      className="underline"
      href={runHref(calibration.run_id)}
      data-testid="calibration-run-link"
    >
      run {shortId(calibration.run_id)}
    </Link>
  ) : (
    <span title={calibration.run_id}>run {shortId(calibration.run_id)}</span>
  );
}

function CalibrationEntry({
  calibration,
  isOwnStyle,
  canReadRuns,
}: {
  calibration: CalibrationOut;
  isOwnStyle: boolean;
  canReadRuns: boolean;
}) {
  const { fit } = calibration;
  return (
    <section
      className="space-y-4 border-t pt-4 first:border-t-0 first:pt-0"
      data-testid="calibration-entry"
      data-style={calibration.prompt_style}
    >
      <dl className="grid grid-cols-[9rem_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm">
        <dt className={TERM}>Prompt style</dt>
        <dd>
          {calibration.prompt_style || "None (the model takes no prompt)"}
          {isOwnStyle ? (
            <span className="text-muted-foreground">
              {" "}
              · the style it scores with, so a policy may read it
            </span>
          ) : null}
        </dd>
        <dt className={TERM}>Method</dt>
        <dd data-testid="calibration-method">
          {calibrationMethodLabel(calibration.method)}
          <span className="block text-xs text-muted-foreground">
            {calibrationMethodNote(calibration.method)}
          </span>
        </dd>
        <dt className={TERM}>Fitted on</dt>
        <dd data-testid="calibration-fit">
          {fit.dataset} v{fit.version}, {splitName(fit.split).toLowerCase()}{" "}
          split: {counted(fit.n, "item", "items")}, {fit.folds} folds, seed{" "}
          {fit.seed}
          {fit.left_out.guard > 0 || fit.left_out.uncertain > 0 ? (
            <span className="block text-xs text-muted-foreground">
              Left out:{" "}
              {counted(fit.left_out.guard, "guard item", "guard items")}
              {fit.left_out.uncertain > 0
                ? `, ${counted(fit.left_out.uncertain, "Uncertain item", "Uncertain items")}`
                : ""}
            </span>
          ) : null}
        </dd>
        <dt className={TERM}>Fitted to</dt>
        <dd data-testid="calibration-targets">
          {targetsText(fit.targets, annotationLabelName)}
        </dd>
        <dt className={TERM}>Data checksum</dt>
        <dd className="break-all font-mono text-xs leading-5">
          {fit.content_sha256}
        </dd>
        <dt className={TERM}>Fitted by</dt>
        <dd>
          <FittedBy calibration={calibration} canReadRuns={canReadRuns} /> ·{" "}
          {formatDate(calibration.created_at)}
        </dd>
      </dl>
      <CalibrationFiguresTable metrics={calibration.metrics} />
      <details className="text-sm">
        <summary className="cursor-pointer text-muted-foreground">
          Reliability table
        </summary>
        <div className="mt-2">
          <ReliabilityTable metrics={calibration.metrics} />
        </div>
      </details>
    </section>
  );
}

/**
 * The version's calibrations, the one for the style it scores with first.
 * Without one, its scores are raw: a policy version on calibrated scores
 * that names it is refused.
 */
export function CalibrationCard({
  model,
  canReadRuns,
}: {
  model: ModelVersionDetailOut;
  canReadRuns: boolean;
}) {
  const own = ownStyle(model);
  const calibrations = [...model.calibrations].sort(
    (a, b) =>
      Number(b.prompt_style === own) - Number(a.prompt_style === own) ||
      a.prompt_style.localeCompare(b.prompt_style),
  );
  return (
    <Card data-testid="model-calibration">
      <CardHeader>
        <CardTitle>Calibration</CardTitle>
        <CardDescription>
          One per prompt style, fitted once on data the model did not train on
          and never replaced: to calibrate again, register a new version from
          the same bundle. Lower Brier and expected calibration error are
          better; the &ldquo;after&rdquo; figures are out of fold.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {calibrations.length === 0 ? (
          <p
            className="text-sm text-muted-foreground"
            data-testid="calibration-none"
          >
            Not calibrated: its scores are raw, so a policy version on
            calibrated scores cannot name it. A calibration is fitted from the
            command line by a <span className="font-mono">calibrate</span>{" "}
            config (<span className="font-mono">run_experiment</span>)
            {styleClause(own)}.
          </p>
        ) : (
          calibrations.map((calibration) => (
            <CalibrationEntry
              key={calibration.id}
              calibration={calibration}
              isOwnStyle={calibration.prompt_style === own}
              canReadRuns={canReadRuns}
            />
          ))
        )}
      </CardContent>
    </Card>
  );
}

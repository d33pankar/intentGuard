"use client";

import {
  type ExperimentRunDetailOut,
  experimentRunsGetOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import {
  NotRunBadge,
  ProvisionalBadge,
  PurposeBadge,
} from "@/components/experiments/run-badges";
import { RunCalibrationCard } from "@/components/experiments/run-calibration-card";
import {
  BreakdownCard,
  ConfusionMatrixCard,
  RunFiguresCard,
} from "@/components/experiments/run-figures";
import { RunFusionCard } from "@/components/experiments/run-fusion-card";
import { RunProvenanceCard } from "@/components/experiments/run-provenance-card";
import { RunRowsCard } from "@/components/experiments/run-rows-card";
import { RunThresholdCard } from "@/components/experiments/run-threshold-card";
import {
  ArtifactsCard,
  NotRunCard,
  TrainingCard,
} from "@/components/experiments/run-training-cards";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import { counted } from "@/lib/batches";
import { splitName } from "@/lib/datasets/versions";
import { EXPERIMENTS_HREF, runHref } from "@/lib/experiments/routes";
import {
  notRunProbe,
  runDataLabel,
  runModelLabel,
} from "@/lib/experiments/runs";
import { runKindLabel } from "@/lib/experiments/vocabulary";
import { formatDate } from "@/lib/format";
import { shortId } from "@/lib/models";

type Run = ExperimentRunDetailOut;

/** What a test-split number must be cited with: how often its owner looked. */
function TestLooksNote({ run }: { run: Run }) {
  return (
    <div
      className="space-y-1 rounded-md border bg-muted/40 px-3 py-2 text-sm"
      data-testid="run-test-looks"
    >
      <p>
        {run.is_project ? "The project has" : "Your organization has"} read the
        test split of {runDataLabel(run)}{" "}
        <span className="font-medium">
          {counted(run.test_looks, "time", "times")}
        </span>
        . Cite that count beside any test number from this run: each look is a
        chance to have tuned on test.
      </p>
      {run.selected_by_id ? (
        <p className="text-muted-foreground">
          {run.purpose === "final"
            ? "Its configuration's first look at the test split, after "
            : "It repeats the final run that followed "}
          <Link className="underline" href={runHref(run.selected_by_id)}>
            the val run {shortId(run.selected_by_id)}
          </Link>
          .
        </p>
      ) : null}
      {run.reproduced !== null ? (
        <p data-testid="run-reproduced">
          {run.reproduced
            ? "Reproduced: its rows equal the final run's."
            : "Not reproduced: its rows differ from the final run's."}
        </p>
      ) : null}
    </div>
  );
}

/**
 * A threshold run's generic figures are its rows under its config's own
 * policy (ADR-0033): the thresholds it chose or applied are in their card.
 */
function OwnPolicyNote({ run }: { run: Run }) {
  const { threshold, review_low: low, review_high: high } = run.params;
  const band =
    typeof threshold === "number" &&
    typeof low === "number" &&
    typeof high === "number"
      ? ` (threshold ${threshold}, review ${low} – ${high})`
      : "";
  return (
    <p
      className="text-sm text-muted-foreground"
      data-testid="run-own-policy-note"
    >
      The figures, the confusion matrix and the breakdown below are this
      run&apos;s rows scored under its config&apos;s own policy{band}, not under
      any threshold or band chosen in Thresholds by cost.
    </p>
  );
}

/**
 * A fusion run decides cases under patterns of their channels, not items
 * (slice 4.9): it records no item rows and no item figures, so the generic
 * figures, matrix, breakdown and rows would be empty; its own card holds
 * its figures.
 */
function FusionScopeNote() {
  return (
    <p
      className="text-sm text-muted-foreground"
      data-testid="run-fusion-scope-note"
    >
      A fusion run decides cases, not single texts: its figures are by method
      and pattern in Fusion by pattern above, and it records no item rows.
    </p>
  );
}

function RunHeader({ run, notRun }: { run: Run; notRun: boolean }) {
  return (
    <PageHeader
      crumbs={[{ href: EXPERIMENTS_HREF, label: "Experiments" }]}
      title={
        <span className="flex flex-wrap items-center gap-3">
          <span data-testid="run-title" className="font-mono">
            {run.name}
          </span>
          <Badge variant="secondary" data-testid="run-kind">
            {runKindLabel(run.kind)}
          </Badge>
          <PurposeBadge purpose={run.purpose} />
          {run.data_version?.provisional ? <ProvisionalBadge /> : null}
          {notRun ? <NotRunBadge /> : null}
        </span>
      }
      description={`${runModelLabel(run)} · ${runDataLabel(run)}, ${splitName(run.split).toLowerCase()} split · ${formatDate(run.created_at)}`}
    />
  );
}

/**
 * One research run, full page (ADR-0028, ADR-0031): its provenance, its
 * figures with their intervals, the confusion matrix, the accuracy per
 * scenario and per style, a calibrate run's calibration with its
 * reliability table, a threshold run's thresholds by cost (ADR-0033), a
 * fusion run's figures by method and pattern (slice 4.9), a
 * train run's training block, and the item rows
 * (keys, labels and scores, never a text). A test-split run says how often
 * its owner has read that split. A train run the probe refused says so
 * and shows the probe's figures alone.
 */
export function RunDetail({ runId }: { runId: string }) {
  const detail = useQuery(
    experimentRunsGetOptions({ path: { run_id: runId } }),
  );
  if (detail.isPending) {
    return <Skeleton className="h-40 w-full" />;
  }
  const run = detail.data?.data;
  if (!run) {
    return (
      <p className="text-sm text-destructive">
        {problemMessage(detail.error, "Run not found")}
      </p>
    );
  }
  const probe = notRunProbe(run);
  return (
    <div className="space-y-6" data-testid="run-detail">
      <RunHeader run={run} notRun={probe !== null} />
      {run.split === "test" ? <TestLooksNote run={run} /> : null}
      {probe ? <NotRunCard probe={probe} /> : null}
      <RunProvenanceCard run={run} />
      {run.threshold ? (
        <RunThresholdCard
          block={run.threshold}
          selectedById={run.selected_by_id}
        />
      ) : null}
      {run.fusion ? (
        <RunFusionCard
          block={run.fusion}
          provisional={run.data_version?.provisional ?? false}
        />
      ) : null}
      {run.fusion ? <FusionScopeNote /> : null}
      {probe || run.fusion ? null : (
        <>
          {run.threshold ? <OwnPolicyNote run={run} /> : null}
          <div className="grid gap-6 xl:grid-cols-2">
            <RunFiguresCard run={run} />
            <ConfusionMatrixCard run={run} />
          </div>
          <BreakdownCard run={run} />
        </>
      )}
      {run.calibration ? (
        <RunCalibrationCard calibration={run.calibration} />
      ) : null}
      {run.kind === "train" ? <TrainingCard run={run} /> : null}
      <ArtifactsCard run={run} />
      {probe || run.fusion ? null : <RunRowsCard rows={run.rows} />}
    </div>
  );
}

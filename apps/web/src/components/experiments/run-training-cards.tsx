import type { ExperimentRunDetailOut } from "@intentguard/api-client";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  formatSeconds,
  type ProbeFigures,
  trainingBlock,
  trainingProbe,
} from "@/lib/experiments/runs";
import { plainEntries } from "@/lib/model-metrics";

/*
 * What a train run did (ADR-0031): the probe that timed it, the training
 * block (rung, items, label counts, the keys a guard left out, steps and
 * losses), and the run's other artifacts (a bundle's checksum and checks).
 * Never a text.
 */

const TERM = "text-muted-foreground";

function Entries({
  entries,
  testId,
}: {
  entries: [string, string][];
  testId: string;
}) {
  return (
    <dl
      className="grid grid-cols-[10rem_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm"
      data-testid={testId}
    >
      {entries.map(([key, value]) => (
        <div key={key} className="contents">
          <dt className="truncate text-muted-foreground" title={key}>
            {key}
          </dt>
          <dd className="break-all font-mono text-xs leading-5">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function ProbeList({ probe }: { probe: ProbeFigures }) {
  return (
    <dl
      className="grid grid-cols-[10rem_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm tabular-nums"
      data-testid="run-probe"
    >
      <dt className={TERM}>Timed</dt>
      <dd>
        {probe.steps ?? "?"} steps at {probe.secondsPerStep ?? "?"} s per step
      </dd>
      <dt className={TERM}>Planned</dt>
      <dd>{probe.plannedSteps ?? "?"} steps</dd>
      <dt className={TERM}>Predicted</dt>
      <dd data-testid="run-probe-predicted">
        {probe.predictedSeconds === null
          ? "?"
          : formatSeconds(probe.predictedSeconds)}
      </dd>
      <dt className={TERM}>Limit</dt>
      <dd>
        {probe.limitSeconds === null ? "?" : formatSeconds(probe.limitSeconds)}
      </dd>
    </dl>
  );
}

/**
 * A train run the probe refused: predicted over the limit, so nothing was
 * trained and no item scored. The run is kept so the report can list it.
 */
export function NotRunCard({ probe }: { probe: ProbeFigures }) {
  return (
    <Card data-testid="run-not-run-card">
      <CardHeader>
        <CardTitle>Not run</CardTitle>
        <CardDescription>
          The probe timed this configuration and predicted it over the limit, so
          nothing was trained and no item was scored. The run is recorded so the
          report can list it; it holds the probe&apos;s figures alone.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <ProbeList probe={probe} />
      </CardContent>
    </Card>
  );
}

/** The training block and the probe of a train run that ran. */
export function TrainingCard({
  run,
}: {
  run: Pick<ExperimentRunDetailOut, "artifacts">;
}) {
  const block = trainingBlock(run);
  const probe = trainingProbe(run);
  if (block === null && probe === null) {
    return null;
  }
  return (
    <Card data-testid="run-training">
      <CardHeader>
        <CardTitle>Training</CardTitle>
        <CardDescription>
          What the trainer did on the train split; items a guard decides never
          reach a model, so they were left out by key.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {block ? (
          <Entries entries={plainEntries(block)} testId="run-training-block" />
        ) : null}
        {probe ? (
          <section className="space-y-1">
            <h3 className="text-sm font-medium">Probe</h3>
            <ProbeList probe={probe} />
          </section>
        ) : null}
      </CardContent>
    </Card>
  );
}

/** Keys of a run's artifacts other cards show: the training card, and the provenance's bundle. */
const SHOWN_ELSEWHERE = new Set(["training", "probe", "bundle_sha256"]);

/** A run's other artifacts: a bundle's checksum, size and checks, its export's path. */
export function ArtifactsCard({
  run,
}: {
  run: Pick<ExperimentRunDetailOut, "artifacts">;
}) {
  const entries = plainEntries(run.artifacts).filter(
    ([key]) => !SHOWN_ELSEWHERE.has(key),
  );
  if (entries.length === 0) {
    return null;
  }
  return (
    <Card data-testid="run-artifacts">
      <CardHeader>
        <CardTitle>Artifacts</CardTitle>
        <CardDescription>
          What the run produced or checked: a bundle&apos;s size and kept copy,
          the export&apos;s checks, the run&apos;s export file.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <Entries entries={entries} testId="run-artifact-entries" />
      </CardContent>
    </Card>
  );
}

"use client";

import { type BatchOut, campaignsListOptions } from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { BatchProgressBar } from "@/components/batches/batch-progress-bar";
import type { Follow } from "@/components/batches/use-live-batch";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  batchCreator,
  batchFormatLabel,
  batchSourceLabel,
  counted,
  isTerminal,
  RECORD_OUTCOMES,
  recordOutcomeLabel,
  SCORING_STATUSES,
  scoringStatusLabel,
} from "@/lib/batches";
import { campaignLabel, formatDate, titleCase } from "@/lib/format";
import { cn } from "@/lib/utils";

/** The defaults a batch may hold, in the order the summary lists them. */
const DEFAULTS = [
  { key: "campaign_id", label: "Campaign" },
  { key: "product_code", label: "Product code" },
  { key: "product_id", label: "Product" },
  { key: "channel", label: "Channel" },
  { key: "model", label: "Model" },
  { key: "prompt_style", label: "Prompt style" },
] as const;

/** When each step of a batch's life happened, those it has reached. */
const MOMENTS = [
  { key: "created_at", label: "Created" },
  { key: "finalized_at", label: "Finalized" },
  { key: "completed_at", label: "Completed" },
  { key: "cancelled_at", label: "Cancelled" },
] as const satisfies readonly { key: keyof BatchOut; label: string }[];

function Term({ children }: { children: ReactNode }) {
  return <dt className="text-muted-foreground">{children}</dt>;
}

/**
 * A default as the summary shows it: a campaign named with its product, a
 * channel in words, anything else as it was given.
 */
function DefaultValue({
  name,
  value,
  campaignNames,
}: {
  name: (typeof DEFAULTS)[number]["key"];
  value: string;
  campaignNames: ReadonlyMap<string, string>;
}) {
  if (name === "campaign_id") {
    return campaignNames.get(value) ?? <code className="text-xs">{value}</code>;
  }
  if (name === "channel") {
    return titleCase(value);
  }
  return <code className="text-xs">{value}</code>;
}

/**
 * Where a batch came from and how far it has got (ADR-0025): its source,
 * format and file, its records, its creator, when each step happened, and
 * the defaults its records take when they leave them out.
 */
export function BatchSummaryCard({ batch }: { batch: BatchOut }) {
  const defaults = DEFAULTS.filter(({ key }) => batch.defaults[key]);
  const campaigns = useQuery({
    ...campaignsListOptions({ query: {} }),
    enabled: Boolean(batch.defaults.campaign_id),
  });
  const campaignNames = new Map(
    (campaigns.data?.data ?? []).map((c) => [c.id, campaignLabel(c)]),
  );
  return (
    <Card data-testid="batch-summary">
      <CardHeader>
        <CardTitle>Summary</CardTitle>
        <CardDescription>
          Where the batch came from, and what its records take when they leave
          it out.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <dl className="grid grid-cols-[8rem_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm">
          <Term>Source</Term>
          <dd>{batchSourceLabel(batch.source)}</dd>
          <Term>Format</Term>
          <dd>{batchFormatLabel(batch.format)}</dd>
          <Term>File</Term>
          <dd className="break-all font-mono text-xs leading-5">
            {batch.source_name || "—"}
          </dd>
          <Term>Records</Term>
          <dd className="tabular-nums">
            {batch.record_count.toLocaleString("en")}
          </dd>
          <Term>Created by</Term>
          <dd>{batchCreator(batch)}</dd>
          {MOMENTS.filter(({ key }) => batch[key]).map(({ key, label }) => (
            <div key={key} className="contents">
              <Term>{label}</Term>
              <dd data-testid={`batch-${key}`}>
                <time dateTime={batch[key] ?? undefined}>
                  {formatDate(batch[key])}
                </time>
              </dd>
            </div>
          ))}
          <Term>Defaults</Term>
          <dd data-testid="batch-defaults">
            {defaults.length === 0 ? (
              <span className="text-muted-foreground">
                None: each record names its own
              </span>
            ) : (
              <ul className="space-y-0.5">
                {defaults.map(({ key, label }) => (
                  <li key={key}>
                    <span className="text-muted-foreground">{label}:</span>{" "}
                    <DefaultValue
                      name={key}
                      value={batch.defaults[key]}
                      campaignNames={campaignNames}
                    />
                  </li>
                ))}
              </ul>
            )}
          </dd>
        </dl>
      </CardContent>
    </Card>
  );
}

/** What the progress card says about how it keeps up. */
const FOLLOW_TEXT: Readonly<Record<Follow, string>> = {
  stream: "Live: the counts change as the batch works.",
  poll: "The live updates are unavailable; the counts are read every few seconds.",
  none: "The batch has ended; these are its final counts.",
};

/** One count of the progress card; a count of nothing recedes. */
function Count({
  label,
  value,
  testId,
}: {
  label: string;
  value: number;
  testId: string;
}) {
  return (
    <div className="rounded-lg border bg-card px-3 py-2">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd
        className={cn(
          "text-xl font-semibold tabular-nums",
          value === 0 && "text-muted-foreground",
        )}
        data-testid={testId}
      >
        {value.toLocaleString("en")}
      </dd>
    </div>
  );
}

/**
 * What a batch whose records are all settled still waits for, or null: a
 * processing batch completes once the communications it created are scored;
 * a cancelled one is scored to the end all the same.
 */
function scoringWait(batch: BatchOut): string | null {
  const { progress } = batch;
  if (progress.scoring.pending === 0) {
    return null;
  }
  if (batch.status === "cancelled") {
    return "The batch is cancelled; the communications it had created are still being scored.";
  }
  if (!isTerminal(batch.status) && progress.settled === progress.total) {
    return "Every record is settled; the batch completes once its communications are scored.";
  }
  return null;
}

/**
 * How far a batch has got: its records settled out of those staged, as a
 * bar; its records by outcome; and the communications it created by scoring
 * status. A batch completes once every record is settled and every
 * communication it created is scored, skipped or failed.
 */
export function BatchProgressCard({
  batch,
  follow,
}: {
  batch: BatchOut;
  follow: Follow;
}) {
  const { progress } = batch;
  const waiting = scoringWait(batch);
  return (
    <Card data-testid="batch-progress-card">
      <CardHeader>
        <CardTitle>Progress</CardTitle>
        <CardDescription data-testid="batch-follow" data-follow={follow}>
          {FOLLOW_TEXT[follow]}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="space-y-1.5">
          <BatchProgressBar progress={progress} />
          <p className="text-sm tabular-nums" data-testid="batch-settled">
            {progress.settled.toLocaleString("en")} of{" "}
            {counted(progress.total, "record", "records")} settled
          </p>
          {waiting ? (
            <p
              className="text-xs text-muted-foreground"
              data-testid="batch-scoring-wait"
            >
              {waiting}
            </p>
          ) : null}
        </div>
        <div className="space-y-1.5">
          <h3 className="text-sm font-medium">Records</h3>
          <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            {RECORD_OUTCOMES.map((outcome) => (
              <Count
                key={outcome}
                label={recordOutcomeLabel(outcome)}
                value={progress.records[outcome]}
                testId={`batch-count-${outcome}`}
              />
            ))}
          </dl>
        </div>
        <div className="space-y-1.5">
          <h3 className="text-sm font-medium">Communications</h3>
          <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            {SCORING_STATUSES.map((status) => (
              <Count
                key={status}
                label={scoringStatusLabel(status)}
                value={progress.scoring[status]}
                testId={`batch-scoring-${status}`}
              />
            ))}
          </dl>
        </div>
      </CardContent>
    </Card>
  );
}

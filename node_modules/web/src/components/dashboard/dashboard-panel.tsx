"use client";

import {
  type ActivityDayOut,
  campaignsListOptions,
  dashboardActivityOptions,
  dashboardResultsInfiniteOptions,
  dashboardScoreDistributionOptions,
  dashboardSummaryOptions,
  type ScoreBucketOut,
} from "@intentguard/api-client";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useId, useState } from "react";
import { DecisionPill } from "@/components/communications/decision-pill";
import { ExportMenu } from "@/components/exports/export-menu";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { problemMessage } from "@/lib/api/errors";
import { campaignLabel, formatDate } from "@/lib/format";
import { isWindowed, windowText } from "@/lib/windows";

const ACTIVITY_DAYS = 14;

/**
 * The two decision exports (ADR-0023): the current decision of each pair,
 * the rows of the results table, or every version, oldest first.
 */
const DECISION_EXPORTS = [
  { label: "Current decisions", filters: { current_only: true } },
  { label: "All versions", filters: { current_only: false } },
] as const;

function decisionsCaption(campaignChosen: boolean): string {
  const scope = campaignChosen ? "the selected campaign" : "every campaign";
  return `Decisions in ${scope}, by MID with scores. Current decisions are this table's rows; all versions add the ones they replaced.`;
}

export function barHeight(value: number, max: number): number {
  if (max <= 0 || value <= 0) {
    return 0;
  }
  return Math.max(4, Math.round((value / max) * 100));
}

/*
 * A bar's percentage height needs a parent with a definite height. Each bar
 * is therefore positioned absolutely inside its column, and every column is a
 * stretched flex item of a fixed-height list; inside a content-sized column
 * the percentage resolves against nothing and the bar renders 0 px tall.
 */

function ActivityChart({ days }: { days: ActivityDayOut[] }) {
  const max = Math.max(0, ...days.map((d) => d.communications));
  return (
    <div>
      <ul className="flex h-32 gap-1 border-b" data-testid="activity-chart">
        {days.map((d) => (
          <li
            key={d.day}
            className="relative flex-1"
            title={`${d.day}: ${d.communications} communications${
              d.average_score !== null
                ? `, average score ${d.average_score}`
                : ""
            }`}
          >
            <div
              className="absolute inset-x-0 bottom-0 rounded-t bg-primary/80"
              data-testid="chart-bar"
              style={{ height: `${barHeight(d.communications, max)}%` }}
            />
          </li>
        ))}
      </ul>
      <p className="mt-2 flex justify-between text-xs text-muted-foreground">
        <span>{days[0]?.day ?? ""}</span>
        <span>{days[days.length - 1]?.day ?? ""}</span>
      </p>
    </div>
  );
}

function ScoreHistogram({ buckets }: { buckets: ScoreBucketOut[] }) {
  const max = Math.max(0, ...buckets.map((b) => b.count));
  return (
    <ul className="flex h-38 gap-2" data-testid="score-histogram">
      {buckets.map((b) => (
        <li
          key={b.low}
          className="flex flex-1 flex-col gap-1"
          title={`${b.low} to ${b.high}: ${b.count}`}
        >
          {/* the top margin is headroom for the count above a full-height bar */}
          <div className="relative mt-5 flex-1 border-b">
            <div
              className="absolute inset-x-0 bottom-0 rounded-t bg-brand-sky/80"
              data-testid="chart-bar"
              style={{ height: `${barHeight(b.count, max)}%` }}
            >
              <span className="absolute inset-x-0 bottom-full mb-1 text-center text-xs text-muted-foreground tabular-nums">
                {b.count}
              </span>
            </div>
          </div>
          <span className="text-center text-[10px] text-muted-foreground">
            {b.low}–{b.high}
          </span>
        </li>
      ))}
    </ul>
  );
}

function Kpi({
  label,
  value,
  testId,
  className,
}: {
  label: string;
  value: string;
  testId: string;
  className?: string;
}) {
  return (
    <Card className={className}>
      <CardHeader className="pb-2">
        <CardDescription>{label}</CardDescription>
        <CardTitle className="text-3xl" data-testid={testId}>
          {value}
        </CardTitle>
      </CardHeader>
    </Card>
  );
}

/**
 * The organization's figures, charts and current decisions, all narrowed by
 * one campaign filter. `data.export` holders may download the decisions.
 */
export function DashboardPanel({
  orgName,
  canExport,
}: {
  orgName: string;
  canExport: boolean;
}) {
  const [campaignId, setCampaignId] = useState<string>("");
  const campaignSelectId = useId();
  const query = campaignId ? { campaign_id: campaignId } : {};
  const campaigns = useQuery(campaignsListOptions({ query: {} }));
  const summary = useQuery({
    ...dashboardSummaryOptions({ query }),
    staleTime: 0,
  });
  const activity = useQuery({
    ...dashboardActivityOptions({ query: { ...query, days: ACTIVITY_DAYS } }),
    staleTime: 0,
  });
  const distribution = useQuery({
    ...dashboardScoreDistributionOptions({ query }),
    staleTime: 0,
  });
  const results = useInfiniteQuery({
    ...dashboardResultsInfiniteOptions({ query: { ...query, limit: 50 } }),
    initialPageParam: { query: {} },
    getNextPageParam: (last) => last.data?.next_cursor ?? null,
    staleTime: 0,
  });
  const s = summary.data?.data;
  const rows = results.data?.pages.flatMap((p) => p.data?.items ?? []) ?? [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <p className="text-sm text-muted-foreground">
          {orgName} · latest decision or status per customer and campaign
        </p>
        <label
          htmlFor={campaignSelectId}
          className="flex items-center gap-2 text-sm"
        >
          Campaign
          <NativeSelect
            id={campaignSelectId}
            value={campaignId}
            onChange={(e) => setCampaignId(e.target.value)}
          >
            <NativeSelectOption value="">All campaigns</NativeSelectOption>
            {(campaigns.data?.data ?? []).map((c) => (
              <NativeSelectOption key={c.id} value={c.id}>
                {campaignLabel(c)}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </label>
      </div>

      {summary.isError ? (
        <p className="text-sm text-destructive">
          {problemMessage(summary.error)}
        </p>
      ) : null}
      {/* decisions, pairs owed one or never reached, opt-outs, then calls */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Kpi
          label="Interested"
          value={s ? String(s.interested) : "…"}
          testId="kpi-interested"
        />
        <Kpi
          label="Not interested"
          value={s ? String(s.not_interested) : "…"}
          testId="kpi-not-interested"
        />
        <Kpi
          label="Needs review"
          value={s ? String(s.needs_review) : "…"}
          testId="kpi-review"
        />
        <Kpi
          label="Awaiting decision"
          value={s ? String(s.awaiting_decision) : "…"}
          testId="kpi-awaiting-decision"
        />
        <Kpi
          label="Not contacted"
          value={s ? String(s.not_contacted) : "…"}
          testId="kpi-not-contacted"
        />
        <Kpi
          label="Opt-outs"
          value={s ? String(s.opt_outs) : "…"}
          testId="kpi-opt-outs"
        />
        <Kpi
          label="Communications"
          value={
            s
              ? `${s.communications_scored} scored${
                  s.communications_pending
                    ? ` · ${s.communications_pending} queued`
                    : ""
                }${s.communications_failed ? ` · ${s.communications_failed} failed` : ""}`
              : "…"
          }
          testId="kpi-communications"
          className="sm:col-span-2"
        />
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Activity</CardTitle>
            <CardDescription>
              Calls per day by date of call, last {ACTIVITY_DAYS} days.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {activity.isPending ? <Skeleton className="h-38 w-full" /> : null}
            {activity.isError ? (
              <p className="text-sm text-destructive">
                {problemMessage(activity.error)}
              </p>
            ) : null}
            {activity.isSuccess ? (
              <ActivityChart days={activity.data.data ?? []} />
            ) : null}
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Score distribution</CardTitle>
            <CardDescription>
              Assessment scores in five bands (0 is disengaged, 1 is
              interested).
            </CardDescription>
          </CardHeader>
          <CardContent>
            {distribution.isPending ? (
              <Skeleton className="h-38 w-full" />
            ) : null}
            {distribution.isError ? (
              <p className="text-sm text-destructive">
                {problemMessage(distribution.error)}
              </p>
            ) : null}
            {distribution.isSuccess ? (
              <ScoreHistogram buckets={distribution.data.data ?? []} />
            ) : null}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Results</CardTitle>
          <CardDescription>
            The current decision for every scored customer.
          </CardDescription>
          {canExport ? (
            <CardAction>
              <ExportMenu
                kind="decisions"
                filters={{ campaign_id: campaignId || null }}
                variants={DECISION_EXPORTS}
                caption={decisionsCaption(campaignId !== "")}
              />
            </CardAction>
          ) : null}
        </CardHeader>
        <CardContent className="space-y-4">
          {results.isPending ? <Skeleton className="h-24 w-full" /> : null}
          {results.isSuccess && rows.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              No decisions yet. Score a communication to begin.
            </p>
          ) : null}
          {rows.length > 0 ? (
            <Table data-testid="results-table">
              <TableHeader>
                <TableRow>
                  <TableHead>Customer</TableHead>
                  <TableHead>Product · campaign</TableHead>
                  <TableHead>Decision</TableHead>
                  <TableHead>Score</TableHead>
                  <TableHead>Version</TableHead>
                  <TableHead>Decided</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((r) => (
                  <TableRow key={r.id}>
                    <TableCell>
                      <Link
                        className="font-medium hover:underline"
                        href={`/customers/${r.customer.mid}`}
                      >
                        {r.customer.full_name || r.customer.mid}
                      </Link>{" "}
                      <span className="font-mono text-xs text-muted-foreground">
                        {r.customer.mid}
                      </span>
                    </TableCell>
                    <TableCell>{campaignLabel(r.campaign)}</TableCell>
                    <TableCell>
                      <DecisionPill decision={r} />
                    </TableCell>
                    <TableCell data-testid="result-score">
                      {r.aggregate_score.toFixed(2)}
                      {isWindowed(r) ? (
                        // A windowed pair's newest window, fused over its channels (ADR-0035).
                        <span className="text-muted-foreground"> fused</span>
                      ) : null}
                    </TableCell>
                    <TableCell data-testid="result-version">
                      v{r.version}
                      {isWindowed(r) ? ` · ${windowText(r)}` : ""}
                    </TableCell>
                    <TableCell className="text-muted-foreground">
                      {r.communication_id ? (
                        <Link
                          className="hover:underline"
                          href={`/communications/${r.communication_id}`}
                        >
                          {formatDate(r.created_at)}
                        </Link>
                      ) : (
                        formatDate(r.created_at)
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : null}
          {results.hasNextPage ? (
            <Button
              variant="outline"
              onClick={() => results.fetchNextPage()}
              disabled={results.isFetchingNextPage}
            >
              {results.isFetchingNextPage ? "Loading…" : "Load more"}
            </Button>
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}

"use client";

import { experimentRunsListOptions } from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import {
  NotRunBadge,
  ProvisionalBadge,
  PurposeBadge,
} from "@/components/experiments/run-badges";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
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
import { splitName } from "@/lib/datasets/versions";
import { runHref } from "@/lib/experiments/routes";
import { isNotRun, runDataLabel, runFiguresText } from "@/lib/experiments/runs";
import { runKindLabel } from "@/lib/experiments/vocabulary";
import { formatDate } from "@/lib/format";

/** How many of a version's runs its page lists, newest first. */
export const MODEL_RUNS_SHOWN = 50;

/**
 * The runs that name this version (ADR-0028): the run that trained it, its
 * evaluations and its calibrations, newest first, each linked to its page.
 * Read with `research.manage`; the page leaves the card out
 * without it.
 */
export function ModelRunsCard({ modelId }: { modelId: string }) {
  const runs = useQuery(
    experimentRunsListOptions({
      query: { model_version_id: modelId, limit: MODEL_RUNS_SHOWN },
    }),
  );
  const rows = runs.data?.data?.items ?? [];
  return (
    <Card data-testid="model-runs">
      <CardHeader>
        <CardTitle>Runs</CardTitle>
        <CardDescription>
          The recorded runs that name this version, newest first: the run that
          trained it, its evaluations and its calibrations.
          {runs.data?.data?.next_cursor
            ? ` The newest ${MODEL_RUNS_SHOWN} are shown.`
            : ""}
        </CardDescription>
      </CardHeader>
      <CardContent>
        {runs.isPending ? <Skeleton className="h-16 w-full" /> : null}
        {runs.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(runs.error)}
          </p>
        ) : null}
        {runs.isSuccess && rows.length === 0 ? (
          <p
            className="text-sm text-muted-foreground"
            data-testid="model-runs-empty"
          >
            No recorded run names this version yet.
          </p>
        ) : null}
        {rows.length > 0 ? (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Run</TableHead>
                <TableHead>Data</TableHead>
                <TableHead>Purpose</TableHead>
                <TableHead>Figures</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((run) => (
                <TableRow key={run.id} data-testid="model-run-row">
                  <TableCell className="align-top">
                    <Link
                      className="font-medium hover:underline"
                      href={runHref(run.id)}
                    >
                      {run.name}
                    </Link>
                    <span className="block text-xs text-muted-foreground">
                      {runKindLabel(run.kind)} · {formatDate(run.created_at)}
                    </span>
                  </TableCell>
                  <TableCell className="align-top">
                    <span className="flex flex-col gap-1">
                      <span>
                        {runDataLabel(run)} · {splitName(run.split)}
                      </span>
                      {run.data_version?.provisional ? (
                        <ProvisionalBadge />
                      ) : null}
                    </span>
                  </TableCell>
                  <TableCell className="align-top">
                    <PurposeBadge purpose={run.purpose} />
                  </TableCell>
                  <TableCell className="align-top tabular-nums">
                    {isNotRun(run) ? <NotRunBadge /> : runFiguresText(run)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : null}
      </CardContent>
    </Card>
  );
}

"use client";

import {
  datasetsListOptions,
  type ExperimentRunOut,
  experimentRunsGetOptions,
  experimentRunsListInfiniteOptions,
  modelsListOptions,
} from "@intentguard/api-client";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import {
  NotRunBadge,
  ProvisionalBadge,
  PurposeBadge,
} from "@/components/experiments/run-badges";
import {
  hasFilters,
  NO_FILTERS,
  type RunFilters,
  RunsFilters,
} from "@/components/experiments/runs-filters";
import { Button } from "@/components/ui/button";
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
import { counted } from "@/lib/batches";
import { splitName } from "@/lib/datasets/versions";
import { runHref } from "@/lib/experiments/routes";
import {
  type ExperimentGroup,
  groupByExperiment,
  isNotRun,
  notRunProbe,
  notRunText,
  runDataLabel,
  runDatasetName,
  runFiguresText,
  runModelLabel,
  shortCommit,
} from "@/lib/experiments/runs";
import { runKindLabel } from "@/lib/experiments/vocabulary";
import { formatDate } from "@/lib/format";

/** Why the list shows no run: none recorded, none matching, or none among those read so far. */
function emptyText(filters: RunFilters, more: boolean): string {
  if (more) {
    // Only the dataset narrows the runs read: the API may hold matches further.
    return "None of the runs read so far match these filters: load more to look further.";
  }
  return hasFilters(filters)
    ? "No runs match these filters."
    : "No runs yet. Runs are recorded from the command line (run_experiment, train, eval --save).";
}

/** How many runs a page of the list holds. */
export const RUNS_PAGE = 100;

/**
 * What a probe-refused run predicted, read from its own page's query: the
 * list carries no metrics, and such runs are few (ADR-0031).
 */
function NotRunFigures({ runId }: { runId: string }) {
  const detail = useQuery(
    experimentRunsGetOptions({ path: { run_id: runId } }),
  );
  const run = detail.data?.data;
  return (
    <span className="flex flex-col gap-1">
      <NotRunBadge />
      <span
        className="text-xs text-muted-foreground"
        data-testid="run-not-run-figures"
      >
        {run ? notRunText(notRunProbe(run)) : "refused by the probe"}
      </span>
    </span>
  );
}

function RunRow({ run }: { run: ExperimentRunOut }) {
  return (
    <TableRow data-testid="run-row" data-run={run.id}>
      <TableCell className="align-top">
        <span className="flex flex-col">
          <Link className="font-medium hover:underline" href={runHref(run.id)}>
            {runKindLabel(run.kind)}
            <span className="sr-only">
              {" "}
              run of {run.name}, {formatDate(run.created_at)}
            </span>
          </Link>
          <time
            className="text-xs text-muted-foreground"
            dateTime={run.created_at}
          >
            {formatDate(run.created_at)}
          </time>
        </span>
      </TableCell>
      <TableCell className="align-top">
        <span className="font-mono text-xs">{runModelLabel(run)}</span>
      </TableCell>
      <TableCell className="align-top">
        <span className="flex flex-col gap-1">
          <span data-testid="run-data">
            {runDataLabel(run)} · {splitName(run.split)}
          </span>
          {run.data_version?.provisional ? <ProvisionalBadge /> : null}
        </span>
      </TableCell>
      <TableCell className="align-top">
        <PurposeBadge purpose={run.purpose} />
      </TableCell>
      <TableCell className="align-top tabular-nums">
        {isNotRun(run) ? (
          <NotRunFigures runId={run.id} />
        ) : (
          <span data-testid="run-figures">{runFiguresText(run)}</span>
        )}
      </TableCell>
      <TableCell className="align-top font-mono text-xs text-muted-foreground">
        {shortCommit(run.commit)}
        {run.dirty ? " (dirty)" : ""}
      </TableCell>
    </TableRow>
  );
}

function ExperimentSection({
  group,
}: {
  group: ExperimentGroup<ExperimentRunOut>;
}) {
  return (
    <section
      className="space-y-2"
      data-testid="experiment-group"
      data-experiment={group.name}
    >
      <h3 className="flex flex-wrap items-baseline gap-2 text-sm font-medium">
        <span className="font-mono">{group.name}</span>
        <span className="text-xs font-normal text-muted-foreground">
          {counted(group.runs.length, "run", "runs")}
        </span>
      </h3>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Run</TableHead>
            <TableHead>Model</TableHead>
            <TableHead>Data</TableHead>
            <TableHead>Purpose</TableHead>
            <TableHead>Figures</TableHead>
            <TableHead>Commit</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {group.runs.map((run) => (
            <RunRow key={run.id} run={run} />
          ))}
        </TableBody>
      </Table>
    </section>
  );
}

/** The model and dataset names the filters offer: what the organization may read. */
function useFilterChoices() {
  const models = useQuery(modelsListOptions());
  const datasets = useQuery(datasetsListOptions({ query: { limit: 200 } }));
  return {
    models: (models.data?.data ?? []).map((model) => model.name),
    datasets: (datasets.data?.data?.items ?? []).map((d) => d.name),
  };
}

/**
 * The research runs the organization may read (ADR-0028): the project's,
 * recorded from the repository's configs, and its own. Newest first,
 * grouped by experiment (the config's `name`), each linked to its page;
 * narrowed by kind, split, purpose, model and dataset.
 */
export function RunsPanel() {
  const [filters, setFilters] = useState<RunFilters>(NO_FILTERS);
  const choices = useFilterChoices();
  const list = useInfiniteQuery({
    ...experimentRunsListInfiniteOptions({
      query: {
        kind: filters.kind || null,
        split: filters.split || null,
        purpose: filters.purpose || null,
        model: filters.model || null,
        limit: RUNS_PAGE,
      },
    }),
    // The generated helper spreads the page param into the request, so the
    // first page is an empty override and later pages carry the cursor.
    initialPageParam: { query: {} },
    getNextPageParam: (last) => last.data?.next_cursor ?? null,
  });
  const read = list.data?.pages.flatMap((p) => p.data?.items ?? []) ?? [];
  const runs = filters.dataset
    ? read.filter((run) => runDatasetName(run) === filters.dataset)
    : read;
  const groups = groupByExperiment(runs);

  return (
    <Card data-testid="runs-card">
      <CardHeader>
        <CardTitle>Runs</CardTitle>
        <CardDescription>
          Newest first, by experiment. Every run names its config, its dataset
          version and checksum, and its commit; the test split is read only by a
          configuration&apos;s final run and its reproductions.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        <RunsFilters
          filters={filters}
          // What the runs read so far name too: a model trained in process
          // is in no registry, a Phase 1 dataset label in no dataset list.
          models={[...choices.models, ...read.map((run) => run.model_name)]}
          datasets={[...choices.datasets, ...read.map(runDatasetName)]}
          onChange={setFilters}
        />
        {filters.dataset && list.hasNextPage ? (
          <p
            className="text-xs text-muted-foreground"
            data-testid="runs-dataset-note"
          >
            The dataset narrows the runs read so far: load more to look further.
          </p>
        ) : null}
        {list.isPending ? <Skeleton className="h-24 w-full" /> : null}
        {list.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(list.error)}
          </p>
        ) : null}
        {list.isSuccess && groups.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="runs-empty">
            {emptyText(filters, list.hasNextPage)}
          </p>
        ) : null}
        {groups.map((group) => (
          <ExperimentSection key={group.name} group={group} />
        ))}
        {list.hasNextPage ? (
          <Button
            variant="outline"
            onClick={() => list.fetchNextPage()}
            disabled={list.isFetchingNextPage}
          >
            {list.isFetchingNextPage ? "Loading…" : "Load more"}
          </Button>
        ) : null}
      </CardContent>
    </Card>
  );
}

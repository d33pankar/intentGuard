"use client";

import {
  type DatasetOut,
  datasetsListOptions,
  datasetVersionsListOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useId, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import { counted } from "@/lib/batches";
import { versionHref } from "@/lib/datasets/routes";

/** How many of a dataset's versions it lists, newest first. */
export const VERSIONS_SHOWN = 20;

/** A dataset's newest versions, each linked to its page; read when the dataset is opened. */
function DatasetVersions({ dataset, id }: { dataset: DatasetOut; id: string }) {
  const versions = useQuery(
    datasetVersionsListOptions({
      path: { dataset_id: dataset.id },
      query: { limit: VERSIONS_SHOWN },
    }),
  );
  const rows = versions.data?.data?.items ?? [];
  return (
    <div id={id} className="space-y-2" data-testid="dataset-versions">
      {versions.isPending ? <Skeleton className="h-7 w-48" /> : null}
      {versions.isError ? (
        <p className="text-sm text-destructive">
          {problemMessage(versions.error)}
        </p>
      ) : null}
      {versions.isSuccess && rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">No versions yet.</p>
      ) : null}
      {rows.length > 0 ? (
        <ul className="flex flex-wrap gap-2">
          {rows.map((version) => (
            <li key={version.id}>
              <Link
                className={buttonVariants({ variant: "outline", size: "sm" })}
                href={versionHref(version.id)}
                title={`Content SHA-256 ${version.content_sha256}`}
              >
                <span className="sr-only">{dataset.name}</span> v
                {version.version} ·{" "}
                {counted(version.item_count, "item", "items")}
                {version.provisional ? " · provisional" : ""}
              </Link>
            </li>
          ))}
        </ul>
      ) : null}
      {versions.data?.data?.next_cursor ? (
        <p className="text-xs text-muted-foreground">
          The newest {VERSIONS_SHOWN} versions are shown.
        </p>
      ) : null}
    </div>
  );
}

/** A dataset, and its versions on demand: a list of datasets reads none until asked. */
function DatasetEntry({ dataset }: { dataset: DatasetOut }) {
  const versionsId = useId();
  const [open, setOpen] = useState(false);
  return (
    <li className="space-y-2 py-3 first:pt-0" data-testid="dataset-entry">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium" data-testid="dataset-name">
          {dataset.name}
        </span>
        {dataset.is_project ? <Badge variant="outline">Project</Badge> : null}
        {dataset.task === "multichannel" ? (
          <Badge variant="outline" data-testid="dataset-multichannel">
            Multichannel
          </Badge>
        ) : null}
        <span className="font-mono text-xs text-muted-foreground">
          {dataset.label_rule}
          {dataset.case_label_rule ? ` · cases ${dataset.case_label_rule}` : ""}
        </span>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="ml-auto"
          aria-expanded={open}
          aria-controls={open ? versionsId : undefined}
          onClick={() => setOpen((shown) => !shown)}
        >
          {open ? "Hide versions" : "Show versions"}{" "}
          <span className="sr-only">of {dataset.name}</span>
        </Button>
      </div>
      {dataset.description ? (
        <p className="text-sm text-muted-foreground">{dataset.description}</p>
      ) : null}
      {open ? <DatasetVersions dataset={dataset} id={versionsId} /> : null}
    </li>
  );
}

/**
 * The datasets (ADR-0028, ADR-0029): the project's, registered from the
 * repository, and the organization's own, cut from closed tasks; each
 * opens to its versions. A multichannel one (slice 4.9) holds cases, and
 * names the rule they were labelled by beside its texts' rule.
 */
export function DatasetsCard() {
  const datasets = useQuery(datasetsListOptions({ query: { limit: 200 } }));
  const rows = datasets.data?.data?.items ?? [];
  return (
    <Card data-testid="datasets-card">
      <CardHeader>
        <CardTitle>Datasets</CardTitle>
        <CardDescription>
          The project&apos;s, registered from the repository, and the
          organization&apos;s own, cut from closed tasks. A version is frozen:
          its manifest, checksums and leakage report never change.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {datasets.isPending ? <Skeleton className="h-16 w-full" /> : null}
        {datasets.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(datasets.error)}
          </p>
        ) : null}
        {datasets.isSuccess && rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No datasets yet: close a task, then create a version from it.
          </p>
        ) : null}
        {rows.length > 0 ? (
          <ul className="divide-y" data-testid="datasets-list">
            {rows.map((dataset) => (
              <DatasetEntry key={dataset.id} dataset={dataset} />
            ))}
          </ul>
        ) : null}
      </CardContent>
    </Card>
  );
}

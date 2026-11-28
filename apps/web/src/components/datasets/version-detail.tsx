"use client";

import {
  type DatasetVersionDetailOut,
  datasetVersionsGetOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { LeakageCard } from "@/components/datasets/leakage-card";
import {
  CasesCard,
  ChecksumsCard,
  CountsCard,
  ExclusionsCard,
} from "@/components/datasets/version-cards";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import { counted } from "@/lib/batches";
import { DATASETS_HREF, versionHref } from "@/lib/datasets/routes";
import { versionSourceLabel } from "@/lib/datasets/versions";
import { formatDate } from "@/lib/format";

/** The parent the version kept its splits from, and its note. */
function VersionNotes({ version }: { version: DatasetVersionDetailOut }) {
  if (!version.parent_id && !version.note) {
    return null;
  }
  return (
    <dl className="grid grid-cols-[8rem_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm">
      {version.parent_id ? (
        <>
          <dt className="text-muted-foreground">Parent</dt>
          <dd>
            <Link
              className="hover:underline"
              href={versionHref(version.parent_id)}
            >
              The previous version
            </Link>
            : its items kept their splits.
          </dd>
        </>
      ) : null}
      {version.note ? (
        <>
          <dt className="text-muted-foreground">Note</dt>
          <dd className="whitespace-pre-wrap">{version.note}</dd>
        </>
      ) : null}
    </dl>
  );
}

/**
 * One dataset version, full page (ADR-0028, ADR-0029): its counts by split,
 * label, scenario and style, its checksums and its leakage report. A
 * version a model wrote or labelled carries a "provisional" badge. Hashes
 * and counts only: the page never shows an item's text.
 */
export function VersionDetail({
  versionId,
  canManage,
}: {
  versionId: string;
  canManage: boolean;
}) {
  const version = useQuery({
    ...datasetVersionsGetOptions({ path: { version_id: versionId } }),
    enabled: canManage,
  });

  if (!canManage) {
    return (
      <p className="text-sm text-muted-foreground" data-testid="version-denied">
        Owners, admins and researchers read dataset versions.
      </p>
    );
  }
  if (version.isPending) {
    return <Skeleton className="h-40 w-full" />;
  }
  const v = version.data?.data;
  if (!v) {
    return (
      <p className="text-sm text-destructive">
        {problemMessage(version.error, "Dataset version not found")}
      </p>
    );
  }

  return (
    <div className="space-y-6" data-testid="version-detail">
      <PageHeader
        crumbs={[{ href: DATASETS_HREF, label: "Datasets" }]}
        title={
          <span className="flex flex-wrap items-center gap-3">
            <span data-testid="version-title">
              {v.dataset_name} v{v.version}
            </span>
            {v.provisional ? (
              <Badge variant="outline" data-testid="version-provisional">
                Provisional
              </Badge>
            ) : null}
          </span>
        }
        description={
          <>
            <span data-testid="version-items">
              {counted(v.item_count, "item", "items")}
            </span>
            {` · ${versionSourceLabel(v.source)} · ${formatDate(v.created_at)}`}
          </>
        }
      />
      {v.provisional ? (
        <p className="text-sm text-muted-foreground">
          Provisional: a model wrote or labelled at least one item, so no
          citable number stands on this version alone.
        </p>
      ) : null}
      <VersionNotes version={v} />
      <CountsCard version={v} />
      <CasesCard version={v} />
      <ExclusionsCard version={v} />
      <div className="grid gap-6 lg:grid-cols-2">
        <ChecksumsCard version={v} />
        <LeakageCard version={v} />
      </div>
    </div>
  );
}

"use client";

import {
  type DisagreementOut,
  modelsCompareDisagreementsInfiniteOptions,
} from "@intentguard/api-client";
import { useInfiniteQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useId } from "react";
import type { ConfusionCell } from "@/components/models/comparison-figures";
import { Button } from "@/components/ui/button";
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
import { formatDate } from "@/lib/format";
import { shortId } from "@/lib/models";
import { guardName } from "@/lib/reviews";
import { formatScore, labelName } from "@/lib/shadow";

/** How many disagreements a page holds. */
export const DISAGREEMENTS_PAGE = 50;

/** What a comparison covers: the campaign, the period `[from, to)` and the prompt style. */
export interface BaseScope {
  campaign_id: string;
  from: string;
  to: string;
  prompt_style: string | null;
}

/** A comparison's scope, read against every deciding model (null) or one. */
export interface ComparisonScope extends BaseScope {
  active_model_id: string | null;
}

/** A label and the score it was read from, with the raw score when that differs. */
function LabelScore({
  label,
  used,
  raw,
  guard = "",
}: {
  label: string;
  used: number;
  raw: number;
  guard?: string;
}) {
  const rule = guardName(guard);
  return (
    <>
      <span className="font-medium">{labelName(label)}</span>{" "}
      <span className="tabular-nums">{formatScore(used)}</span>
      {used === raw ? null : (
        <span className="text-xs text-muted-foreground tabular-nums">
          {" "}
          (raw {formatScore(raw)})
        </span>
      )}
      {rule ? (
        <span className="block text-xs text-muted-foreground">
          by the {rule} rule
        </span>
      ) : null}
    </>
  );
}

function DisagreementRow({
  row,
  names,
}: {
  row: DisagreementOut;
  names: ReadonlyMap<string, string>;
}) {
  const decider = names.size > 1 ? names.get(row.active_model_version_id) : "";
  return (
    <TableRow data-testid="disagreement-row">
      <TableCell>
        <Link
          className="font-mono text-xs underline"
          href={`/communications/${encodeURIComponent(row.communication_id)}`}
          title={row.communication_id}
        >
          {shortId(row.communication_id)}
        </Link>
      </TableCell>
      <TableCell
        className="whitespace-normal"
        data-testid="disagreement-active"
      >
        <LabelScore
          label={row.active_label}
          used={row.active_score_used}
          raw={row.active_score}
        />
        {decider ? (
          <span className="block font-mono text-xs text-muted-foreground">
            {decider}
          </span>
        ) : null}
      </TableCell>
      <TableCell
        className="whitespace-normal"
        data-testid="disagreement-candidate"
      >
        <LabelScore
          label={row.candidate_label}
          used={row.candidate_score_used}
          raw={row.candidate_score}
          guard={row.candidate_guard}
        />
      </TableCell>
      <TableCell className="text-muted-foreground">
        {formatDate(row.created_at)}
      </TableCell>
    </TableRow>
  );
}

/**
 * The calls the two models labelled apart, newest first (ADR-0032): each
 * linked to its communication's page, with both labels and the scores they
 * were read from; ids and figures only, never a call's text. A cell of the
 * confusion (`selected`) narrows them to that pair of labels.
 */
export function ComparisonDisagreements({
  modelId,
  scope,
  names = new Map(),
  selected,
  onClear,
}: {
  modelId: string;
  scope: ComparisonScope;
  /** The deciding models' names by version id: a row names its own when there are several. */
  names?: ReadonlyMap<string, string>;
  selected: ConfusionCell | null;
  onClear: () => void;
}) {
  const list = useInfiniteQuery({
    ...modelsCompareDisagreementsInfiniteOptions({
      path: { model_id: modelId },
      query: {
        ...scope,
        active_label: selected?.active ?? null,
        candidate_label: selected?.candidate ?? null,
        limit: DISAGREEMENTS_PAGE,
      },
    }),
    // An operation with a path parameter and a required query: the first
    // page names both, which the key's query already holds.
    initialPageParam: {
      path: { model_id: modelId },
      query: { campaign_id: scope.campaign_id },
    },
    getNextPageParam: (last) => last.data?.next_cursor ?? null,
  });
  const rows = list.data?.pages.flatMap((p) => p.data?.items ?? []) ?? [];
  const heading = useId();
  return (
    <section
      className="space-y-2"
      aria-labelledby={heading}
      data-testid="comparison-disagreements"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id={heading} className="text-sm font-medium">
          Calls labelled apart
        </h3>
        {selected ? (
          <span className="flex flex-wrap items-center gap-2 text-sm">
            <span data-testid="disagreements-filter">
              Deciding model {labelName(selected.active)}, this model{" "}
              {labelName(selected.candidate)}
            </span>
            <Button type="button" variant="outline" size="xs" onClick={onClear}>
              Show every disagreement
            </Button>
          </span>
        ) : null}
      </div>
      {list.isPending ? <Skeleton className="h-12 w-full" /> : null}
      {list.isError ? (
        <p className="text-sm text-destructive">{problemMessage(list.error)}</p>
      ) : null}
      {list.isSuccess && rows.length === 0 ? (
        <p
          className="text-sm text-muted-foreground"
          data-testid="disagreements-empty"
        >
          {selected
            ? "No call in this cell."
            : "The two models gave every shadowed call the same label."}
        </p>
      ) : null}
      {rows.length > 0 ? (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Call</TableHead>
              <TableHead>Deciding model</TableHead>
              <TableHead>This model</TableHead>
              <TableHead>Shadowed</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((row) => (
              <DisagreementRow key={row.id} row={row} names={names} />
            ))}
          </TableBody>
        </Table>
      ) : null}
      {list.hasNextPage ? (
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={list.isFetchingNextPage}
          onClick={() => list.fetchNextPage()}
        >
          {list.isFetchingNextPage ? "Loading…" : "Load more"}
        </Button>
      ) : null}
    </section>
  );
}

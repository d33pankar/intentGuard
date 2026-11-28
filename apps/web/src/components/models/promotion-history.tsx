"use client";

import {
  type ExperimentRunOut,
  type ModelPromotionOut,
  modelPromotionsListInfiniteOptions,
} from "@intentguard/api-client";
import { useInfiniteQuery } from "@tanstack/react-query";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import { runHref } from "@/lib/experiments/routes";
import { formatDate } from "@/lib/format";
import {
  modelStatusLabel,
  promotionActionLabel,
  runLabel,
  shortId,
} from "@/lib/models";

/** How many of a version's promotions a page of the history holds. */
export const PROMOTIONS_PAGE = 20;

/** Who made the change: a person, or an operator's command (`model_status`). */
function actorText(promotion: ModelPromotionOut): string {
  return promotion.actor?.email ?? "An operator (model_status)";
}

/**
 * The runs a promotion names: each as its label, linked to its page, when
 * the page read it, else by id.
 */
function EvidenceList({
  ids,
  runs,
}: {
  ids: readonly string[];
  runs: ReadonlyMap<string, ExperimentRunOut>;
}) {
  if (ids.length === 0) {
    return null;
  }
  return (
    <ul className="mt-1 space-y-0.5 text-xs text-muted-foreground">
      {ids.map((id) => {
        const run = runs.get(id);
        return (
          <li key={id} title={id}>
            Evidence:{" "}
            {run ? (
              <Link className="underline" href={runHref(id)}>
                {runLabel(run)}
              </Link>
            ) : (
              `run ${shortId(id)}`
            )}
          </li>
        );
      })}
    </ul>
  );
}

function PromotionEntry({
  promotion,
  runs,
}: {
  promotion: ModelPromotionOut;
  runs: ReadonlyMap<string, ExperimentRunOut>;
}) {
  return (
    <li className="py-3 first:pt-0" data-testid="promotion-entry">
      <p className="text-sm">
        <span className="font-medium" data-testid="promotion-action">
          {promotionActionLabel(promotion.action)}
        </span>{" "}
        <span className="text-muted-foreground">
          {modelStatusLabel(promotion.from_status)} →{" "}
          {modelStatusLabel(promotion.to_status)} · {actorText(promotion)} ·{" "}
          {formatDate(promotion.created_at)}
        </span>
      </p>
      {promotion.reason ? (
        <p
          className="mt-1 whitespace-pre-wrap text-sm"
          data-testid="promotion-reason"
        >
          {promotion.reason}
        </p>
      ) : (
        // A built-in's reasons are an operator's notes, kept from every
        // organization (ADR-0030): the API answers them empty.
        <p
          className="mt-1 text-xs text-muted-foreground"
          data-testid="promotion-reason-withheld"
        >
          The operator&apos;s reason is not shown for built-in models.
        </p>
      )}
      <EvidenceList ids={promotion.evidence_run_ids} runs={runs} />
    </li>
  );
}

/**
 * A version's promotions and demotions, newest first (ADR-0030): what
 * moved its status, who moved it, why, and on which evidence. The rows are
 * append-only; an operator's disable or enable is listed too.
 */
export function PromotionHistory({
  modelId,
  runs,
}: {
  modelId: string;
  /** The runs the page read, by id, to name a promotion's evidence. */
  runs: ReadonlyMap<string, ExperimentRunOut>;
}) {
  const history = useInfiniteQuery({
    ...modelPromotionsListInfiniteOptions({
      path: { model_id: modelId },
      query: { limit: PROMOTIONS_PAGE },
    }),
    // An operation with a path parameter: the first page names it too.
    initialPageParam: { path: { model_id: modelId }, query: {} },
    getNextPageParam: (last) => last.data?.next_cursor ?? null,
  });
  const rows = history.data?.pages.flatMap((p) => p.data?.items ?? []) ?? [];
  return (
    <Card data-testid="promotion-history">
      <CardHeader>
        <CardTitle>Promotion history</CardTitle>
        <CardDescription>
          Every change of its status, newest first, with the reason given.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {history.isPending ? <Skeleton className="h-12 w-full" /> : null}
        {history.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(history.error)}
          </p>
        ) : null}
        {history.isSuccess && rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            Never promoted or demoted.
          </p>
        ) : null}
        {rows.length > 0 ? (
          <ul className="divide-y">
            {rows.map((promotion) => (
              <PromotionEntry
                key={promotion.id}
                promotion={promotion}
                runs={runs}
              />
            ))}
          </ul>
        ) : null}
        {history.hasNextPage ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="mt-3"
            disabled={history.isFetchingNextPage}
            onClick={() => history.fetchNextPage()}
          >
            {history.isFetchingNextPage ? "Loading…" : "Load more"}
          </Button>
        ) : null}
      </CardContent>
    </Card>
  );
}

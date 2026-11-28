"use client";

import {
  campaignsGetOptions,
  customerStatusListOptions,
  type DecisionOut,
  decisionsListOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import { useRef, useState } from "react";
import {
  DecisionInputs,
  windowFacts,
} from "@/components/communications/decision-inputs";
import { DecisionPill } from "@/components/communications/decision-pill";
import { RecomputeDialog } from "@/components/communications/recompute-dialog";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import { reviewReasonText } from "@/lib/experiments/calibration";
import { formatDate, titleCase } from "@/lib/format";
import { type RecomputeContext, recomputeOffered } from "@/lib/recompute";
import { isWindowed, windowText } from "@/lib/windows";

/** How many versions the card lists, newest first. */
export const HISTORY_LIMIT = 20;

/** Who wrote a version, as people read it (`source` on a decision). */
const SOURCE_LABELS: Record<string, string> = {
  engine: "Engine",
  review: "Reviewed",
  override: "Overridden",
};

export function sourceLabel(source: string): string {
  return SOURCE_LABELS[source] ?? titleCase(source);
}

/**
 * The history card's query: the pair's versions across its merge group,
 * newest first. The communication page reads the same list (one request)
 * to tell whether its version was superseded.
 */
export function historyOptions(customerMid: string, campaignId: string) {
  return decisionsListOptions({
    query: {
      customer: customerMid,
      campaign_id: campaignId,
      limit: HISTORY_LIMIT,
    },
  });
}

/** What the pair's status and campaign say about Recompute, once read. */
interface RecomputeReads {
  /** The campaign's window policy, when the page read it. */
  windowPolicy: string | undefined;
  /** The pair's waiting windows, by id. */
  waitingWindows: readonly string[];
}

/** Where a version's row is on the page, for a link to it. */
export function historyAnchor(decisionId: string): string {
  return `decision-${decisionId}`;
}

/**
 * The pair's current version among those listed (ADR-0035,
 * `decisions_current` v3): the newest window by its end, the window
 * `default` last, and in it the newest version (the list is newest first).
 */
export function pairCurrent<
  T extends Pick<DecisionOut, "window_end" | "created_at">,
>(listed: readonly T[]): T | null {
  const end = (d: T) =>
    d.window_end ? Date.parse(d.window_end) : Number.NEGATIVE_INFINITY;
  return listed.reduce<T | null>(
    (best, d) =>
      best === null ||
      end(d) > end(best) ||
      (end(d) === end(best) &&
        Date.parse(d.created_at) > Date.parse(best.created_at))
        ? d
        : best,
    null,
  );
}

/**
 * The listed version that replaced `decision` as the pair's current one,
 * or null while it is current (as far as the list shows): a version
 * supersedes it, or the pair has decided in a newer window since.
 */
export function replacedBy<
  T extends Pick<
    DecisionOut,
    "id" | "supersedes_id" | "window_end" | "created_at"
  >,
>(decision: T, listed: readonly T[]): T | null {
  const current = pairCurrent(listed);
  if (!current || current.id === decision.id) {
    return null;
  }
  const superseded = listed.some((d) => d.supersedes_id === decision.id);
  const newerWindow =
    current.window_end !== null &&
    (decision.window_end === null ||
      Date.parse(current.window_end) > Date.parse(decision.window_end));
  return superseded || newerWindow ? current : null;
}

/**
 * The version a version replaced, as its row says it: by number when the
 * list holds it (with its customer's MID when a merged customer's series
 * wrote it), else as older than the list.
 */
export function supersedesText(
  decision: Pick<DecisionOut, "supersedes_id" | "customer">,
  listed: readonly Pick<DecisionOut, "id" | "version" | "customer">[],
): string | null {
  if (!decision.supersedes_id) {
    return null;
  }
  const replaced = listed.find((d) => d.id === decision.supersedes_id);
  if (!replaced) {
    return "Supersedes an older version";
  }
  return replaced.customer.mid === decision.customer.mid
    ? `Supersedes version ${replaced.version}`
    : `Supersedes version ${replaced.version} of ${replaced.customer.mid}`;
}

/**
 * Every decision version for a customer in a campaign, newest first: the
 * engine's after each call and, from the review queue on, the human verdicts
 * that supersede them. Versions are never rewritten, so the list only grows.
 * The list covers the customer's whole merge group; a version decided for a
 * merged customer names that customer's MID. A windowed campaign (ADR-0035)
 * decides once per window over every channel heard from there: each row
 * names its window, what it read (each input by channel, with its score,
 * kind, weight and availability), the expected channels it missed and the
 * version it supersedes; older windows stay in the list. A member who
 * manages the catalogue may recompute a window's current version while no
 * verdict holds it and its series does not wait (slice 4.8): the new
 * version, once written, is named above the list and joins it.
 */
export function DecisionHistory({
  customerMid,
  campaignId,
  canManage = false,
}: {
  customerMid: string;
  campaignId: string;
  /** Whether the member manages the catalogue (`catalog.manage`): offers Recompute. */
  canManage?: boolean;
}) {
  return canManage ? (
    <ManagedHistory customerMid={customerMid} campaignId={campaignId} />
  ) : (
    <HistoryCard
      customerMid={customerMid}
      campaignId={campaignId}
      reads={null}
    />
  );
}

/**
 * The history for a member who may recompute, with what Recompute reads
 * beside the versions: the campaign's window policy (a per-communication
 * version left from before the campaign decided by windows is never
 * recomputed) and the pair's waiting windows (the status line's own query:
 * a series that waits decides at its cutoff or with the next channel).
 * Nobody else's page reads either.
 */
function ManagedHistory({
  customerMid,
  campaignId,
}: {
  customerMid: string;
  campaignId: string;
}) {
  const campaign = useQuery(
    campaignsGetOptions({ path: { campaign_id: campaignId } }),
  );
  const status = useQuery(
    customerStatusListOptions({
      query: { customer: customerMid, campaign_id: campaignId },
    }),
  );
  return (
    <HistoryCard
      customerMid={customerMid}
      campaignId={campaignId}
      reads={{
        windowPolicy: campaign.data?.data?.window_policy,
        waitingWindows: (status.data?.data?.items ?? []).flatMap((row) =>
          row.waiting.map((window) => window.window_id),
        ),
      }}
    />
  );
}

/** The card; `reads` is null for a member who may not recompute. */
function HistoryCard({
  customerMid,
  campaignId,
  reads,
}: {
  customerMid: string;
  campaignId: string;
  reads: RecomputeReads | null;
}) {
  const canManage = reads !== null;
  const history = useQuery(historyOptions(customerMid, campaignId));
  const heading = useRef<HTMLDivElement>(null);
  const [recomputed, setRecomputed] = useState<DecisionOut | null>(null);
  const versions = history.data?.data?.items ?? [];
  const recompute: RecomputeContext = {
    // The campaign's policy once read, else whether any version is windowed.
    windowedCampaign:
      reads?.windowPolicy !== undefined
        ? reads.windowPolicy !== "per_communication"
        : versions.some(isWindowed),
    waitingWindows: reads?.waitingWindows ?? [],
  };
  const olderExist = Boolean(history.data?.data?.next_cursor);
  // A campaign that fuses names every row's window, `default` ones included
  // (versions from before it fused); one that never did names none.
  const windows = versions.some(isWindowed);

  return (
    <Card>
      <CardHeader>
        <CardTitle ref={heading} tabIndex={-1} className="outline-none">
          Decision history
        </CardTitle>
        <CardDescription>
          Every version decided for this customer in this campaign, newest
          first. A new communication, a review or an override adds a version;
          none is ever rewritten.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {recomputed ? <Recomputed decision={recomputed} /> : null}
        {history.isPending ? <Skeleton className="h-16 w-full" /> : null}
        {history.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(history.error)}
          </p>
        ) : null}
        {history.isSuccess && versions.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No versions decided yet.
          </p>
        ) : null}
        {versions.length > 0 ? (
          <ol className="divide-y text-sm" data-testid="decision-history">
            {versions.map((d) => (
              <li
                key={d.id}
                id={historyAnchor(d.id)}
                data-version={d.version}
                data-window={d.window_id}
                className="grid gap-2 py-2 sm:grid-cols-[3.5rem_auto_1fr_auto] sm:items-center sm:gap-x-4"
              >
                <span className="font-mono text-xs">v{d.version}</span>
                <span className="flex flex-wrap items-center gap-2">
                  <DecisionPill
                    decision={d}
                    className="px-2 py-0.5 text-xs"
                    testId="history-decision-pill"
                  />
                  <Badge variant="outline" data-testid="decision-source">
                    {sourceLabel(d.source)}
                  </Badge>
                  {d.customer.mid !== customerMid ? (
                    <span className="font-mono text-xs text-muted-foreground">
                      {d.customer.mid}
                    </span>
                  ) : null}
                </span>
                <span className="text-muted-foreground">{d.reason}</span>
                <span className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                  <span>
                    {d.author_display} · policy v{d.policy_version} ·{" "}
                    <time dateTime={d.created_at}>
                      {formatDate(d.created_at)}
                    </time>
                  </span>
                  {canManage ? (
                    <RecomputeDialog
                      decision={d}
                      offered={recomputeOffered(d, versions, recompute)}
                      returnFocus={heading}
                      onRecomputed={setRecomputed}
                    />
                  ) : null}
                </span>
                <VersionReads
                  decision={d}
                  listed={versions}
                  windows={windows}
                />
              </li>
            ))}
          </ol>
        ) : null}
        {olderExist ? (
          <p className="mt-2 text-xs text-muted-foreground">
            Only the latest {HISTORY_LIMIT} versions are shown.
          </p>
        ) : null}
      </CardContent>
    </Card>
  );
}

/** What a version read and replaced, under its row. */
function VersionReads({
  decision,
  listed,
  windows,
}: {
  decision: DecisionOut;
  listed: readonly DecisionOut[];
  windows: boolean;
}) {
  const facts = windows
    ? (windowFacts(decision) ?? windowText(decision))
    : null;
  const supersedes = supersedesText(decision, listed);
  // The version's own review code (a window cut off with no input, slice 4.8).
  const reviewReason = reviewReasonText(decision.review_reason);
  if (!facts && !supersedes && !reviewReason && decision.inputs.length === 0) {
    return null;
  }
  return (
    <div className="space-y-1 text-xs sm:col-span-3 sm:col-start-2">
      {facts || supersedes ? (
        <p className="flex flex-wrap gap-x-3 text-muted-foreground">
          {facts ? <span data-testid="history-window">{facts}</span> : null}
          {supersedes ? (
            <span data-testid="history-supersedes">{supersedes}</span>
          ) : null}
        </p>
      ) : null}
      {reviewReason ? (
        <p
          data-testid="history-review-reason"
          data-reason={decision.review_reason}
        >
          {reviewReason}
        </p>
      ) : null}
      <DecisionInputs inputs={decision.inputs} fusion={decision.fusion} />
    </div>
  );
}

/** The version a recompute just wrote: its number, its outcome and a link to its row. */
function Recomputed({ decision }: { decision: DecisionOut }) {
  return (
    <output
      className="mb-3 flex flex-wrap items-center gap-2 rounded-md border border-dashed bg-muted/40 px-3 py-2 text-sm"
      data-testid="recompute-result"
    >
      <span>
        Recomputed as{" "}
        <a className="underline" href={`#${historyAnchor(decision.id)}`}>
          version {decision.version}
        </a>
        {isWindowed(decision) ? `, ${windowText(decision)}` : ""}, under policy
        v{decision.policy_version}:
      </span>
      <DecisionPill
        decision={decision}
        className="px-2 py-0.5 text-xs"
        testId="recompute-result-pill"
      />
    </output>
  );
}

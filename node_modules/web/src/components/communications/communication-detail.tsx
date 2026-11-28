"use client";

import { communicationsGetOptions } from "@intentguard/api-client";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { BatchOrigin } from "@/components/communications/batch-origin";
import {
  AssessmentCard,
  EvidenceCard,
  TranscriptCard,
} from "@/components/communications/communication-cards";
import { DecisionAuthorBadge } from "@/components/communications/decision-author-badge";
import { DecisionCard } from "@/components/communications/decision-card";
import { DecisionHistory } from "@/components/communications/decision-history";
import {
  DecisionPill,
  undecidedLabel,
} from "@/components/communications/decision-pill";
import { ShadowCard } from "@/components/communications/shadow-card";
import { PageHeader } from "@/components/layout/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import { titleLead } from "@/lib/communications";
import {
  campaignLabel,
  formatCommunicationTime,
  titleCase,
} from "@/lib/format";
import { llmFailureText } from "@/lib/llm";

/** How often a pending communication is fetched again. */
export const POLL_MS = 1500;

/**
 * Lists fetched while the communication was pending keep showing it pending
 * until they go stale (30 s). When polling sees scoring end (scored, failed
 * or skipped), mark what an upload changes stale, once; a communication that
 * was never pending here changes nothing.
 */
function useInvalidateListsWhenScoringEnds(status: string | undefined): void {
  const queryClient = useQueryClient();
  const sawPending = useRef(false);
  useEffect(() => {
    if (status === "pending") {
      sawPending.current = true;
    } else if (status !== undefined && sawPending.current) {
      sawPending.current = false;
      invalidateAfter(queryClient, "ingest");
    }
  }, [status, queryClient]);
}

/** How long after a call was scored the Shadow card may keep reading its rows. */
export const SHADOW_FOLLOW_MS = 30_000;

/**
 * Whether the Shadow card follows its rows (ADR-0032): shadow models score
 * after the decision commits, at the lowest priority, so for a while after
 * the call was scored the card reads them again. The page follows a call it
 * saw go from pending to scored, and one its first read found scored less
 * than SHADOW_FOLLOW_MS ago (the scoring form waits for the result, so the
 * page usually opens on a scored call); never for longer than that. A call
 * that failed or was skipped has no shadow row to wait for.
 */
function useFollowShadows(
  status: string | undefined,
  scoredAt: string | null | undefined,
): boolean {
  const sawPending = useRef(false);
  const sawFirst = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const [following, setFollowing] = useState(false);
  useEffect(() => () => clearTimeout(timer.current), []);
  useEffect(() => {
    if (status === undefined) {
      return;
    }
    const first = !sawFirst.current;
    sawFirst.current = true;
    if (status === "pending") {
      sawPending.current = true;
      return;
    }
    const sawEnd = sawPending.current;
    sawPending.current = false;
    if (status !== "scored") {
      clearTimeout(timer.current);
      setFollowing(false);
      return;
    }
    const age = scoredAt ? Date.now() - Date.parse(scoredAt) : Number.NaN;
    const recent = Number.isFinite(age) && age < SHADOW_FOLLOW_MS;
    if (sawEnd || (first && recent)) {
      const left = recent
        ? Math.min(SHADOW_FOLLOW_MS, SHADOW_FOLLOW_MS - Math.max(0, age))
        : SHADOW_FOLLOW_MS;
      setFollowing(true);
      clearTimeout(timer.current);
      timer.current = setTimeout(() => setFollowing(false), left);
    }
  }, [status, scoredAt]);
  return following;
}

export function CommunicationDetail({
  communicationId,
  canReview = false,
  canManage = false,
  canResearch = false,
}: {
  communicationId: string;
  /** Whether the member may record verdicts (`reviews.decide`): offers the override. */
  canReview?: boolean;
  /** Whether the member manages the catalogue (`catalog.manage`): offers Recompute on the history. */
  canManage?: boolean;
  /** Whether the member runs research (`research.manage`): shows the shadow models' rows (ADR-0032). */
  canResearch?: boolean;
}) {
  const detail = useQuery({
    ...communicationsGetOptions({
      path: { communication_id: communicationId },
    }),
    refetchInterval: (query) =>
      query.state.data?.data?.communication.status === "pending"
        ? POLL_MS
        : false,
  });
  useInvalidateListsWhenScoringEnds(detail.data?.data?.communication.status);
  const followShadows = useFollowShadows(
    detail.data?.data?.communication.status,
    detail.data?.data?.communication.scored_at,
  );

  if (detail.isPending) {
    return <Skeleton className="h-40 w-full" />;
  }
  if (detail.isError || !detail.data?.data) {
    return (
      <p className="text-sm text-destructive">
        {problemMessage(detail.error, "Communication not found")}
      </p>
    );
  }
  const { communication: c, assessment, decision, waiting } = detail.data.data;
  const pending = c.status === "pending";

  return (
    <div className="space-y-6">
      <PageHeader
        crumbs={[{ href: "/communications", label: "Communications" }]}
        title={
          <span className="flex flex-wrap items-center gap-3">
            <span data-testid="communication-title">
              {titleLead(c.channel)}{" "}
              <Link className="underline" href={`/customers/${c.customer.mid}`}>
                {c.customer.full_name || c.customer.mid}
              </Link>
            </span>
            <DecisionPill
              decision={decision}
              emptyLabel={undecidedLabel(c.status, waiting !== null)}
            />
            <DecisionAuthorBadge decision={decision} />
          </span>
        }
        description={`${formatCommunicationTime(c)} · ${campaignLabel(c.campaign)} · ${c.customer.mid}`}
      />
      {c.batch_id ? <BatchOrigin batchId={c.batch_id} /> : null}
      {pending ? (
        <p
          className="text-sm text-muted-foreground"
          data-testid="scoring-pending"
        >
          Scoring is queued; this page refreshes until the result arrives.
        </p>
      ) : null}
      {c.status === "failed" || c.status === "skipped" ? (
        <p className="text-sm text-destructive" data-testid="scoring-error">
          {titleCase(c.status)}: {c.error || "no details"}
          {/* An LLM call's failure is stored as its fixed code (ADR-0036). */}
          {llmFailureText(c.error) ? ` · ${llmFailureText(c.error)}` : null}
        </p>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-2">
        <DecisionCard
          communication={c}
          decision={decision}
          waiting={waiting}
          canReview={canReview}
          canResearch={canResearch}
        />
        <AssessmentCard assessment={assessment} />
      </div>

      {canResearch ? (
        <ShadowCard
          communicationId={c.id}
          campaignId={c.campaign.id}
          scoredAt={c.scored_at}
          primary={assessment}
          follow={followShadows}
          pending={pending}
        />
      ) : null}

      {assessment ? <EvidenceCard assessment={assessment} /> : null}

      <DecisionHistory
        customerMid={c.customer.mid}
        campaignId={c.campaign.id}
        canManage={canManage}
      />

      <TranscriptCard communication={c} />
    </div>
  );
}

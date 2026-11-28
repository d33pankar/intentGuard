"use client";

import {
  type CommunicationDetailOut,
  communicationsGetOptions,
  type DecisionOut,
  decisionsGetOptions,
  type QueueItemOut,
  type ReviewOut,
  reviewsQueueDecisionsOptions,
} from "@intentguard/api-client";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { type ReactNode, useState } from "react";
import {
  AssessmentCard,
  EvidenceCard,
  TranscriptCard,
} from "@/components/communications/communication-cards";
import { DecisionHistory } from "@/components/communications/decision-history";
import { DecisionPill } from "@/components/communications/decision-pill";
import { PageHeader } from "@/components/layout/page-header";
import { AssignmentControls } from "@/components/review/assignment-controls";
import {
  FusedDecisionCard,
  FusedInputs,
} from "@/components/review/fused-inputs";
import {
  ModelVerdict,
  SlaBadge,
  WaitingBadge,
} from "@/components/review/queue-badges";
import { VerdictForm } from "@/components/review/verdict-form";
import { PairStatusLine } from "@/components/status/pair-status-line";
import { buttonVariants } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import type { OperationId } from "@/lib/api/invalidate";
import { reviewReasonText } from "@/lib/experiments/calibration";
import { campaignLabel } from "@/lib/format";
import { queueItemHref } from "@/lib/reviews";
import { isWindowed, windowText } from "@/lib/windows";

/** How many of the customer's queue items the page reads to find its own. */
export const QUEUE_LOOKUP_LIMIT = 50;

/** The decision history card's query; a reload reads it again too. */
const HISTORY: OperationId = "decisionsList";
/** The pair's status line's query, which a newer version moves; a reload reads it again too. */
const PAIR_STATUS: OperationId = "customerStatusList";

const LINK_BUTTON = buttonVariants({ variant: "outline", size: "sm" });

/**
 * Whether a queue item is the reviewed decision's pair: same customer and
 * campaign. The queue holds one row per pair, its newest window's
 * (ADR-0035), so a newer window's item is the pair's too.
 */
function samePair(item: QueueItemOut, reviewed: DecisionOut): boolean {
  const customer = reviewed.customer.id;
  return (
    item.decision.campaign_id === reviewed.campaign_id &&
    (item.decision.decided_customer_id === customer ||
      item.decision.customer.id === customer)
  );
}

/**
 * One queue item, full page: the decision under review, the pair's campaign
 * status, where it stands in the queue, the verdict form, the model's
 * assessment and evidence, the pair's decision history and the transcript.
 * The route names the decision; the communication behind it comes from the
 * queue link and may be missing, in which case the transcript is unavailable
 * and the rest still works. A fused decision (ADR-0035) shows every input
 * it read instead, each with its text and evidence, and says a verdict
 * labels the case.
 */
export function ReviewDecisionDetail({
  decisionId,
  communicationId,
  membershipId,
  canDecide,
  canManage = false,
}: {
  decisionId: string;
  communicationId: string | null;
  membershipId: string | null;
  canDecide: boolean;
  /** Whether the member manages the catalogue (`catalog.manage`): offers Recompute on the history. */
  canManage?: boolean;
}) {
  const queryClient = useQueryClient();
  const [recorded, setRecorded] = useState<ReviewOut | null>(null);
  const decision = useQuery(
    decisionsGetOptions({ path: { decision_id: decisionId } }),
  );
  const reviewed = decision.data?.data ?? null;
  const communication = useQuery({
    ...communicationsGetOptions({
      path: { communication_id: communicationId ?? "" },
    }),
    enabled: communicationId !== null,
  });
  // The queue has no item endpoint: read the customer's items and pick this one.
  const queue = useQuery({
    ...reviewsQueueDecisionsOptions({
      query: { q: reviewed?.customer.mid ?? "", limit: QUEUE_LOOKUP_LIMIT },
    }),
    enabled: reviewed !== null,
  });
  const items = queue.data?.data?.items ?? [];
  const item = items.find((i) => i.decision.id === decisionId) ?? null;

  // After a 409 `decision_superseded`: someone else's verdict, or a newer call,
  // replaced this version. Read again what shows the pair's state now; the
  // version itself never changes.
  const reload = () => {
    void queue.refetch();
    if (communicationId !== null) {
      void communication.refetch();
    }
    void queryClient.invalidateQueries({ queryKey: [{ _id: HISTORY }] });
    void queryClient.invalidateQueries({ queryKey: [{ _id: PAIR_STATUS }] });
  };

  if (decision.isPending) {
    return <Skeleton className="h-40 w-full" />;
  }
  if (decision.isError || !reviewed) {
    return (
      <p className="text-sm text-destructive">
        {problemMessage(decision.error, "Decision not found")}
      </p>
    );
  }

  const detail = communication.data?.data ?? null;
  const campaign = item?.campaign ?? detail?.communication.campaign ?? null;
  const now = Date.now();
  const fused = isWindowed(reviewed);

  let verdict: ReactNode;
  if (recorded) {
    verdict = <ReviewResult review={recorded} />;
  } else if (queue.isPending) {
    verdict = <Skeleton className="h-24 w-full" />;
  } else if (queue.isError) {
    verdict = (
      <p className="text-sm text-destructive">{problemMessage(queue.error)}</p>
    );
  } else if (!item) {
    const newer = items.find((i) => samePair(i, reviewed)) ?? null;
    verdict = <NotQueued reviewed={reviewed} newer={newer} />;
  } else if (!canDecide) {
    verdict = (
      <p className="text-sm text-muted-foreground">
        Owners, admins and reviewers record verdicts.
      </p>
    );
  } else {
    verdict = (
      <VerdictForm
        decisionId={decisionId}
        caseScoped={fused}
        noExample={fused && reviewed.inputs.length === 0}
        onRecorded={setRecorded}
        onReload={reload}
      />
    );
  }

  return (
    <div className="space-y-6" data-testid="review-item">
      <PageHeader
        crumbs={[{ href: "/review", label: "Review" }]}
        title={
          <span className="flex flex-wrap items-center gap-3">
            <span data-testid="review-title">
              {reviewed.customer.full_name || reviewed.customer.mid}
            </span>
            <DecisionPill decision={reviewed} />
          </span>
        }
        description={[
          campaign ? campaignLabel(campaign) : null,
          reviewed.customer.mid,
          fused ? windowText(reviewed) : null,
          `version ${reviewed.version}`,
        ]
          .filter(Boolean)
          .join(" · ")}
      />

      <PairStatusLine
        customerMid={reviewed.customer.mid}
        campaignId={reviewed.campaign_id}
      />

      {item && !recorded ? (
        <WhyItWaits
          reason={reviewed.reason}
          reviewReason={item.review_reason || reviewed.review_reason}
        />
      ) : null}

      {item && !recorded ? (
        <div
          className="flex flex-wrap items-center gap-x-6 gap-y-2 rounded-lg border bg-muted/40 px-4 py-3 text-sm"
          data-testid="review-status"
        >
          <span className="flex items-center gap-2">
            <span className="text-muted-foreground">Waiting</span>
            <WaitingBadge enteredAt={item.entered_at} now={now} />
          </span>
          <span className="flex items-center gap-2">
            <span className="text-muted-foreground">SLA</span>
            <SlaBadge item={item} now={now} />
          </span>
          <span className="flex items-center gap-2">
            <span className="text-muted-foreground">
              {fused ? "Newest input" : "Model"}
            </span>
            {fused && !item.assessment ? (
              // A window cut off with nothing scored in it has no input (slice 4.8).
              <span
                className="text-muted-foreground"
                data-testid="review-no-input"
              >
                none
              </span>
            ) : (
              <ModelVerdict assessment={item.assessment} />
            )}
          </span>
          {fused ? (
            <span
              className="flex items-center gap-2"
              data-testid="review-fused-score"
            >
              <span className="text-muted-foreground">Fused</span>
              <span className="tabular-nums">
                {reviewed.aggregate_score.toFixed(2)}
              </span>
            </span>
          ) : null}
          <AssignmentControls
            decisionId={decisionId}
            assignment={item.assignment}
            membershipId={membershipId}
            canDecide={canDecide}
          />
        </div>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Verdict</CardTitle>
            <CardDescription>
              Your verdict becomes a new version of this decision; this one
              stays in the history.
            </CardDescription>
          </CardHeader>
          <CardContent>{verdict}</CardContent>
        </Card>
        {fused ? (
          <FusedDecisionCard decision={reviewed} />
        ) : communicationId === null ? (
          <Card data-testid="transcript-unavailable">
            <CardHeader>
              <CardTitle>Transcript</CardTitle>
              <CardDescription>
                The transcript is unavailable: this page was opened without the
                communication behind the decision. Open the decision from the
                review queue to read it with the model's assessment.
              </CardDescription>
            </CardHeader>
          </Card>
        ) : (
          <CommunicationAssessment
            pending={communication.isPending}
            error={communication.isError ? communication.error : null}
            detail={detail}
          />
        )}
      </div>

      {fused ? <FusedInputs decision={reviewed} /> : null}

      {!fused && detail?.assessment ? (
        <EvidenceCard assessment={detail.assessment} />
      ) : null}

      <DecisionHistory
        customerMid={reviewed.customer.mid}
        campaignId={reviewed.campaign_id}
        canManage={canManage}
      />

      {!fused && detail ? (
        <TranscriptCard communication={detail.communication} />
      ) : null}
    </div>
  );
}

/**
 * Why the decision waits for a person: the decision's own reason and, when
 * the band could not read the score (ADR-0031), the review reason in words.
 */
function WhyItWaits({
  reason,
  reviewReason,
}: {
  reason: string;
  reviewReason: string;
}) {
  const words = reviewReasonText(reviewReason);
  if (!reason && !words) {
    return null;
  }
  return (
    <div className="space-y-1 text-sm" data-testid="review-why">
      {reason ? (
        <p>
          <span className="text-muted-foreground">Reason: </span>
          <span data-testid="review-decision-reason">{reason}</span>
        </p>
      ) : null}
      {words ? (
        <p data-testid="review-reason" data-reason={reviewReason}>
          {words}
        </p>
      ) : null}
    </div>
  );
}

/** The model's assessment of the communication behind the decision, once it is read. */
function CommunicationAssessment({
  pending,
  error,
  detail,
}: {
  pending: boolean;
  error: unknown;
  detail: CommunicationDetailOut | null;
}) {
  if (pending) {
    return <Skeleton className="h-40 w-full" />;
  }
  if (error || !detail) {
    return (
      <p className="text-sm text-destructive">
        {problemMessage(error, "Communication not found")}
      </p>
    );
  }
  return <AssessmentCard assessment={detail.assessment} />;
}

/** The verdict just recorded: the version it made and the way back to the queue. */
function ReviewResult({ review }: { review: ReviewOut }) {
  const result = review.resulting_decision;
  return (
    <div className="space-y-3 text-sm" data-testid="review-result">
      <p>
        Verdict recorded
        {result ? ` as version ${result.version}` : ""}.
      </p>
      {result ? (
        <DecisionPill decision={result} testId="review-result-pill" />
      ) : null}
      <div>
        <Link className={LINK_BUTTON} href="/review">
          Back to the queue
        </Link>
      </div>
    </div>
  );
}

/** Why the form is gone: the decision no longer waits for review. */
function NotQueued({
  reviewed,
  newer,
}: {
  reviewed: DecisionOut;
  newer: QueueItemOut | null;
}) {
  let message = "This decision is decided; it does not wait for review.";
  if (newer && newer.decision.window_id !== reviewed.window_id) {
    // Only the pair's newest window can wait for review (ADR-0035).
    message = `The customer's newer window (${windowText(newer.decision)}) waits for review; this version's window is no longer the pair's current one.`;
  } else if (newer) {
    message = "A newer version of this decision waits for review.";
  } else if (reviewed.status === "REQUIRES_REVIEW") {
    message =
      "This decision changed since the queue listed it; it no longer waits for review.";
  }
  return (
    <div className="space-y-3 text-sm" data-testid="review-not-queued">
      <p>{message}</p>
      <div className="flex flex-wrap gap-2">
        {newer ? (
          <Link
            className={LINK_BUTTON}
            href={queueItemHref(newer.decision.id, newer.communication_id)}
          >
            Open the newer version
          </Link>
        ) : null}
        <Link className={LINK_BUTTON} href="/review">
          Back to the queue
        </Link>
      </div>
    </div>
  );
}

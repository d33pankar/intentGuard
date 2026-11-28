"use client";

import {
  campaignsListOptions,
  reviewsQueueDecisionsInfiniteOptions,
  reviewsSummaryOptions,
} from "@intentguard/api-client";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useId, useState } from "react";
import { ConflictQueue } from "@/components/review/conflict-queue";
import {
  ModelVerdict,
  SlaBadge,
  WaitingBadge,
} from "@/components/review/queue-badges";
import {
  type Assignee,
  AssigneeFilter,
  MIN_SEARCH_CHARS,
  OverdueFilter,
  SearchFilter,
} from "@/components/review/queue-filters";
import { QueueSummary, tabLabel } from "@/components/review/queue-summary";
import { Button, buttonVariants } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Label } from "@/components/ui/label";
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
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { problemMessage } from "@/lib/api/errors";
import { reviewReasonText } from "@/lib/experiments/calibration";
import { campaignLabel, labelOf } from "@/lib/format";
import { type QueueTab, queueItemHref } from "@/lib/reviews";
import { isWindowed, windowText } from "@/lib/windows";

const PAGE_SIZE = 50;

/** A review reason as a queue row tags it; the row's title says it in full. */
const QUEUE_REASON_TAGS: Readonly<Record<string, string>> = {
  verdict_contested: "New evidence disagrees with the reviewer's verdict",
  calibration_missing: "No calibration: another model scored it",
  calibration_missing_for_style: "No calibration for the style asked",
  no_valid_input: "No channel gave a usable score before the cutoff",
};

/**
 * The review queue, in two tabs: decisions the engine sent to review, and
 * identity conflicts (ADR-0022), each oldest first with its age, SLA
 * standing and assignee, and each tab named with how many of its items
 * wait. Any member may read the queue; only those who may decide get the
 * "assigned to me" filter and count, and the controls that take items.
 */
export function ReviewQueue({
  canDecide,
  membershipId,
  initialTab = "decisions",
}: {
  canDecide: boolean;
  /** The signed-in member's membership, to tell their own assignments apart. */
  membershipId: string | null;
  /** The tab the page opens on; a link may ask for the conflicts (`?tab=conflicts`). */
  initialTab?: QueueTab;
}) {
  const summary = useQuery(reviewsSummaryOptions());
  const counts = summary.data?.data;
  return (
    <Tabs defaultValue={initialTab} className="gap-4">
      <TabsList>
        <TabsTrigger value="decisions">
          {tabLabel("Decisions", counts?.open)}
        </TabsTrigger>
        <TabsTrigger value="conflicts">
          {tabLabel("Identity conflicts", counts?.conflicts_open)}
        </TabsTrigger>
      </TabsList>
      <TabsContent value="decisions" className="space-y-6">
        <QueueSummary tab="decisions" canDecide={canDecide} />
        <DecisionQueue canDecide={canDecide} />
      </TabsContent>
      <TabsContent value="conflicts" className="space-y-6">
        <QueueSummary tab="conflicts" canDecide={canDecide} />
        <ConflictQueue canDecide={canDecide} membershipId={membershipId} />
      </TabsContent>
    </Tabs>
  );
}

function DecisionQueue({ canDecide }: { canDecide: boolean }) {
  const [assignee, setAssignee] = useState<Assignee>("any");
  const [campaignId, setCampaignId] = useState("");
  const [overdueOnly, setOverdueOnly] = useState(false);
  const [q, setQ] = useState("");
  const campaignFilterId = useId();
  const campaigns = useQuery(campaignsListOptions({ query: {} }));
  const queue = useInfiniteQuery({
    ...reviewsQueueDecisionsInfiniteOptions({
      query: {
        assignee,
        campaign_id: campaignId || null,
        overdue: overdueOnly ? true : null,
        q: q || null,
        limit: PAGE_SIZE,
      },
    }),
    // The generated helper spreads the page param into the request, so the
    // first page is an empty override and later pages carry the cursor.
    initialPageParam: { query: {} },
    getNextPageParam: (last) => last.data?.next_cursor ?? null,
  });
  const rows = queue.data?.pages.flatMap((p) => p.data?.items ?? []) ?? [];
  const filtered =
    assignee !== "any" || campaignId !== "" || overdueOnly || q !== "";
  const now = Date.now();

  return (
    <Card data-testid="review-queue">
      <CardHeader>
        <CardTitle>Decisions to review</CardTitle>
        <CardDescription>
          Oldest first. The engine sends a decision here when it cannot decide
          alone; a verdict takes it out.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-col gap-3 lg:flex-row lg:flex-wrap lg:items-end">
          <AssigneeFilter
            value={assignee}
            onChange={setAssignee}
            canDecide={canDecide}
          />
          <div className="space-y-1.5">
            <Label htmlFor={campaignFilterId}>Campaign</Label>
            <NativeSelect
              id={campaignFilterId}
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
          </div>
          <OverdueFilter checked={overdueOnly} onChange={setOverdueOnly} />
          <SearchFilter
            placeholder={`MID or name, ${MIN_SEARCH_CHARS}+ characters`}
            onSearch={setQ}
          />
        </div>

        {queue.isPending ? <Skeleton className="h-24 w-full" /> : null}
        {queue.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(queue.error)}
          </p>
        ) : null}
        {queue.isSuccess && rows.length === 0 ? (
          <p
            className="text-sm text-muted-foreground"
            data-testid="review-queue-empty"
          >
            {filtered
              ? "Nothing waiting for review matches these filters."
              : "Nothing waits for review."}
          </p>
        ) : null}
        {rows.length > 0 ? (
          <Table data-testid="review-queue-table">
            <TableHeader>
              <TableRow>
                <TableHead>Customer</TableHead>
                <TableHead>Product · campaign</TableHead>
                <TableHead>Model</TableHead>
                <TableHead>Waiting</TableHead>
                <TableHead>SLA</TableHead>
                <TableHead>Assignee</TableHead>
                <TableHead>
                  <span className="sr-only">Actions</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((item) => (
                <TableRow key={item.decision.id}>
                  <TableCell>
                    <span className="font-medium">
                      {item.decision.customer.full_name || "—"}
                    </span>{" "}
                    <span className="font-mono text-xs text-muted-foreground">
                      {item.decision.customer.mid}
                    </span>
                  </TableCell>
                  <TableCell>
                    {campaignLabel(item.campaign)}
                    {isWindowed(item.decision) ? (
                      <span
                        className="mt-1 block text-xs text-muted-foreground"
                        data-testid="queue-window"
                      >
                        {windowText(item.decision)}
                      </span>
                    ) : null}
                  </TableCell>
                  <TableCell>
                    {isWindowed(item.decision) ? (
                      // A fused decision: the assessment is its newest input's alone,
                      // and a window cut off with nothing scored has none.
                      <span
                        className="mb-1 block text-xs text-muted-foreground"
                        data-testid="queue-newest-input"
                      >
                        {item.assessment ? "Newest input" : "No input"}
                      </span>
                    ) : null}
                    {item.assessment || !isWindowed(item.decision) ? (
                      <ModelVerdict assessment={item.assessment} />
                    ) : null}
                    {isWindowed(item.decision) ? (
                      <span
                        className="mt-1 block text-xs"
                        data-testid="queue-fused-score"
                      >
                        Fused {item.decision.aggregate_score.toFixed(2)}
                      </span>
                    ) : null}
                    {item.review_reason ? (
                      <span
                        className="mt-1 block text-xs text-muted-foreground"
                        data-testid="queue-review-reason"
                        title={
                          reviewReasonText(item.review_reason) ?? undefined
                        }
                      >
                        {labelOf(
                          QUEUE_REASON_TAGS,
                          item.review_reason,
                          () => "Not read by the band",
                        )}
                      </span>
                    ) : null}
                  </TableCell>
                  <TableCell>
                    <WaitingBadge enteredAt={item.entered_at} now={now} />
                  </TableCell>
                  <TableCell>
                    <SlaBadge item={item} now={now} />
                  </TableCell>
                  <TableCell>
                    {item.assignment ? (
                      item.assignment.assignee_display
                    ) : (
                      <span className="text-muted-foreground">Unassigned</span>
                    )}
                  </TableCell>
                  <TableCell className="text-right">
                    <Link
                      className={buttonVariants({
                        variant: "outline",
                        size: "sm",
                      })}
                      href={queueItemHref(
                        item.decision.id,
                        item.communication_id,
                      )}
                    >
                      Review
                    </Link>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : null}
        {queue.hasNextPage ? (
          <Button
            variant="outline"
            onClick={() => queue.fetchNextPage()}
            disabled={queue.isFetchingNextPage}
          >
            {queue.isFetchingNextPage ? "Loading…" : "Load more"}
          </Button>
        ) : null}
      </CardContent>
    </Card>
  );
}

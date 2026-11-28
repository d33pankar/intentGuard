"use client";

import {
  type ConflictOut,
  type ConflictQueueItemOut,
  identityConflictsGetOptions,
  reviewsQueueConflictsOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { PageHeader } from "@/components/layout/page-header";
import { AssignmentControls } from "@/components/review/assignment-controls";
import {
  CandidateCard,
  SubmittedCard,
} from "@/components/review/conflict-candidates";
import { ConflictResolution } from "@/components/review/conflict-resolution";
import { ConflictVerdictForm } from "@/components/review/conflict-verdict-form";
import { SlaBadge, WaitingBadge } from "@/components/review/queue-badges";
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
import { formatDate } from "@/lib/format";
import { CONFLICTS_TAB_HREF, conflictSourceLabel } from "@/lib/reviews";

/** How many of a candidate's open conflicts the page reads to find its own queue item. */
export const CONFLICT_LOOKUP_LIMIT = 50;

/**
 * One identity conflict, full page (ADR-0022): when and where it was
 * recorded; while it is open, where it stands in the queue and who works on
 * it; what was submitted; each candidate with its identifiers and campaign
 * statuses; and the verdict form for members who may decide. Once resolved
 * it shows the verdict and, for the same customer, the merge of the other
 * candidate into the survivor, which members who may merge carry out here.
 */
export function ConflictDetail({
  conflictId,
  membershipId,
  canDecide,
  canMerge,
}: {
  conflictId: string;
  membershipId: string | null;
  canDecide: boolean;
  canMerge: boolean;
}) {
  const conflict = useQuery(
    identityConflictsGetOptions({ path: { conflict_id: conflictId } }),
  );
  const found = conflict.data?.data ?? null;
  const open = found?.status === "open";
  // The queue has no item endpoint: read a candidate's open conflicts
  // (the search matches candidate MIDs) and pick this one.
  const lookup = found?.candidate_mids.at(0) ?? "";
  const queue = useQuery({
    ...reviewsQueueConflictsOptions({
      query: { q: lookup, limit: CONFLICT_LOOKUP_LIMIT },
    }),
    enabled: open && lookup !== "",
  });
  const item =
    queue.data?.data?.items.find((i) => i.conflict.id === conflictId) ?? null;

  // After a 409 `conflict_already_resolved`: someone else's verdict came
  // first. The conflict, read again, shows it; its queue item is gone.
  const reload = () => {
    void conflict.refetch();
  };

  if (conflict.isPending) {
    return <Skeleton className="h-40 w-full" />;
  }
  if (conflict.isError || !found) {
    return (
      <p className="text-sm text-destructive">
        {problemMessage(conflict.error, "Identity conflict not found")}
      </p>
    );
  }

  let verdict: ReactNode;
  if (!open) {
    verdict = <ConflictResolution conflict={found} canMerge={canMerge} />;
  } else if (canDecide) {
    verdict = <ConflictVerdictForm conflict={found} onReload={reload} />;
  } else {
    verdict = (
      <p className="text-sm text-muted-foreground">
        Owners, admins and reviewers record verdicts.
      </p>
    );
  }

  return (
    <div className="space-y-6" data-testid="conflict-item">
      <PageHeader
        crumbs={[{ href: CONFLICTS_TAB_HREF, label: "Review" }]}
        title={
          <span className="flex flex-wrap items-center gap-3">
            <span data-testid="conflict-title">Identity conflict</span>
            <ConflictStatusBadge status={found.status} />
          </span>
        }
        description={`Recorded ${formatDate(found.created_at)} from ${conflictSourceLabel(found.source)}`}
      />

      {open && item ? (
        <QueueStanding
          item={item}
          membershipId={membershipId}
          canDecide={canDecide}
        />
      ) : null}

      <div className="grid gap-6 lg:grid-cols-2">
        <SubmittedCard submitted={found.submitted} />
        <Card data-testid="conflict-verdict-card">
          <CardHeader>
            <CardTitle>Verdict</CardTitle>
            <CardDescription>{verdictDescription(found)}</CardDescription>
          </CardHeader>
          <CardContent>{verdict}</CardContent>
        </Card>
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        {found.candidates.map((candidate) => (
          <CandidateCard
            key={candidate.id}
            candidate={candidate}
            survivor={candidate.mid === found.survivor_mid}
          />
        ))}
      </div>
    </div>
  );
}

/** What the verdict card says above the form, or above the recorded verdict. */
function verdictDescription(conflict: ConflictOut): string {
  return conflict.status === "open"
    ? "Are the candidates one customer? Your verdict takes the conflict out of the queue."
    : "Resolved. A same-customer verdict is followed by a merge into its survivor.";
}

/** Open or resolved, in the brand tokens: the decision colours belong to decision pills. */
function ConflictStatusBadge({ status }: { status: string }) {
  return status === "open" ? (
    <Badge variant="outline" data-testid="conflict-status" data-status={status}>
      Open
    </Badge>
  ) : (
    <Badge
      className="bg-brand-mist text-brand-navy"
      data-testid="conflict-status"
      data-status={status}
    >
      Resolved
    </Badge>
  );
}

/** An open conflict's place in the queue: how long it waited, its SLA and its assignee. */
function QueueStanding({
  item,
  membershipId,
  canDecide,
}: {
  item: ConflictQueueItemOut;
  membershipId: string | null;
  canDecide: boolean;
}) {
  const now = Date.now();
  return (
    <div
      className="flex flex-wrap items-center gap-x-6 gap-y-2 rounded-lg border bg-muted/40 px-4 py-3 text-sm"
      data-testid="conflict-queue-status"
    >
      <span className="flex items-center gap-2">
        <span className="text-muted-foreground">Waiting</span>
        <WaitingBadge enteredAt={item.entered_at} now={now} />
      </span>
      <span className="flex items-center gap-2">
        <span className="text-muted-foreground">SLA</span>
        <SlaBadge item={item} now={now} />
      </span>
      <AssignmentControls
        conflictId={item.conflict.id}
        assignment={item.assignment}
        membershipId={membershipId}
        canDecide={canDecide}
      />
    </div>
  );
}

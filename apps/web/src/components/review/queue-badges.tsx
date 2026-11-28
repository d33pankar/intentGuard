import type { AssessmentBriefOut, QueueItemOut } from "@intentguard/api-client";
import { Badge } from "@/components/ui/badge";
import { formatDate } from "@/lib/format";
import { guardName, slaStanding, waitingTime } from "@/lib/reviews";

/*
 * How a queue item reads at a glance: how long it has waited, where it
 * stands against the review SLA, and what the model said. Drawn in the
 * brand tokens; the decision colours belong to decision pills only.
 */

/** How long an item has waited since it entered the queue. */
export function WaitingBadge({
  enteredAt,
  now,
}: {
  enteredAt: string;
  now: number;
}) {
  return (
    <Badge
      variant="outline"
      title={`In the queue since ${formatDate(enteredAt)}`}
      data-testid="waiting-badge"
    >
      {waitingTime(enteredAt, now)}
    </Badge>
  );
}

const SLA_CLASSES = {
  due: "bg-brand-mist text-brand-navy",
  overdue: "bg-brand-navy text-white",
} as const;

/** Due in so long, overdue, or no SLA when the organization keeps none. */
export function SlaBadge({
  item,
  now,
}: {
  item: Pick<QueueItemOut, "due_at" | "overdue">;
  now: number;
}) {
  const standing = slaStanding(item, now);
  if (standing.state === "none") {
    return (
      <span
        className="text-xs text-muted-foreground"
        data-testid="sla-badge"
        data-state="none"
      >
        No SLA
      </span>
    );
  }
  return (
    <Badge
      className={SLA_CLASSES[standing.state]}
      title={`Due ${formatDate(item.due_at)}`}
      data-testid="sla-badge"
      data-state={standing.state}
    >
      {standing.text}
    </Badge>
  );
}

/** The model's label and score, and the guard that held the decision back, if one did. */
export function ModelVerdict({
  assessment,
}: {
  assessment: AssessmentBriefOut | null;
}) {
  if (!assessment) {
    return <span className="text-muted-foreground">—</span>;
  }
  const guard = guardName(assessment.guard);
  return (
    <span className="flex flex-wrap items-center gap-1.5">
      <Badge variant="secondary">{assessment.label}</Badge>
      <span className="tabular-nums">{assessment.score.toFixed(2)}</span>
      {guard ? (
        <span className="text-xs text-muted-foreground">{guard}</span>
      ) : null}
    </span>
  );
}

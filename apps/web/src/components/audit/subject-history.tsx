"use client";

import { auditEventsListOptions } from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import { ChangeSummary } from "@/components/audit/change-summary";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import { actorName, type SubjectType } from "@/lib/audit";
import { formatDate } from "@/lib/format";

/** How many of the subject's events the card shows, newest first. */
export const RECENT_EVENTS = 10;

/**
 * A detail page's latest audit events: what was done to this product,
 * campaign or customer, by whom and when. Render it only for members who
 * hold `audit.view`; the API refuses everyone else.
 */
export function SubjectHistory({
  subjectType,
  subjectId,
}: {
  subjectType: SubjectType;
  subjectId: string;
}) {
  const history = useQuery(
    auditEventsListOptions({
      query: {
        subject_type: subjectType,
        subject_id: subjectId,
        limit: RECENT_EVENTS,
      },
    }),
  );
  const events = history.data?.data?.items ?? [];

  return (
    <Card>
      <CardHeader>
        <CardTitle>History</CardTitle>
        <CardDescription>
          The latest changes from the audit log, newest first.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {history.isPending ? <Skeleton className="h-16 w-full" /> : null}
        {history.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(history.error)}
          </p>
        ) : null}
        {history.isSuccess && events.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No changes recorded yet.
          </p>
        ) : null}
        {events.length > 0 ? (
          <ol className="divide-y text-sm" data-testid="subject-history">
            {events.map((e) => (
              <li
                key={e.id}
                className="grid gap-1 py-2 sm:grid-cols-[11rem_1fr_auto] sm:gap-4"
              >
                <span className="font-mono text-xs">{e.action}</span>
                <ChangeSummary changes={e.changes} />
                <span className="text-xs text-muted-foreground">
                  {actorName(e)} ·{" "}
                  <time dateTime={e.created_at}>
                    {formatDate(e.created_at)}
                  </time>
                </span>
              </li>
            ))}
          </ol>
        ) : null}
      </CardContent>
    </Card>
  );
}

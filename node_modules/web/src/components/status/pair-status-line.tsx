"use client";

import { customerStatusListOptions } from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import { StatusPill } from "@/components/status/status-pill";
import { problemMessage } from "@/lib/api/errors";
import { formatDate } from "@/lib/format";
import { attemptsSentence } from "@/lib/status";

/**
 * A customer-campaign pair's status in one line (ADR-0021): the status its
 * history gives, the attempts and how many connected, and when the customer
 * was last reached. The MID covers the customer's merge group. A pair with
 * neither an attempt nor a communication has no status, and no line.
 */
export function PairStatusLine({
  customerMid,
  campaignId,
}: {
  customerMid: string;
  campaignId: string;
}) {
  const statuses = useQuery(
    customerStatusListOptions({
      query: { customer: customerMid, campaign_id: campaignId },
    }),
  );
  if (statuses.isError) {
    return (
      <p className="text-sm text-destructive">
        {problemMessage(statuses.error)}
      </p>
    );
  }
  const row = statuses.data?.data?.items.at(0);
  if (!row) {
    return null;
  }
  return (
    <div
      className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm"
      data-testid="pair-status"
    >
      <span className="flex items-center gap-2">
        <span className="text-muted-foreground">Campaign status</span>
        <StatusPill status={row.status} />
      </span>
      <span data-testid="pair-status-attempts">{attemptsSentence(row)}</span>
      {row.last_contacted_at ? (
        <span className="flex items-center gap-2">
          <span className="text-muted-foreground">Last contacted</span>
          <time
            dateTime={row.last_contacted_at}
            data-testid="pair-status-last-contacted"
          >
            {formatDate(row.last_contacted_at)}
          </time>
        </span>
      ) : null}
    </div>
  );
}

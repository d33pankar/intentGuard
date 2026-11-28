"use client";

import { customerStatusListOptions } from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import { StatusTable } from "@/components/status/status-table";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";

/** How many of the customer's campaigns the card lists, most recently active first. */
export const CAMPAIGN_STATUS_LIMIT = 50;

/**
 * Where a customer stands in each campaign that has tried or scored them
 * (ADR-0021), over the customer's merge group: the status the pair's history
 * gives, its attempts, when the customer was last reached and the current
 * decision.
 */
export function CampaignStatus({ mid }: { mid: string }) {
  const statuses = useQuery(
    customerStatusListOptions({
      query: { customer: mid, limit: CAMPAIGN_STATUS_LIMIT },
    }),
  );
  const rows = statuses.data?.data?.items ?? [];
  const moreExist = Boolean(statuses.data?.data?.next_cursor);

  return (
    <Card data-testid="campaign-status">
      <CardHeader>
        <CardTitle>Campaign status</CardTitle>
        <CardDescription>
          Where this customer stands in each campaign, from its attempts, calls
          and decisions.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {statuses.isPending ? <Skeleton className="h-16 w-full" /> : null}
        {statuses.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(statuses.error)}
          </p>
        ) : null}
        {statuses.isSuccess && rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No campaign history yet.
          </p>
        ) : null}
        {rows.length > 0 ? (
          <StatusTable
            rows={rows}
            showCustomer={false}
            testId="campaign-status-table"
          />
        ) : null}
        {moreExist ? (
          <p className="mt-2 text-xs text-muted-foreground">
            Only the {CAMPAIGN_STATUS_LIMIT} most recently active campaigns are
            shown.
          </p>
        ) : null}
      </CardContent>
    </Card>
  );
}

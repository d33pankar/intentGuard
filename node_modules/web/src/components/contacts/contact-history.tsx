"use client";

import {
  type CampaignContactMetricsOut,
  type ContactAttemptOut,
  contactAttemptsListOptions,
  contactAttemptsSummaryOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import { OutcomeBadge } from "@/components/contacts/outcome-badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { problemMessage } from "@/lib/api/errors";
import { attemptsBreakdown, channelLabel } from "@/lib/contacts";
import { campaignLabel, formatDate } from "@/lib/format";

/** How many of the customer's attempts the card lists, newest first. */
export const RECENT_ATTEMPTS = 10;

/** A moment, readable by machines in `dateTime`; a dash when there was none. */
function Moment({ value, testId }: { value: string | null; testId: string }) {
  if (!value) {
    return (
      <span className="text-muted-foreground" data-testid={testId}>
        —
      </span>
    );
  }
  return (
    <time dateTime={value} data-testid={testId}>
      {formatDate(value)}
    </time>
  );
}

/** Per campaign: the attempts, when the customer was first and last reached, and the latest try. */
function CampaignMetrics({
  campaigns,
}: {
  campaigns: CampaignContactMetricsOut[];
}) {
  return (
    <Table data-testid="contact-summary">
      <TableHeader>
        <TableRow>
          <TableHead>Product · campaign</TableHead>
          <TableHead>Attempts</TableHead>
          <TableHead>First contacted</TableHead>
          <TableHead>Last contacted</TableHead>
          <TableHead>Last attempt</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {campaigns.map((m) => (
          <TableRow key={m.campaign.id}>
            <TableCell className="whitespace-normal">
              {campaignLabel(m.campaign)}
            </TableCell>
            <TableCell>
              <span className="flex flex-col">
                <span
                  className="font-medium tabular-nums"
                  data-testid="attempts-total"
                >
                  {m.attempts_total}
                </span>
                <span
                  className="text-xs text-muted-foreground"
                  data-testid="attempts-breakdown"
                >
                  {attemptsBreakdown(m)}
                </span>
              </span>
            </TableCell>
            <TableCell>
              <Moment value={m.first_contacted_at} testId="first-contacted" />
            </TableCell>
            <TableCell>
              <Moment value={m.last_contacted_at} testId="last-contacted" />
            </TableCell>
            <TableCell>
              <span
                className="flex flex-wrap items-center gap-2"
                data-testid="last-attempt"
              >
                <Moment value={m.last_attempt_at} testId="last-attempt-at" />
                {m.last_outcome ? (
                  <OutcomeBadge outcome={m.last_outcome} />
                ) : null}
              </span>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/**
 * The latest attempts, newest first. An attempt made to another customer of
 * the merge group names that customer's MID.
 */
function RecentAttempts({
  attempts,
  mid,
  olderExist,
}: {
  attempts: ContactAttemptOut[];
  mid: string;
  olderExist: boolean;
}) {
  return (
    <div>
      <p className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">
        Recent attempts
      </p>
      <ol className="divide-y text-sm" data-testid="recent-attempts">
        {attempts.map((a) => (
          <li
            key={a.id}
            className="grid gap-1 py-2 sm:grid-cols-[11rem_1fr_auto_auto] sm:items-center sm:gap-4"
          >
            <time
              className="text-xs text-muted-foreground"
              dateTime={a.occurred_at}
            >
              {formatDate(a.occurred_at)}
            </time>
            <span>
              {campaignLabel(a.campaign)}
              {a.customer.mid !== mid ? (
                <span className="ml-2 font-mono text-xs text-muted-foreground">
                  {a.customer.mid}
                </span>
              ) : null}
            </span>
            <span className="text-muted-foreground">
              {channelLabel(a.channel)}
            </span>
            <OutcomeBadge outcome={a.outcome} />
          </li>
        ))}
      </ol>
      {olderExist ? (
        <p className="mt-2 text-xs text-muted-foreground">
          Only the latest {RECENT_ATTEMPTS} attempts are shown; the contacts
          page lists every one.
        </p>
      ) : null}
    </div>
  );
}

/**
 * A customer's contact history, over the customer's merge group: per
 * campaign, how many attempts were made and how many reached the customer,
 * when they were first and last contacted and how the latest attempt went;
 * then the latest attempts themselves. Only a connected attempt counts as
 * contact.
 */
export function ContactHistory({ mid }: { mid: string }) {
  const summary = useQuery(
    contactAttemptsSummaryOptions({ query: { customer: mid } }),
  );
  const recent = useQuery(
    contactAttemptsListOptions({
      query: { customer: mid, limit: RECENT_ATTEMPTS },
    }),
  );
  const campaigns = summary.data?.data?.campaigns ?? [];
  const attempts = recent.data?.data?.items ?? [];

  return (
    <Card data-testid="contact-history">
      <CardHeader>
        <CardTitle>Contact history</CardTitle>
        <CardDescription>
          Attempts to reach this customer, per campaign. Only a connected
          attempt counts as contact; every other outcome is a failed attempt.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {summary.isPending ? <Skeleton className="h-16 w-full" /> : null}
        {summary.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(summary.error)}
          </p>
        ) : null}
        {summary.isSuccess && campaigns.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No contact attempts yet.
          </p>
        ) : null}
        {campaigns.length > 0 ? (
          <CampaignMetrics campaigns={campaigns} />
        ) : null}
        {recent.isError && !summary.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(recent.error)}
          </p>
        ) : null}
        {attempts.length > 0 ? (
          <RecentAttempts
            attempts={attempts}
            mid={mid}
            olderExist={Boolean(recent.data?.data?.next_cursor)}
          />
        ) : null}
      </CardContent>
    </Card>
  );
}

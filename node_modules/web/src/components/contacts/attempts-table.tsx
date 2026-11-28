import type { ContactAttemptOut } from "@intentguard/api-client";
import Link from "next/link";
import { OutcomeBadge } from "@/components/contacts/outcome-badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  attemptSourceLabel,
  channelLabel,
  formatAttemptDuration,
} from "@/lib/contacts";
import { campaignLabel, formatDate } from "@/lib/format";

/**
 * Contact attempts as the contacts page lists them: when, whom (by MID, which
 * opens the customer), in which campaign, how, and what came of it.
 */
export function AttemptsTable({ attempts }: { attempts: ContactAttemptOut[] }) {
  return (
    <Table data-testid="contacts-table">
      <TableHeader>
        <TableRow>
          <TableHead>When</TableHead>
          <TableHead>Customer</TableHead>
          <TableHead>Product · campaign</TableHead>
          <TableHead>Channel</TableHead>
          <TableHead>Outcome</TableHead>
          <TableHead>Duration</TableHead>
          <TableHead>Agent</TableHead>
          <TableHead>Source</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {attempts.map((a) => (
          <TableRow key={a.id}>
            <TableCell>
              <time dateTime={a.occurred_at}>{formatDate(a.occurred_at)}</time>
            </TableCell>
            <TableCell>
              <span className="flex flex-col">
                <span className="font-medium">
                  {a.customer.full_name || "—"}
                </span>
                <Link
                  className="font-mono text-xs text-muted-foreground hover:underline"
                  href={`/customers/${a.customer.mid}`}
                >
                  {a.customer.mid}
                </Link>
              </span>
            </TableCell>
            <TableCell>{campaignLabel(a.campaign)}</TableCell>
            <TableCell>{channelLabel(a.channel)}</TableCell>
            <TableCell>
              <OutcomeBadge outcome={a.outcome} />
            </TableCell>
            <TableCell className="tabular-nums">
              {formatAttemptDuration(a.duration_seconds)}
            </TableCell>
            <TableCell className="font-mono text-xs">
              {a.agent_ref || "—"}
            </TableCell>
            <TableCell className="text-muted-foreground">
              {attemptSourceLabel(a.source)}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

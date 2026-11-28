import type { CustomerStatusOut } from "@intentguard/api-client";
import Link from "next/link";
import { WaitingLine } from "@/components/communications/waiting-line";
import { StatusPill } from "@/components/status/status-pill";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { attemptsBreakdown } from "@/lib/contacts";
import { campaignLabel, formatDate } from "@/lib/format";
import { queueItemHref } from "@/lib/reviews";
import { attemptsRatio, currentDecisionLabel } from "@/lib/status";

/** A moment, readable by machines in `dateTime`; a dash when there was none. */
function Moment({ value }: { value: string | null }) {
  if (!value) {
    return <span className="text-muted-foreground">—</span>;
  }
  return <time dateTime={value}>{formatDate(value)}</time>;
}

/** The pair's current decision, which opens on its review page; a dash when it has none. */
function LastDecision({ row }: { row: CustomerStatusOut }) {
  if (row.decision_id === null) {
    return <span className="text-muted-foreground">—</span>;
  }
  return (
    <Link
      className="hover:underline"
      data-testid="status-decision-link"
      href={queueItemHref(row.decision_id, null)}
    >
      {currentDecisionLabel(row)}
    </Link>
  );
}

/**
 * Customer-campaign pairs (ADR-0021): whom (by MID, which opens the
 * customer), which campaign, the status the pair's history gives, its
 * attempts as successful / failed (the header says so; hovered, a cell says
 * it in words), when the customer was last reached, and the current
 * decision. A customer's own page leaves the customer out. A pair whose
 * newest window waits for more channels (slice 4.8) says until when under
 * its status: the decision column still shows the older version meanwhile.
 */
export function StatusTable({
  rows,
  showCustomer = true,
  testId = "status-table",
}: {
  rows: CustomerStatusOut[];
  showCustomer?: boolean;
  testId?: string;
}) {
  return (
    <Table data-testid={testId}>
      <TableHeader>
        <TableRow>
          {showCustomer ? <TableHead>Customer</TableHead> : null}
          <TableHead>Product · campaign</TableHead>
          <TableHead>Status</TableHead>
          <TableHead>
            Attempts{" "}
            <span className="font-normal text-muted-foreground">
              (successful / failed)
            </span>
          </TableHead>
          <TableHead>Last contacted</TableHead>
          <TableHead>Last decision</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((row) => (
          <TableRow key={row.id}>
            {showCustomer ? (
              <TableCell>
                <span className="flex flex-col">
                  <span className="font-medium">
                    {row.customer.full_name || "—"}
                  </span>
                  <Link
                    className="font-mono text-xs text-muted-foreground hover:underline"
                    href={`/customers/${row.customer.mid}`}
                  >
                    {row.customer.mid}
                  </Link>
                </span>
              </TableCell>
            ) : null}
            <TableCell className="whitespace-normal">
              {campaignLabel(row.campaign)}
            </TableCell>
            <TableCell className="whitespace-normal">
              <StatusPill status={row.status} />
              {row.waiting.map((window) => (
                <WaitingLine
                  key={window.window_id}
                  window={window}
                  compact
                  className="mt-1 max-w-64"
                />
              ))}
            </TableCell>
            <TableCell className="tabular-nums">
              <span title={attemptsBreakdown(row)}>{attemptsRatio(row)}</span>
            </TableCell>
            <TableCell>
              <Moment value={row.last_contacted_at} />
            </TableCell>
            <TableCell>
              <LastDecision row={row} />
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

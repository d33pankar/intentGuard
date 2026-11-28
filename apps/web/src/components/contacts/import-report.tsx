import type { ContactImportOut, RowResultOut } from "@intentguard/api-client";
import { ConflictLink } from "@/components/review/conflict-link";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { problemLine, rowStatusLabel } from "@/lib/contacts";
import { cn } from "@/lib/utils";

/** The report's counts, each with the words it is shown under. */
const COUNTS = [
  { key: "total", label: "Total" },
  { key: "created", label: "Created" },
  { key: "duplicates", label: "Duplicates" },
  { key: "event_conflicts", label: "Event conflicts" },
  { key: "identity_conflicts", label: "Identity conflicts" },
  { key: "rejected", label: "Rejected" },
] as const satisfies readonly { key: keyof ContactImportOut; label: string }[];

/**
 * How a row's status reads, in the brand tokens (the decision colours belong
 * to decision pills): a created row in mist, a duplicate outlined, and a row
 * that was kept out, which needs attention, in navy.
 */
function statusClasses(status: string): string {
  switch (status) {
    case "created":
      return "border-transparent bg-brand-mist text-brand-navy";
    case "duplicate":
      return "text-muted-foreground";
    default:
      return "border-transparent bg-brand-navy text-white";
  }
}

/**
 * Why a row was kept out: a problem per line ("field: message"), and the
 * identity conflict a record was recorded as, which links to its page on the
 * review queue (ADR-0022). A file's report lists no created or duplicate
 * rows, the only ones that name their customer.
 */
function RowDetails({ result }: { result: RowResultOut }) {
  const { problems, conflict_id } = result;
  if (problems.length === 0 && !conflict_id) {
    return <span className="text-muted-foreground">—</span>;
  }
  return (
    <div className="space-y-1">
      {problems.length > 0 ? (
        <ul className="space-y-0.5" data-testid="row-problems">
          {problems.map((p) => (
            <li key={`${p.field}:${p.message}`}>{problemLine(p)}</li>
          ))}
        </ul>
      ) : null}
      {conflict_id ? (
        <p data-testid="row-conflict">
          <ConflictLink conflictId={conflict_id} />
        </p>
      ) : null}
    </div>
  );
}

function ResultsTable({ results }: { results: RowResultOut[] }) {
  return (
    <Table data-testid="import-results">
      <TableHeader>
        <TableRow>
          <TableHead>Row</TableHead>
          <TableHead>Event id</TableHead>
          <TableHead>Status</TableHead>
          <TableHead>Details</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {results.map((r) => (
          <TableRow key={r.row}>
            <TableCell className="align-top tabular-nums">{r.row}</TableCell>
            <TableCell className="align-top font-mono text-xs">
              {r.event_id || "—"}
            </TableCell>
            <TableCell className="align-top">
              <Badge
                variant="outline"
                className={statusClasses(r.status)}
                data-testid="row-status"
                data-status={r.status}
              >
                {rowStatusLabel(r.status)}
              </Badge>
            </TableCell>
            <TableCell className="align-top whitespace-normal">
              <RowDetails result={r} />
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/**
 * What an import came to. Every row is counted: created; a duplicate (a
 * known event id, which changes nothing); an event conflict (a known event
 * id stating other facts, nothing written); an identity conflict (a phone
 * and an email of different customers, recorded for review); or rejected.
 * A file's report lists only the rows that were neither created nor
 * duplicates, the first thousand of them.
 */
export function ImportReport({ report }: { report: ContactImportOut }) {
  return (
    <Card data-testid="import-report">
      <CardHeader>
        <CardTitle>Import report</CardTitle>
        <CardDescription>
          Every row is counted. Rows created or already recorded are not listed;
          each other row is, with what kept it out.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
          {COUNTS.map((count) => (
            <div
              key={count.key}
              className="rounded-lg border bg-card px-4 py-3"
            >
              <dt className="text-xs text-muted-foreground">{count.label}</dt>
              <dd
                className={cn(
                  "text-2xl font-semibold tabular-nums",
                  // A count of nothing recedes, so the rows that need a look stand out.
                  count.key !== "total" &&
                    report[count.key] === 0 &&
                    "text-muted-foreground",
                )}
                data-testid={`import-count-${count.key}`}
              >
                {report[count.key]}
              </dd>
            </div>
          ))}
        </dl>
        {report.results.length > 0 ? (
          <ResultsTable results={report.results} />
        ) : (
          <p className="text-sm text-muted-foreground">
            No row needs attention.
          </p>
        )}
        {report.results_truncated ? (
          <p
            className="text-xs text-muted-foreground"
            data-testid="results-truncated"
          >
            Only the first {report.results.length.toLocaleString("en")} rows
            that need attention are listed; the counts cover every row.
          </p>
        ) : null}
      </CardContent>
    </Card>
  );
}

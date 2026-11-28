import type {
  AgreementOut,
  ConfusionOut,
  PairKappaOut,
} from "@intentguard/api-client";
import { useId } from "react";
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
import { counted } from "@/lib/batches";
import { formatCoefficient, formatShare } from "@/lib/datasets/figures";
import { annotationLabelName } from "@/lib/datasets/vocabulary";
import { cn } from "@/lib/utils";

/**
 * How often a task's two readings of an item agree (ADR-0029), over its
 * items read twice: raw agreement, Cohen's kappa for each pair of
 * annotators over the items both read, Krippendorff's alpha, and the
 * confusion of the first reading's label against the second's. Each figure
 * carries its n, the items it is computed over, and a figure the API leaves
 * null (no items yet, or nothing to tell agreement from chance) reads "not
 * defined".
 */
export function AgreementCard({ agreement }: { agreement: AgreementOut }) {
  return (
    <Card data-testid="agreement-card">
      <CardHeader>
        <CardTitle>Agreement</CardTitle>
        <CardDescription>
          Over the {counted(agreement.items, "item", "items")} read twice, by{" "}
          {counted(agreement.annotators, "annotator", "annotators")}. Disputed
          and adjudicated items count as the two readings left them.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        <dl className="grid gap-4 sm:grid-cols-2">
          <Figure
            name="Raw agreement"
            testId="agreement-raw"
            value={formatShare(agreement.raw.value)}
            defined={agreement.raw.value !== null}
            n={agreement.raw.n}
            hint="The share of items whose two labels are the same."
          />
          <Figure
            name="Krippendorff's alpha"
            testId="agreement-alpha"
            value={formatCoefficient(agreement.alpha.value)}
            defined={agreement.alpha.value !== null}
            n={agreement.alpha.n}
            hint="For nominal labels: 1 is full agreement, 0 what chance would give."
          />
        </dl>
        <KappaTable pairs={agreement.kappa} />
        <ConfusionTable confusion={agreement.confusion} />
      </CardContent>
    </Card>
  );
}

function Figure({
  name,
  value,
  defined,
  n,
  hint,
  testId,
}: {
  name: string;
  value: string;
  defined: boolean;
  n: number;
  hint: string;
  testId: string;
}) {
  return (
    <div className="rounded-lg border px-4 py-3" data-testid={testId}>
      <dt className="text-xs text-muted-foreground">{name}</dt>
      <dd className="mt-1 flex flex-wrap items-baseline gap-x-2">
        <span
          className={cn(
            "tabular-nums",
            defined
              ? "text-2xl font-semibold text-brand-navy"
              : "text-base text-muted-foreground",
          )}
          data-testid={`${testId}-value`}
        >
          {value}
        </span>
        <span
          className="text-xs text-muted-foreground tabular-nums"
          data-testid={`${testId}-n`}
        >
          n = {n.toLocaleString("en")}
        </span>
      </dd>
      <dd className="mt-1 text-xs text-muted-foreground">{hint}</dd>
    </div>
  );
}

/** Cohen's kappa for each pair of annotators, over the items both read. */
function KappaTable({ pairs }: { pairs: PairKappaOut[] }) {
  const heading = useId();
  return (
    <section className="space-y-2" aria-labelledby={heading}>
      <h3 id={heading} className="text-sm font-medium">
        Cohen&apos;s kappa, by pair of annotators
      </h3>
      {pairs.length === 0 ? (
        <p className="text-sm text-muted-foreground" data-testid="kappa-none">
          No two annotators have read an item in common yet.
        </p>
      ) : (
        <Table data-testid="kappa-table">
          <TableHeader>
            <TableRow>
              <TableHead>Annotators</TableHead>
              <TableHead className="text-right">Kappa</TableHead>
              <TableHead className="text-right">n</TableHead>
              <TableHead className="text-right">Observed</TableHead>
              <TableHead className="text-right">By chance</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {pairs.map((pair) => (
              <TableRow
                key={`${pair.annotator_a}:${pair.annotator_b}`}
                data-testid="kappa-row"
              >
                <TableCell className="whitespace-normal">
                  {pair.annotator_a_display} · {pair.annotator_b_display}
                </TableCell>
                <TableCell
                  className={cn(
                    "text-right tabular-nums",
                    pair.value === null && "text-muted-foreground",
                  )}
                  data-testid="kappa-value"
                >
                  {formatCoefficient(pair.value)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {pair.n.toLocaleString("en")}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatShare(pair.observed)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatShare(pair.expected)}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </section>
  );
}

/** The first reading's label (rows) against the second's (columns); agreement on the diagonal. */
function ConfusionTable({ confusion }: { confusion: ConfusionOut }) {
  const heading = useId();
  return (
    <section className="space-y-2" aria-labelledby={heading}>
      <h3 id={heading} className="text-sm font-medium">
        Confusion of labels
      </h3>
      <p
        className="text-xs text-muted-foreground"
        data-testid="confusion-caption"
      >
        Rows: the first reading&apos;s label; columns: the second&apos;s. n ={" "}
        {confusion.n.toLocaleString("en")}
      </p>
      <Table data-testid="confusion-table">
        <TableHeader>
          <TableRow>
            <TableHead>
              <span className="sr-only">First reading</span>
            </TableHead>
            {confusion.labels.map((label) => (
              <TableHead key={label} scope="col" className="text-right">
                {annotationLabelName(label)}
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {confusion.labels.map((row, i) => (
            <TableRow key={row}>
              <TableHead scope="row">{annotationLabelName(row)}</TableHead>
              {confusion.labels.map((column, j) => {
                const count = confusion.matrix[i]?.[j] ?? 0;
                return (
                  <TableCell
                    key={column}
                    className={cn(
                      "text-right tabular-nums",
                      i === j && "bg-brand-mist/60 font-medium",
                      count === 0 && "text-muted-foreground",
                    )}
                    data-testid={`confusion-${row}-${column}`}
                  >
                    {count.toLocaleString("en")}
                  </TableCell>
                );
              })}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </section>
  );
}

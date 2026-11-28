"use client";

import {
  experimentsHypothesesOptions,
  type HypothesisAnalysisOut,
  type HypothesisOut,
  type HypothesisResultOut,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { ProvisionalBadge } from "@/components/experiments/run-badges";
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
import { counted } from "@/lib/batches";
import {
  analysisName,
  resultFigure,
  runLinkLabel,
  tallyText,
  totalsText,
  verdictLabel,
  verdictTotals,
} from "@/lib/experiments/hypotheses";
import { runHref } from "@/lib/experiments/routes";
import { cn } from "@/lib/utils";

/*
 * Each hypothesis' verdicts, figures and runs (slice 4.12), above the runs they
 * come from. Verdicts are drawn in the neutral Palette 2 tones: the decision
 * colours (emerald, red, amber) belong to decision pills. A supported verdict
 * stands out in navy, an inconclusive one rests in mist, a not-supported one is
 * outlined, and a mixed analysis is outlined in sky.
 */

const PILL =
  "inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset";

const VERDICT_TONES: Readonly<Record<string, string>> = {
  supported: "bg-brand-navy text-white ring-brand-navy",
  inconclusive: "bg-brand-mist text-brand-navy ring-brand-sky/30",
  "not supported": "bg-background text-brand-navy ring-brand-navy",
  mixed: "bg-background text-brand-blue ring-brand-sky/50",
};

function VerdictPill({
  verdict,
  provisional,
}: {
  verdict: string;
  provisional: boolean;
}) {
  return (
    <span
      data-testid="hypothesis-verdict"
      data-verdict={verdict}
      className={cn(
        PILL,
        Object.hasOwn(VERDICT_TONES, verdict)
          ? VERDICT_TONES[verdict]
          : "bg-background text-muted-foreground ring-border",
      )}
    >
      {verdictLabel(verdict)}
      {provisional ? " (provisional)" : ""}
    </span>
  );
}

function ResultRow({
  result,
  provisional,
}: {
  result: HypothesisResultOut;
  provisional: boolean;
}) {
  return (
    <TableRow data-testid="hypothesis-result" data-key={result.key}>
      <TableCell className="align-top font-medium">{result.label}</TableCell>
      <TableCell className="align-top">
        <VerdictPill verdict={result.verdict} provisional={provisional} />
      </TableCell>
      <TableCell className="align-top tabular-nums">
        <span data-testid="hypothesis-figure">{resultFigure(result)}</span>
      </TableCell>
      <TableCell className="align-top tabular-nums">{result.n}</TableCell>
      <TableCell className="align-top">
        <ul className="flex flex-col gap-1 text-xs">
          {result.runs.map((run) => (
            <li key={`${run.id}-${run.purpose}`}>
              <Link className="hover:underline" href={runHref(run.id)}>
                {runLinkLabel(run)}
                <span className="sr-only"> run {run.id}</span>
              </Link>
            </li>
          ))}
        </ul>
      </TableCell>
    </TableRow>
  );
}

function AnalysisBlock({ analysis }: { analysis: HypothesisAnalysisOut }) {
  return (
    <div
      className="space-y-2"
      data-testid="hypothesis-analysis"
      data-dataset={analysis.dataset}
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-sm">{analysisName(analysis)}</span>
        {analysis.provisional ? <ProvisionalBadge /> : null}
        <VerdictPill
          verdict={analysis.verdict}
          provisional={analysis.provisional}
        />
        <span className="text-xs text-muted-foreground">
          {tallyText(analysis)}
        </span>
      </div>
      <details className="rounded-md border">
        <summary className="cursor-pointer px-3 py-2 text-sm">
          {counted(analysis.results.length, "result", "results")}, each with its
          95% interval
        </summary>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Comparison</TableHead>
              <TableHead>Verdict</TableHead>
              <TableHead>Difference [95% interval]</TableHead>
              <TableHead>n</TableHead>
              <TableHead>Runs</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {analysis.results.map((result) => (
              <ResultRow
                key={result.key}
                result={result}
                provisional={analysis.provisional}
              />
            ))}
          </TableBody>
        </Table>
      </details>
    </div>
  );
}

function HypothesisSection({ hypothesis }: { hypothesis: HypothesisOut }) {
  return (
    <section
      className="space-y-3"
      data-testid="hypothesis"
      data-hypothesis={hypothesis.id}
    >
      <div>
        <h3 className="text-sm font-medium">
          <span className="font-mono">{hypothesis.id}</span> {hypothesis.title}
        </h3>
        <p className="text-sm text-muted-foreground">{hypothesis.question}</p>
        <p className="text-xs text-muted-foreground">
          Primary figure: {hypothesis.metric}. Protocol:{" "}
          <span className="font-mono">{hypothesis.protocol}</span>
        </p>
      </div>
      {hypothesis.analyses.map((analysis) => (
        <AnalysisBlock
          key={`${analysis.dataset}-${analysis.dataset_version}`}
          analysis={analysis}
        />
      ))}
    </section>
  );
}

/**
 * H1, H2 and H3 as their protocols read them: per dataset version the verdict,
 * the primary figure with its interval and `n`, and the runs behind it. The
 * summaries are the project's, the same for every organization, and a verdict
 * on a provisional dataset version says so.
 */
export function HypothesesPanel() {
  const hypotheses = useQuery(experimentsHypothesesOptions());
  const items = hypotheses.data?.data?.items ?? [];
  return (
    <Card data-testid="hypotheses-card">
      <CardHeader>
        <CardTitle>Hypotheses</CardTitle>
        <CardDescription>
          The verdicts the protocols read from the runs below, each with its
          primary figure and 95% interval. A verdict on a provisional dataset
          version stands on model-written data and says so.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        {hypotheses.isPending ? <Skeleton className="h-24 w-full" /> : null}
        {hypotheses.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(hypotheses.error)}
          </p>
        ) : null}
        {hypotheses.isSuccess && items.length === 0 ? (
          <p
            className="text-sm text-muted-foreground"
            data-testid="hypotheses-empty"
          >
            No hypothesis summary is committed.
          </p>
        ) : null}
        {items.length > 0 ? (
          <p
            className="text-sm text-muted-foreground"
            data-testid="hypotheses-totals"
          >
            {totalsText(verdictTotals(items))}
          </p>
        ) : null}
        {items.map((hypothesis) => (
          <HypothesisSection key={hypothesis.id} hypothesis={hypothesis} />
        ))}
      </CardContent>
    </Card>
  );
}

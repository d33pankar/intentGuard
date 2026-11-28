"use client";

import {
  type AssessmentOut,
  type ShadowAssessmentOut,
  shadowAssessmentsListOptions,
  shadowRulesListOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { Fragment } from "react";
import { LlmEvidenceView } from "@/components/communications/llm-evidence";
import { Badge } from "@/components/ui/badge";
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
import { formatDate } from "@/lib/format";
import { modelHref, modelName } from "@/lib/models";
import { guardName } from "@/lib/reviews";
import {
  expectedShadows,
  formatScore,
  labelName,
  shadowEmptyText,
} from "@/lib/shadow";

/** How often the card reads the shadow rows again while it waits for them. */
export const SHADOW_POLL_MS = 2000;

/** A shadow row beside the assessment that decided: the same label, another, or an earlier one's. */
function besideText(
  row: Pick<ShadowAssessmentOut, "primary_id" | "label">,
  primary: Pick<AssessmentOut, "id" | "label"> | null,
): string {
  if (!primary || row.primary_id !== primary.id) {
    return "Beside an earlier assessment";
  }
  return row.label === primary.label
    ? "Same label"
    : `Differs: the deciding model said ${labelName(primary.label)}`;
}

/** The score the row's label was read from, with its kind: "0.62 raw", "0.81 calibrated". */
function scoreReadText(row: ShadowAssessmentOut): string {
  const kind = row.score_kind === "calibrated" ? "calibrated" : "raw";
  return `${formatScore(row.score_used)} ${kind}`;
}

function ShadowRow({
  row,
  primary,
}: {
  row: ShadowAssessmentOut;
  primary: Pick<AssessmentOut, "id" | "label"> | null;
}) {
  const guard = guardName(row.guard);
  return (
    <TableRow data-testid="shadow-row">
      <TableCell>
        <Link
          className="font-mono text-xs hover:underline"
          href={modelHref(row.model_version.id)}
          data-testid="shadow-model"
        >
          {modelName(row.model_version)}
        </Link>
        {row.prompt_style ? (
          <span className="text-muted-foreground"> · {row.prompt_style}</span>
        ) : null}
      </TableCell>
      <TableCell>
        <Badge variant="outline" data-testid="shadow-label">
          {labelName(row.label)}
        </Badge>
        {guard ? (
          <span className="block text-xs text-muted-foreground">
            by the {guard} rule
          </span>
        ) : null}
      </TableCell>
      <TableCell className="tabular-nums">
        {formatScore(row.score)}
        {row.calibrated_score === null ? null : (
          <span className="block text-xs text-muted-foreground">
            calibrated {formatScore(row.calibrated_score)}
          </span>
        )}
      </TableCell>
      <TableCell className="whitespace-normal" data-testid="shadow-score-read">
        {scoreReadText(row)}
        {row.calibration_missing ? (
          <span
            className="block text-xs text-muted-foreground"
            data-testid="shadow-calibration-missing"
          >
            The policy reads calibrated scores, and this model has no
            calibration for the style: its label is read from the raw score. Had
            it decided, the call would have gone to review.
          </span>
        ) : null}
      </TableCell>
      <TableCell className="whitespace-normal" data-testid="shadow-beside">
        {besideText(row, primary)}
      </TableCell>
      <TableCell className="text-muted-foreground">
        {formatDate(row.created_at)}
      </TableCell>
    </TableRow>
  );
}

/** An LLM shadow's answer, under its row: its rationale and quotes, as plain text. */
function ShadowLlmRow({ row }: { row: ShadowAssessmentOut }) {
  const llm = row.evidence.llm;
  if (!llm) {
    return null;
  }
  return (
    <TableRow data-testid="shadow-llm-row">
      <TableCell colSpan={6} className="whitespace-normal">
        <LlmEvidenceView llm={llm} redacted={row.evidence.redacted === true} />
      </TableCell>
    </TableRow>
  );
}

/**
 * What the campaign's shadow models said about this call (ADR-0032), for
 * `research.manage`: each shadow assessment beside the one that decided,
 * with its label, its score, the score its label was read from, and a note
 * when the policy's calibrated scores found no calibration for it; an LLM
 * shadow's rationale and quotes under its row (ADR-0036). A shadow
 * assessment never decides anything, and the decision above reads none.
 *
 * Shadow models score after the decision commits, at the lowest priority.
 * The card reads the campaign's shadow rules (cached with the campaign
 * page's) to say how many may score this call: those enabled, started
 * before it was scored, and not the version and style that decided it.
 * While the page follows the call (`follow`), the rows are read again until
 * there are that many; a campaign that shadows no model costs no polling
 * (the reads share the caller's rate).
 */
export function ShadowCard({
  communicationId,
  campaignId,
  scoredAt = null,
  primary,
  follow = false,
  pending = false,
}: {
  communicationId: string;
  /** The call's campaign, whose shadow rules say how many rows may come. */
  campaignId: string;
  /** When the call was scored; null while it is not. */
  scoredAt?: string | null;
  /** The assessment that decided, which the shadow rows sit beside. */
  primary:
    | (Pick<AssessmentOut, "id" | "label" | "prompt_style"> & {
        model_version: Pick<AssessmentOut["model_version"], "id">;
      })
    | null;
  follow?: boolean;
  /** Whether the call is still being scored: its rows come after its decision. */
  pending?: boolean;
}) {
  const rules = useQuery(
    shadowRulesListOptions({ path: { campaign_id: campaignId } }),
  );
  const campaignRules = rules.data?.data ?? [];
  const expected = expectedShadows(campaignRules, {
    scoredAt,
    decidedBy: primary
      ? { modelId: primary.model_version.id, promptStyle: primary.prompt_style }
      : null,
  });
  const shadows = useQuery({
    ...shadowAssessmentsListOptions({
      path: { communication_id: communicationId },
    }),
    refetchInterval: (query) =>
      follow && (query.state.data?.data?.length ?? 0) < expected
        ? SHADOW_POLL_MS
        : false,
  });
  const rows = shadows.data?.data ?? [];
  return (
    <Card data-testid="shadow-card">
      <CardHeader>
        <CardTitle>Shadow</CardTitle>
        <CardDescription>
          Other models&apos; readings of this call, from the campaign&apos;s
          shadow rules. They never decide: the decision reads the assessment
          alone.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {shadows.isPending ? <Skeleton className="h-12 w-full" /> : null}
        {shadows.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(shadows.error)}
          </p>
        ) : null}
        {shadows.isSuccess && rows.length === 0 ? (
          <p
            className="text-sm text-muted-foreground"
            data-testid="shadow-empty"
          >
            {shadowEmptyText({
              enabledRules: campaignRules.filter((rule) => rule.enabled).length,
              expected,
              following: follow || pending,
            })}
          </p>
        ) : null}
        {rows.length > 0 ? (
          <Table data-testid="shadow-table">
            <TableHeader>
              <TableRow>
                <TableHead>Model</TableHead>
                <TableHead>Label</TableHead>
                <TableHead>Score</TableHead>
                <TableHead>Label read from</TableHead>
                <TableHead>Beside the decision&apos;s</TableHead>
                <TableHead>Scored</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((row) => (
                <Fragment key={row.id}>
                  <ShadowRow row={row} primary={primary} />
                  <ShadowLlmRow row={row} />
                </Fragment>
              ))}
            </TableBody>
          </Table>
        ) : null}
      </CardContent>
    </Card>
  );
}

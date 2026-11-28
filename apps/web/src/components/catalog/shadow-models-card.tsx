"use client";

import {
  modelsListOptions,
  type ShadowRuleOut,
  shadowRulesListOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { type RefObject, useRef } from "react";
import { ShadowRuleForm } from "@/components/catalog/shadow-rule-form";
import { StopShadowDialog } from "@/components/catalog/stop-shadow-dialog";
import { ModelStatusPill } from "@/components/models/model-status-pill";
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
import {
  comparisonHref,
  promptStyleText,
  SHADOW_LIMIT,
  shadowRuleName,
} from "@/lib/shadow";

/** Who started the rule, and when. */
function startedText(rule: ShadowRuleOut): string {
  const when = formatDate(rule.created_at);
  return rule.created_by ? `${when} · ${rule.created_by.email}` : when;
}

function RuleRow({
  rule,
  returnFocus,
}: {
  rule: ShadowRuleOut;
  returnFocus: RefObject<HTMLElement | null>;
}) {
  return (
    <TableRow
      data-testid="shadow-rule-row"
      data-state={rule.enabled ? "enabled" : "stopped"}
    >
      <TableCell>
        <span className="flex flex-wrap items-center gap-2">
          <Link
            className="font-mono text-xs hover:underline"
            href={modelHref(rule.model_version.id)}
          >
            {modelName(rule.model_version)}
          </Link>
          <ModelStatusPill
            status={rule.model_status}
            testId="shadow-rule-model-status"
          />
        </span>
        {rule.enabled && rule.model_status === "disabled" ? (
          <span className="mt-1 block text-xs text-muted-foreground">
            Disabled by an operator: it scores nothing until enabled.
          </span>
        ) : null}
      </TableCell>
      <TableCell>{promptStyleText(rule.prompt_style)}</TableCell>
      <TableCell className="tabular-nums">{rule.sample_percent}%</TableCell>
      <TableCell className="text-muted-foreground">
        {startedText(rule)}
      </TableCell>
      <TableCell data-testid="shadow-rule-stopped">
        {rule.stopped_at ? (
          <span className="text-muted-foreground">
            {formatDate(rule.stopped_at)}
          </span>
        ) : (
          "Shadowing"
        )}
      </TableCell>
      <TableCell>
        <span className="flex flex-wrap items-center justify-end gap-2">
          <Link
            className="text-sm underline"
            aria-label={`Comparison for ${shadowRuleName(rule)}`}
            href={comparisonHref(rule.model_version.id, {
              campaignId: rule.campaign_id,
              style: rule.prompt_style,
            })}
          >
            Comparison
          </Link>
          <StopShadowDialog
            rule={rule}
            offered={rule.enabled}
            returnFocus={returnFocus}
          />
        </span>
      </TableCell>
    </TableRow>
  );
}

/**
 * The campaign's shadow models (ADR-0032), for `research.manage`: each
 * rule, enabled ones first, with its model, prompt style, sample, who
 * started it and when it stopped; a form to shadow another candidate or
 * active model; and a stop, after asking. A shadow model scores a sample of
 * the calls beside the one that decides, and never decides itself: its
 * comparison with the deciding model is on its page.
 */
export function ShadowModelsCard({ campaignId }: { campaignId: string }) {
  const heading = useRef<HTMLDivElement>(null);
  const rulesOptions = shadowRulesListOptions({
    path: { campaign_id: campaignId },
  });
  const rules = useQuery(rulesOptions);
  const models = useQuery(modelsListOptions());
  const rows = rules.data?.data ?? [];
  const enabled = rows.filter((rule) => rule.enabled).length;

  return (
    <Card data-testid="shadow-models">
      <CardHeader>
        <CardTitle ref={heading} tabIndex={-1} className="outline-none">
          Shadow models
        </CardTitle>
        <CardDescription>
          Other models score a sample of this campaign&apos;s calls beside the
          one that decides; their scores never decide anything. At most{" "}
          {SHADOW_LIMIT} at a time.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        {rules.isPending ? <Skeleton className="h-16 w-full" /> : null}
        {rules.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(rules.error)}
          </p>
        ) : null}
        {rules.isSuccess && rows.length === 0 ? (
          <p
            className="text-sm text-muted-foreground"
            data-testid="shadow-rules-empty"
          >
            No model shadows this campaign.
          </p>
        ) : null}
        {rows.length > 0 ? (
          <Table data-testid="shadow-rules-table">
            <TableHeader>
              <TableRow>
                <TableHead>Model</TableHead>
                <TableHead>Prompt style</TableHead>
                <TableHead>Sample</TableHead>
                <TableHead>Started</TableHead>
                <TableHead>Stopped</TableHead>
                <TableHead>
                  <span className="sr-only">Actions</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((rule) => (
                <RuleRow key={rule.id} rule={rule} returnFocus={heading} />
              ))}
            </TableBody>
          </Table>
        ) : null}
        {models.isPending ? (
          <Skeleton className="h-24 w-full" />
        ) : (
          <ShadowRuleForm
            campaignId={campaignId}
            models={models.data?.data ?? []}
            modelsError={models.error}
            atLimit={enabled >= SHADOW_LIMIT}
          />
        )}
      </CardContent>
    </Card>
  );
}

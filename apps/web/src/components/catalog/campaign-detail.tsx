"use client";

import {
  campaignsGetOptions,
  campaignsUpdateMutation,
  type ModelVersionBriefOut,
  modelsListOptions,
  policiesListOptions,
} from "@intentguard/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useId, useState } from "react";
import { SubjectHistory } from "@/components/audit/subject-history";
import { PolicyVersionForm } from "@/components/catalog/policy-version-form";
import { ShadowModelsCard } from "@/components/catalog/shadow-models-card";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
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
import { invalidateAfter } from "@/lib/api/invalidate";
import { COMMUNICATION_CHANNELS } from "@/lib/communications";
import { runHref } from "@/lib/experiments/routes";
import { campaignLabel, formatDate, titleCase } from "@/lib/format";
import { modelHref, modelName, shortId } from "@/lib/models";
import {
  fusionSummary,
  policyFusionLabel,
  WINDOW_POLICY_FIXED,
  windowPolicyDescription,
  windowPolicyLabel,
  windowPolicyOptOut,
} from "@/lib/windows";

const STATUSES = ["active", "paused", "archived"] as const;

/** The model a policy version names, linked to its page; none names the default (ADR-0030). */
function ModelCell({ model }: { model: ModelVersionBriefOut | null }) {
  if (!model) {
    return <span className="text-muted-foreground">Default</span>;
  }
  return (
    <Link
      className="font-mono text-xs hover:underline"
      href={modelHref(model.id)}
    >
      {modelName(model)}
    </Link>
  );
}

/**
 * The run a policy version's numbers came from (ADR-0033), linked to its page
 * for research members; none: the numbers were stated by hand.
 */
function SourceCell({
  runId,
  linked,
}: {
  runId: string | null;
  linked: boolean;
}) {
  if (!runId) {
    return <span className="text-muted-foreground">By hand</span>;
  }
  const text = `Run ${shortId(runId)}`;
  return linked ? (
    <Link className="font-mono text-xs hover:underline" href={runHref(runId)}>
      {text}
    </Link>
  ) : (
    <span className="font-mono text-xs">{text}</span>
  );
}

export function CampaignDetail({
  campaignId,
  canManage,
  canViewAudit,
  canResearch = false,
}: {
  campaignId: string;
  canManage: boolean;
  canViewAudit: boolean;
  /** Whether the member runs research (`research.manage`): the campaign's shadow models (ADR-0032). */
  canResearch?: boolean;
}) {
  const queryClient = useQueryClient();
  const statusId = useId();
  const [notice, setNotice] = useState<string | null>(null);
  const campaign = useQuery(
    campaignsGetOptions({ path: { campaign_id: campaignId } }),
  );
  const policies = useQuery(
    policiesListOptions({ path: { campaign_id: campaignId } }),
  );
  // The policy form's Model select offers the active ones (ADR-0030).
  const models = useQuery({ ...modelsListOptions(), enabled: canManage });
  const update = useMutation({
    ...campaignsUpdateMutation(),
    onSuccess: () => {
      setNotice(null);
      queryClient.invalidateQueries({
        queryKey: campaignsGetOptions({ path: { campaign_id: campaignId } })
          .queryKey,
      });
      // The product page and the dashboard filter list campaigns with their status.
      invalidateAfter(queryClient, "campaignChanged");
    },
    onError: (error) => setNotice(problemMessage(error)),
  });
  const refreshPolicies = () =>
    queryClient.invalidateQueries({
      queryKey: policiesListOptions({ path: { campaign_id: campaignId } })
        .queryKey,
    });

  if (campaign.isPending) {
    return <Skeleton className="h-32 w-full" />;
  }
  if (campaign.isError || !campaign.data?.data) {
    return (
      <p className="text-sm text-destructive">
        {problemMessage(campaign.error, "Campaign not found")}
      </p>
    );
  }
  const c = campaign.data.data;
  const versions = policies.data?.data ?? [];
  const current = versions[0];
  const windowLabel = windowPolicyLabel(c.window_policy);
  const windowed = c.window_policy !== "per_communication";
  const modelLabel = c.model_version ? modelName(c.model_version) : "default";

  return (
    <div className="space-y-6">
      <PageHeader
        crumbs={[
          { href: "/products", label: "Products" },
          { href: `/products/${c.product_id}`, label: "Product" },
        ]}
        title={
          <span data-testid="campaign-title">
            {campaignLabel(c)}{" "}
            {c.is_default ? <Badge variant="secondary">default</Badge> : null}
          </span>
        }
        description={
          <>
            <span title={windowPolicyDescription(c.window_policy)}>
              Window: <span data-testid="campaign-window">{windowLabel}</span>
            </span>{" "}
            · Model: <span data-testid="campaign-model">{modelLabel}</span>
            <span className="block text-xs">
              {windowPolicyDescription(c.window_policy)} {WINDOW_POLICY_FIXED}{" "}
              {windowPolicyOptOut(c.window_policy)}
            </span>
          </>
        }
        actions={
          canManage ? (
            <label
              htmlFor={statusId}
              className="flex items-center gap-2 text-sm"
            >
              Status
              <NativeSelect
                id={statusId}
                value={c.status}
                disabled={update.isPending}
                onChange={(e) =>
                  update.mutate({
                    path: { campaign_id: c.id },
                    body: { status: e.target.value },
                  })
                }
              >
                {STATUSES.map((s) => (
                  <NativeSelectOption key={s} value={s}>
                    {titleCase(s)}
                  </NativeSelectOption>
                ))}
              </NativeSelect>
            </label>
          ) : (
            <Badge variant="outline">{titleCase(c.status)}</Badge>
          )
        }
      />
      <output className="block min-h-4 text-xs text-destructive">
        {notice}
      </output>

      {canManage ? (
        <Card>
          <CardHeader>
            <CardTitle>New policy version</CardTitle>
            <CardDescription>
              Versions are append-only; scoring records the version it used.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {policies.isPending || models.isPending ? (
              <Skeleton className="h-24 w-full" />
            ) : (
              <PolicyVersionForm
                key={current?.id ?? "none"}
                campaignId={c.id}
                windowed={windowed}
                current={current}
                models={models.data?.data ?? []}
                modelsError={models.error}
                canResearch={canResearch}
                onCreated={refreshPolicies}
              />
            )}
          </CardContent>
        </Card>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle>Policy versions</CardTitle>
          <CardDescription>
            Threshold and review band on the 0–1 disengagement score.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {policies.isPending ? <Skeleton className="h-16 w-full" /> : null}
          {versions.length > 0 ? (
            <Table data-testid="policies-table">
              <TableHeader>
                <TableRow>
                  <TableHead>Version</TableHead>
                  <TableHead>Threshold</TableHead>
                  <TableHead>Review band</TableHead>
                  <TableHead>Costs (stop / continue / review)</TableHead>
                  <TableHead>Fusion</TableHead>
                  <TableHead>Model</TableHead>
                  <TableHead>Score</TableHead>
                  <TableHead>Source</TableHead>
                  <TableHead>Note</TableHead>
                  <TableHead>Created</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {versions.map((v) => (
                  <TableRow key={v.id}>
                    <TableCell className="font-medium">v{v.version}</TableCell>
                    <TableCell>{v.threshold}</TableCell>
                    <TableCell>
                      {v.review_low} – {v.review_high}
                    </TableCell>
                    <TableCell>
                      {v.cost_false_stop} / {v.cost_false_continue} /{" "}
                      {v.cost_review}
                    </TableCell>
                    <TableCell data-testid="policy-fusion">
                      {windowed
                        ? fusionSummary(v, COMMUNICATION_CHANNELS)
                        : policyFusionLabel(v)}
                    </TableCell>
                    <TableCell>
                      <ModelCell model={v.model_version} />
                    </TableCell>
                    <TableCell data-testid="policy-score-kind">
                      {v.score_kind === "calibrated" ? "Calibrated" : "Raw"}
                    </TableCell>
                    <TableCell data-testid="policy-source-run">
                      <SourceCell
                        runId={v.source_run_id}
                        linked={canResearch}
                      />
                    </TableCell>
                    <TableCell className="max-w-56 truncate text-muted-foreground">
                      {v.note || "—"}
                    </TableCell>
                    <TableCell className="text-muted-foreground">
                      {formatDate(v.created_at)}
                      {v.created_by ? ` · ${v.created_by.email}` : ""}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : null}
        </CardContent>
      </Card>

      {canResearch ? <ShadowModelsCard campaignId={c.id} /> : null}

      {canViewAudit ? (
        <SubjectHistory subjectType="campaign" subjectId={c.id} />
      ) : null}
    </div>
  );
}

"use client";

import {
  campaignsListOptions,
  type ModelVersionDetailOut,
  modelsGetOptions,
  modelsListOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import { type ReactNode, type RefObject, useRef } from "react";
import { SubjectHistory } from "@/components/audit/subject-history";
import { ScorePastPeriod } from "@/components/backfills/score-past-period";
import { PageHeader } from "@/components/layout/page-header";
import { CalibrationCard } from "@/components/models/calibration-card";
import { DemoteDialog } from "@/components/models/demote-dialog";
import { ModelCampaignsCard } from "@/components/models/model-campaigns-card";
import {
  ArtifactCard,
  ConfigCard,
  MetricsCard,
} from "@/components/models/model-cards";
import { ModelComparison } from "@/components/models/model-comparison";
import { ModelRunsCard } from "@/components/models/model-runs-card";
import { ModelStatusPill } from "@/components/models/model-status-pill";
import { PromoteDialog } from "@/components/models/promote-dialog";
import { PromotionHistory } from "@/components/models/promotion-history";
import { useEvidenceRuns } from "@/components/models/use-evidence-runs";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { problemMessage } from "@/lib/api/errors";
import {
  activeSibling,
  familyLabel,
  MODELS_HREF,
  type ModelOwner,
  modelOwner,
} from "@/lib/models";
import { replaceSearchParams } from "@/lib/search-params";
import type { ModelTab } from "@/lib/shadow";

/** Whose version it is, as the header's description says it. */
const OWNER_TEXT: Readonly<Record<ModelOwner, string>> = {
  organization: "your organization's",
  builtin: "built-in",
  project: "the project's trained model",
};

/** What the version's status means for what it scores, in a sentence. */
function statusNote(model: ModelVersionDetailOut): string {
  switch (model.status) {
    case "candidate":
      return modelOwner(model) === "project"
        ? "A candidate never decides: no policy version or scoring request may name it. It is the project's trained model, registered from the command line, so no organization promotes it here."
        : "A candidate never decides: no policy version or scoring request may name it until it is promoted.";
    case "active":
      return "Active: a campaign's policy version or a scoring request may name it.";
    case "disabled":
      return "Disabled by an operator (manage.py model_status): nothing may name it. Enabling returns your organization's version to candidate.";
    default:
      return "";
  }
}

function ModelHeader({
  model,
  heading,
  actions,
}: {
  model: ModelVersionDetailOut;
  heading: RefObject<HTMLSpanElement | null>;
  actions: ReactNode;
}) {
  return (
    <PageHeader
      crumbs={[{ href: MODELS_HREF, label: "Models" }]}
      title={
        <span
          ref={heading}
          tabIndex={-1}
          className="flex flex-wrap items-center gap-3 outline-none"
        >
          <span data-testid="model-title">{model.label || model.name}</span>
          <ModelStatusPill status={model.status} />
          {model.is_default ? <Badge variant="secondary">default</Badge> : null}
        </span>
      }
      description={`${model.name} ${model.version} · ${familyLabel(model.family)} · ${OWNER_TEXT[modelOwner(model)]}`}
      actions={actions}
    />
  );
}

/**
 * One model version, full page (ADR-0030, ADR-0031): what it is and its
 * bundle's checksum, its headline metrics, its calibrations, the campaigns
 * that use it, its training configuration, the runs that name it (read
 * with `research.manage`), and its promotion history.
 *
 * Owners and admins (`canPromote`) promote one of the organization's
 * candidates, with a reason and its evidence runs (read with
 * `research.manage`, which they hold), and demote one of its active
 * versions. A built-in is never promoted or demoted.
 *
 * With `research.manage` the page has a second tab, the comparison with
 * the model that decided a campaign's calls this one shadowed (ADR-0032);
 * a link may open it on a campaign and a prompt style
 * (`?tab=comparison&campaign=<id>&style=<style>`). Under the comparison the
 * tab lets the same people score a past period with the model as shadow
 * rows, and lists its backfills (slice 4.11).
 */
export function ModelDetail({
  modelId,
  canPromote,
  canReadRuns,
  canViewAudit,
  initialTab = "overview",
  initialCampaignId = "",
  initialStyle = "",
}: {
  modelId: string;
  canPromote: boolean;
  canReadRuns: boolean;
  canViewAudit: boolean;
  /** The tab the page opens on; the comparison needs `research.manage` (`canReadRuns`). */
  initialTab?: ModelTab;
  /** The campaign the comparison opens on. */
  initialCampaignId?: string;
  /** The prompt style the comparison opens on. */
  initialStyle?: string;
}) {
  const heading = useRef<HTMLSpanElement>(null);
  const model = useQuery(modelsGetOptions({ path: { model_id: modelId } }));
  const campaigns = useQuery(
    campaignsListOptions({ query: { model_version_id: modelId } }),
  );
  const evidence = useEvidenceRuns(modelId, canReadRuns);
  // The organization's versions: a promotion refused while another version
  // of the name is active names it (`model_name_active`).
  const models = useQuery({ ...modelsListOptions(), enabled: canPromote });

  if (model.isPending) {
    return <Skeleton className="h-40 w-full" />;
  }
  const m = model.data?.data;
  if (!m) {
    return (
      <p className="text-sm text-destructive">
        {problemMessage(model.error, "Model not found")}
      </p>
    );
  }
  const inUse = campaigns.data?.data ?? [];
  const writable = canPromote && m.owned;
  const overview = (
    <>
      <div className="grid gap-6 lg:grid-cols-2">
        <ArtifactCard model={m} />
        <MetricsCard model={m} canReadRuns={canReadRuns} />
      </div>
      <CalibrationCard model={m} canReadRuns={canReadRuns} />
      <ModelCampaignsCard
        campaigns={inUse}
        pending={campaigns.isPending}
        error={campaigns.error}
        isDefault={m.is_default}
      />
      {/* An LLM scorer's configuration is its provider's fields, on the Version card. */}
      {m.llm ? null : <ConfigCard model={m} />}
      {canReadRuns ? <ModelRunsCard modelId={m.id} /> : null}
      <PromotionHistory modelId={m.id} runs={evidence.byId} />
      {canViewAudit ? (
        <SubjectHistory subjectType="model_version" subjectId={m.id} />
      ) : null}
    </>
  );

  return (
    <div className="space-y-6" data-testid="model-detail">
      <ModelHeader
        model={m}
        heading={heading}
        actions={
          writable ? (
            // Both stay mounted whatever the status: only their buttons
            // follow it, so an answer, and the focus handed back after it,
            // survive the page reading the model again.
            <>
              <PromoteDialog
                model={m}
                offered={m.status === "candidate"}
                choices={evidence.choices}
                activeVersion={activeSibling(models.data?.data ?? [], m)}
                returnFocus={heading}
              />
              <DemoteDialog
                model={m}
                offered={m.status === "active"}
                inUse={inUse}
                returnFocus={heading}
              />
            </>
          ) : null
        }
      />
      <p
        className="text-sm text-muted-foreground"
        data-testid="model-status-note"
      >
        {statusNote(m)}
      </p>
      {canReadRuns ? (
        <Tabs
          defaultValue={initialTab}
          // A reload shows the tab that was shown.
          onValueChange={(value) =>
            replaceSearchParams({
              tab: value === "comparison" ? "comparison" : null,
            })
          }
          className="gap-6"
          data-testid="model-tabs"
        >
          <TabsList>
            <TabsTrigger value="overview">Overview</TabsTrigger>
            <TabsTrigger value="comparison">Comparison</TabsTrigger>
          </TabsList>
          <TabsContent value="overview" className="space-y-6">
            {overview}
          </TabsContent>
          <TabsContent value="comparison" className="space-y-6">
            <ModelComparison
              model={m}
              initialCampaignId={initialCampaignId}
              initialStyle={initialStyle}
            />
            <ScorePastPeriod model={m} initialCampaignId={initialCampaignId} />
          </TabsContent>
        </Tabs>
      ) : (
        overview
      )}
    </div>
  );
}

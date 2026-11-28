"use client";

import {
  type CampaignOut,
  type ComparisonOut,
  campaignsListOptions,
  type ModelVersionDetailOut,
  modelsCompareOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";
import {
  ActiveModelsTable,
  DecidingModelPicker,
  decidingChoices,
  decidingNames,
} from "@/components/models/comparison-active-models";
import {
  type BaseScope,
  ComparisonDisagreements,
  type ComparisonScope,
} from "@/components/models/comparison-disagreements";
import {
  AgainstPeople,
  Breakdown,
  ComparisonTiles,
  type ConfusionCell,
  ConfusionTable,
  DecisionChanges,
} from "@/components/models/comparison-figures";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Field, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import { counted } from "@/lib/batches";
import { dayAfter, dayStart, periodLabel } from "@/lib/datasets/periods";
import { scenarioName, styleName } from "@/lib/datasets/vocabulary";
import { campaignLabel } from "@/lib/format";
import { useHydrated } from "@/lib/hydration";
import { replaceSearchParams } from "@/lib/search-params";
import { defaultPeriod } from "@/lib/shadow";

/** The style the comparison opens on: the link's, if the model has it, else its own default. */
function initialStyleOf(
  model: Pick<ModelVersionDetailOut, "prompt_styles" | "default_prompt_style">,
  asked: string,
): string {
  return model.prompt_styles.includes(asked)
    ? asked
    : model.default_prompt_style;
}

/** The scope the pickers name, or why they name none yet. */
function scopeOf(
  campaignId: string,
  from: string,
  to: string,
  style: string,
): { scope: BaseScope | null; problem: string | null } {
  if (!campaignId) {
    return { scope: null, problem: null };
  }
  const start = dayStart(from);
  const end = dayAfter(to);
  if (!start || !end) {
    return { scope: null, problem: "Give both days of the period." };
  }
  if (from > to) {
    return { scope: null, problem: "The period ends before it starts." };
  }
  return {
    scope: {
      campaign_id: campaignId,
      from: start,
      to: end,
      prompt_style: style || null,
    },
    problem: null,
  };
}

/** Everything the comparison shows once this model shadowed some of the calls. */
function ComparisonSections({
  modelId,
  comparison,
  scope,
  names,
}: {
  modelId: string;
  comparison: ComparisonOut;
  scope: ComparisonScope;
  names: ReadonlyMap<string, string>;
}) {
  const [selected, setSelected] = useState<ConfusionCell | null>(null);
  return (
    <>
      <ActiveModelsTable models={comparison.active_models} />
      <ConfusionTable
        cells={comparison.confusion}
        guardDecided={comparison.guard_decided}
        selected={selected}
        onSelect={setSelected}
      />
      <DecisionChanges comparison={comparison} />
      <AgainstPeople people={comparison.against_people} />
      <Breakdown
        title="By scenario"
        keyHeading="Scenario"
        empty="No annotation tagged these calls with a scenario."
        rows={comparison.by_scenario}
        name={scenarioName}
        testId="comparison-by-scenario"
      />
      <Breakdown
        title="By writing style"
        keyHeading="Style"
        empty="No annotation tagged these calls with a writing style."
        rows={comparison.by_style}
        name={styleName}
        testId="comparison-by-style"
      />
      <ComparisonDisagreements
        modelId={modelId}
        scope={scope}
        names={names}
        selected={selected}
        onClear={() => setSelected(null)}
      />
    </>
  );
}

/** The comparison against the chosen deciding model (or every one): its figures, or why there are none. */
function ComparisonFigures({
  modelId,
  scope,
  names,
}: {
  modelId: string;
  scope: ComparisonScope;
  names: ReadonlyMap<string, string>;
}) {
  const comparison = useQuery(
    modelsCompareOptions({ path: { model_id: modelId }, query: scope }),
  );
  if (comparison.isPending) {
    return <Skeleton className="h-40 w-full" />;
  }
  const c = comparison.data?.data;
  if (comparison.isError || !c) {
    return (
      <p className="text-sm text-destructive" data-testid="comparison-error">
        {problemMessage(comparison.error, "The comparison could not be read")}
      </p>
    );
  }
  return (
    <>
      <ComparisonTiles comparison={c} />
      {c.scored === 0 ? (
        <p
          className="text-sm text-muted-foreground"
          data-testid="comparison-empty"
        >
          No call of this campaign was decided in this period by another model,
          or by this one in another style.
        </p>
      ) : c.coverage.count === 0 ? (
        <p
          className="text-sm text-muted-foreground"
          data-testid="comparison-empty"
        >
          This model shadowed none of the {counted(c.scored, "call", "calls")}{" "}
          scored in this period.{" "}
          <Link className="underline" href={`/campaigns/${c.campaign.id}`}>
            Shadow it on the campaign&apos;s page
          </Link>
          : it scores the calls that come after.
        </p>
      ) : (
        <ComparisonSections
          modelId={modelId}
          comparison={c}
          scope={scope}
          names={names}
        />
      )}
    </>
  );
}

/**
 * The comparison over one scope. The comparison against every deciding
 * model names who decided the calls, which the picker offers; a choice
 * reads the figures against that model alone, and the choices stay.
 */
function ComparisonResults({
  modelId,
  base,
  activeModelId,
  onActiveModel,
}: {
  modelId: string;
  base: BaseScope;
  /** The deciding model chosen; '' for every one. */
  activeModelId: string;
  onActiveModel: (id: string) => void;
}) {
  const every = useQuery(
    modelsCompareOptions({
      path: { model_id: modelId },
      query: { ...base, active_model_id: null },
    }),
  );
  if (every.isPending) {
    return <Skeleton className="h-40 w-full" />;
  }
  const all = every.data?.data;
  if (every.isError || !all) {
    return (
      <p className="text-sm text-destructive" data-testid="comparison-error">
        {problemMessage(every.error, "The comparison could not be read")}
      </p>
    );
  }
  const scope: ComparisonScope = {
    ...base,
    active_model_id: activeModelId || null,
  };
  const choices = decidingChoices(all.active_models);
  const style = all.prompt_style ? ` · prompt style ${all.prompt_style}` : "";
  return (
    <div className="space-y-6" data-testid="comparison-results">
      <p
        className="text-sm text-muted-foreground"
        data-testid="comparison-scope"
      >
        {campaignLabel(all.campaign)} · {periodLabel(base.from, base.to)}
        {style}
      </p>
      {choices.length > 1 || activeModelId ? (
        <DecidingModelPicker
          choices={choices}
          value={activeModelId}
          onChange={onActiveModel}
        />
      ) : null}
      {/* A new deciding model starts afresh: no confusion cell chosen. */}
      <ComparisonFigures
        key={activeModelId}
        modelId={modelId}
        scope={scope}
        names={decidingNames(all.active_models)}
      />
    </div>
  );
}

/** How long a day field waits after the last keystroke before the comparison reads it. */
export const DAY_COMMIT_MS = 800;

/**
 * A day of the period. Typing a year passes through other valid days
 * ("0002-11-01", "0020-11-01"), so the field commits its day on blur, on
 * Enter, or once typing pauses, never per keystroke: each commit reads the
 * comparison again.
 */
function DayField({
  label,
  value,
  onCommit,
}: {
  label: string;
  value: string;
  onCommit: (day: string) => void;
}) {
  const id = useId();
  const [draft, setDraft] = useState(value);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  const commit = (day: string) => {
    clearTimeout(timer.current);
    if (day !== value) {
      onCommit(day);
    }
  };
  return (
    <Field>
      <FieldLabel htmlFor={id}>{label}</FieldLabel>
      <Input
        id={id}
        type="date"
        value={draft}
        onChange={(e) => {
          const day = e.target.value;
          setDraft(day);
          clearTimeout(timer.current);
          timer.current = setTimeout(() => commit(day), DAY_COMMIT_MS);
        }}
        onBlur={() => commit(draft)}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            commit(draft);
          }
        }}
      />
    </Field>
  );
}

function Pickers({
  campaigns,
  campaignsPending,
  campaignId,
  onCampaign,
  from,
  to,
  onFrom,
  onTo,
  styles,
  style,
  onStyle,
}: {
  campaigns: readonly CampaignOut[];
  campaignsPending: boolean;
  campaignId: string;
  onCampaign: (id: string) => void;
  from: string;
  to: string;
  onFrom: (day: string) => void;
  onTo: (day: string) => void;
  styles: readonly string[];
  style: string;
  onStyle: (style: string) => void;
}) {
  const ids = { campaign: useId(), style: useId() };
  // A link may name a campaign the list has not read yet: it stays chosen.
  const listed = campaigns.some((c) => c.id === campaignId);
  return (
    <div className="grid gap-4 sm:grid-cols-4" data-testid="comparison-pickers">
      <Field className="sm:col-span-2">
        <FieldLabel htmlFor={ids.campaign}>Campaign</FieldLabel>
        <NativeSelect
          className="w-full"
          id={ids.campaign}
          value={campaignId}
          disabled={campaignsPending}
          onChange={(e) => onCampaign(e.target.value)}
        >
          <NativeSelectOption value="">Choose a campaign</NativeSelectOption>
          {campaignId && !listed ? (
            <NativeSelectOption value={campaignId}>
              The linked campaign
            </NativeSelectOption>
          ) : null}
          {campaigns.map((c) => (
            <NativeSelectOption key={c.id} value={c.id}>
              {campaignLabel(c)}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </Field>
      <DayField label="From" value={from} onCommit={onFrom} />
      <DayField label="To" value={to} onCommit={onTo} />
      {styles.length > 0 ? (
        <Field className="sm:col-span-2">
          <FieldLabel htmlFor={ids.style}>Prompt style</FieldLabel>
          <NativeSelect
            className="w-full"
            id={ids.style}
            value={style}
            onChange={(e) => onStyle(e.target.value)}
          >
            {styles.map((s) => (
              <NativeSelectOption key={s} value={s}>
                {s}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </Field>
      ) : null}
    </div>
  );
}

function ComparisonBody({
  model,
  initialCampaignId,
  initialStyle,
}: {
  model: Pick<
    ModelVersionDetailOut,
    "id" | "prompt_styles" | "default_prompt_style"
  >;
  initialCampaignId: string;
  initialStyle: string;
}) {
  const campaigns = useQuery(campaignsListOptions({ query: {} }));
  const [campaignId, setCampaignId] = useState(initialCampaignId);
  const [period, setPeriod] = useState(() => defaultPeriod(Date.now()));
  const [style, setStyle] = useState(() => initialStyleOf(model, initialStyle));
  const { scope, problem } = scopeOf(campaignId, period.from, period.to, style);
  const scopeKey = scope ? JSON.stringify(scope) : "";
  // The deciding model chosen belongs to the scope it was chosen in.
  const [active, setActive] = useState({ key: "", id: "" });
  const activeModelId = active.key === scopeKey ? active.id : "";
  return (
    <div className="space-y-6">
      <Pickers
        campaigns={campaigns.data?.data ?? []}
        campaignsPending={campaigns.isPending}
        campaignId={campaignId}
        onCampaign={(id) => {
          setCampaignId(id);
          // A reload shows the campaign that was shown.
          replaceSearchParams({ campaign: id || null });
        }}
        from={period.from}
        to={period.to}
        onFrom={(from) => setPeriod((p) => ({ ...p, from }))}
        onTo={(to) => setPeriod((p) => ({ ...p, to }))}
        styles={model.prompt_styles}
        style={style}
        onStyle={(next) => {
          setStyle(next);
          replaceSearchParams({ style: next || null });
        }}
      />
      <p className="text-xs text-muted-foreground">
        Whole days in UTC, both included: a call counts on the day its deciding
        assessment was written.
      </p>
      {campaigns.isError ? (
        <p className="text-sm text-destructive">
          The campaigns could not be read ({problemMessage(campaigns.error)}).
        </p>
      ) : null}
      {problem ? (
        <p
          className="text-sm text-destructive"
          data-testid="comparison-period-problem"
        >
          {problem}
        </p>
      ) : null}
      {!campaignId ? (
        <p
          className="text-sm text-muted-foreground"
          data-testid="comparison-choose"
        >
          Choose a campaign this model shadows to compare it with the model that
          decides its calls.
        </p>
      ) : null}
      {scope ? (
        // A new scope starts afresh: no confusion cell chosen.
        <ComparisonResults
          key={scopeKey}
          modelId={model.id}
          base={scope}
          activeModelId={activeModelId}
          onActiveModel={(id) => setActive({ key: scopeKey, id })}
        />
      ) : null}
    </div>
  );
}

/**
 * The model's comparison with the model that decided (ADR-0032), for
 * `research.manage`: over the calls of a campaign it shadowed, in a period
 * (the last 30 days when the view opens) and a prompt style (for a model
 * that has styles), against every model that decided them or one, the
 * models that did, the coverage and the agreement with their intervals,
 * the confusion of labels, the decisions that would change (continue to
 * stop first, the costly one), each model's accuracy against people, the
 * same per scenario and per writing style, and the calls labelled apart,
 * each linked to its page. Counts and ids only, never a call's text.
 *
 * The period reads the reader's clock, so the pickers render after
 * hydration.
 */
export function ModelComparison({
  model,
  initialCampaignId = "",
  initialStyle = "",
}: {
  model: Pick<
    ModelVersionDetailOut,
    "id" | "prompt_styles" | "default_prompt_style"
  >;
  /** The campaign a link names (`?campaign=`). */
  initialCampaignId?: string;
  /** The prompt style a link names (`?style=`). */
  initialStyle?: string;
}) {
  const hydrated = useHydrated();
  return (
    <Card data-testid="model-comparison">
      <CardHeader>
        <CardTitle>Comparison with the deciding model</CardTitle>
        <CardDescription>
          What this model said about a campaign&apos;s calls it shadowed, beside
          the models that decided them, and which decisions it would have
          changed. Its scores decided nothing.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {hydrated ? (
          <ComparisonBody
            model={model}
            initialCampaignId={initialCampaignId}
            initialStyle={initialStyle}
          />
        ) : (
          <Skeleton className="h-24 w-full" />
        )}
      </CardContent>
    </Card>
  );
}

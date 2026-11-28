"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import {
  type BackfillEstimateOut,
  type BackfillRangeIn,
  backfillsEstimateMutation,
  campaignsListOptions,
  type ModelVersionDetailOut,
} from "@intentguard/api-client";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { useForm, useWatch } from "react-hook-form";
import { BackfillEstimate } from "@/components/backfills/backfill-estimate";
import { BackfillsList } from "@/components/backfills/backfills-list";
import {
  type Destination,
  StartBackfillDialog,
} from "@/components/backfills/start-backfill-dialog";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import {
  BACKFILL_LIMIT_DEFAULT,
  BACKFILL_LIMIT_MAX,
  BACKFILL_MODES,
  type BackfillParsed,
  type BackfillValues,
  backfillModeLabel,
  backfillModeNote,
  backfillRefusal,
  backfillSchema,
  batchOffered,
  estimateFieldRefusal,
  modeAfterEstimate,
  rangeOf,
  sameRange,
  startBlocker,
} from "@/lib/backfills";
import { counted } from "@/lib/batches";
import { campaignLabel } from "@/lib/format";
import { useHydrated } from "@/lib/hydration";
import { defaultPeriod } from "@/lib/shadow";

/** What the card needs to know of the model it scores with. */
export type BackfillModel = Pick<
  ModelVersionDetailOut,
  | "id"
  | "name"
  | "version"
  | "status"
  | "prompt_styles"
  | "default_prompt_style"
  | "llm"
>;

/** An estimate, and the request it was made for: it holds for that request alone. */
interface Estimated {
  request: BackfillRangeIn;
  result: BackfillEstimateOut;
}

function defaultsOf(
  model: BackfillModel,
  campaignId: string,
  now: number,
): BackfillValues {
  const period = defaultPeriod(now);
  return {
    campaign_id: campaignId,
    from: period.from,
    to: period.to,
    limit: BACKFILL_LIMIT_DEFAULT,
    mode: "jobs",
    prompt_style: model.default_prompt_style,
  };
}

/** The request the form names now, or null while it names none yet. */
function currentRequest(values: BackfillValues): BackfillRangeIn | null {
  const parsed = backfillSchema.safeParse(values);
  return parsed.success ? rangeOf(parsed.data) : null;
}

function BackfillForm({
  model,
  initialCampaignId,
}: {
  model: BackfillModel;
  initialCampaignId: string;
}) {
  const ids = {
    campaign: useId(),
    from: useId(),
    to: useId(),
    limit: useId(),
    mode: useId(),
    style: useId(),
  };
  const campaigns = useQuery(campaignsListOptions({ query: {} }));
  const [estimated, setEstimated] = useState<Estimated | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [started, setStarted] = useState<string | null>(null);
  // Where focus goes when the dialog that held it is gone: the answer to what was asked.
  const noticeRef = useRef<HTMLOutputElement>(null);
  const startedRef = useRef<HTMLOutputElement>(null);
  const [handOff, setHandOff] = useState<"notice" | "started" | null>(null);
  useEffect(() => {
    if (handOff === "started") {
      startedRef.current?.focus();
    } else if (handOff === "notice") {
      noticeRef.current?.focus();
    }
    if (handOff) {
      setHandOff(null);
    }
  }, [handOff]);
  const form = useForm<BackfillValues, unknown, BackfillParsed>({
    resolver: zodResolver(backfillSchema),
    defaultValues: defaultsOf(model, initialCampaignId, Date.now()),
  });
  const watched = useWatch({ control: form.control });
  const asked = currentRequest(watched as BackfillValues);
  const fresh =
    estimated !== null && asked !== null && sameRange(estimated.request, asked);
  const estimate = useMutation({
    ...backfillsEstimateMutation(),
    onSuccess: (data, variables) => {
      setStarted(null);
      const result = data.data;
      if (!result) {
        setEstimated(null);
        return;
      }
      const mode = variables.body.mode ?? "jobs";
      const next = modeAfterEstimate(mode, result);
      if (next !== mode) {
        // The provider's batch is not offered for this range: back to jobs, and ask again.
        form.setValue("mode", next);
        setEstimated(null);
        setNotice(
          "The provider's batch interface is not offered for this range: it is back to one job per call. Estimate again.",
        );
        return;
      }
      setNotice(null);
      setEstimated({ request: variables.body, result });
    },
    onError: (error) => {
      setEstimated(null);
      const field = estimateFieldRefusal(error);
      if (field) {
        if (field.field === "mode") {
          // Not a mode this model has: back to the one every model has.
          form.setValue("mode", "jobs");
        }
        form.setError(field.field, { message: field.message });
        setNotice(null);
      } else {
        setNotice(backfillRefusal(error));
      }
    },
  });
  const { errors } = form.formState;
  const campaignId = watched.campaign_id ?? "";
  const list = campaigns.data?.data ?? [];
  const campaign = list.find((c) => c.id === campaignId);
  const campaignName = campaign ? campaignLabel(campaign) : "the campaign";
  // One keyed list: a campaign a link names is shown before the list is read, and
  // the same option once it is, so the select keeps what it shows.
  const campaignOptions = [
    ...(campaignId && !campaign
      ? [{ id: campaignId, label: "The linked campaign" }]
      : []),
    ...list.map((c) => ({ id: c.id, label: campaignLabel(c) })),
  ];
  const offered = estimated !== null && batchOffered(estimated.result);
  const destination: Destination | null = model.llm
    ? { provider: model.llm.provider, host: model.llm.host }
    : null;
  const blocker = estimated ? startBlocker(estimated.result) : null;

  return (
    <div className="space-y-4">
      <form
        onSubmit={form.handleSubmit((values) => {
          setNotice(null);
          setStarted(null);
          estimate.mutate({
            path: { model_id: model.id },
            body: rangeOf(values),
          });
        })}
        noValidate
        className="grid gap-4 sm:grid-cols-4"
        data-testid="backfill-form"
      >
        <Field
          className="sm:col-span-2"
          data-invalid={errors.campaign_id ? true : undefined}
        >
          <FieldLabel htmlFor={ids.campaign}>Campaign</FieldLabel>
          <NativeSelect
            className="w-full"
            id={ids.campaign}
            {...form.register("campaign_id")}
            // Controlled: the options change when the list is read, and the
            // chosen campaign (a link may name one) must stay chosen.
            value={campaignId}
            disabled={estimate.isPending || campaigns.isPending}
            aria-invalid={errors.campaign_id ? true : undefined}
          >
            <NativeSelectOption value="">Choose a campaign</NativeSelectOption>
            {campaignOptions.map((option) => (
              <NativeSelectOption key={option.id} value={option.id}>
                {option.label}
              </NativeSelectOption>
            ))}
          </NativeSelect>
          {errors.campaign_id ? (
            <FieldError>{errors.campaign_id.message}</FieldError>
          ) : null}
        </Field>
        <Field data-invalid={errors.from ? true : undefined}>
          <FieldLabel htmlFor={ids.from}>From</FieldLabel>
          <Input
            id={ids.from}
            type="date"
            {...form.register("from")}
            disabled={estimate.isPending}
            aria-invalid={errors.from ? true : undefined}
          />
          {errors.from ? <FieldError>{errors.from.message}</FieldError> : null}
        </Field>
        <Field data-invalid={errors.to ? true : undefined}>
          <FieldLabel htmlFor={ids.to}>To</FieldLabel>
          <Input
            id={ids.to}
            type="date"
            {...form.register("to")}
            disabled={estimate.isPending}
            aria-invalid={errors.to ? true : undefined}
          />
          {errors.to ? <FieldError>{errors.to.message}</FieldError> : null}
        </Field>
        <Field data-invalid={errors.limit ? true : undefined}>
          <FieldLabel htmlFor={ids.limit}>Limit</FieldLabel>
          <Input
            id={ids.limit}
            type="number"
            inputMode="numeric"
            min={1}
            max={BACKFILL_LIMIT_MAX}
            step={1}
            {...form.register("limit")}
            disabled={estimate.isPending}
            aria-invalid={errors.limit ? true : undefined}
          />
          <FieldDescription>
            At most {BACKFILL_LIMIT_MAX.toLocaleString("en")} calls, the oldest
            first.
          </FieldDescription>
          {errors.limit ? (
            <FieldError>{errors.limit.message}</FieldError>
          ) : null}
        </Field>
        <Field className="sm:col-span-2">
          <FieldLabel htmlFor={ids.mode}>How it is scored</FieldLabel>
          <NativeSelect
            className="w-full"
            id={ids.mode}
            {...form.register("mode")}
            disabled={estimate.isPending}
          >
            {BACKFILL_MODES.filter(
              (mode) => mode === "jobs" || offered || watched.mode === mode,
            ).map((mode) => (
              <NativeSelectOption key={mode} value={mode}>
                {backfillModeLabel(mode)}
              </NativeSelectOption>
            ))}
          </NativeSelect>
          {errors.mode ? (
            <FieldError data-testid="backfill-mode-error">
              {errors.mode.message}
            </FieldError>
          ) : null}
          <FieldDescription data-testid="backfill-mode-note">
            {backfillModeNote(
              watched.mode === "provider_batch" ? "provider_batch" : "jobs",
            )}
            {offered
              ? ""
              : " The provider's batch interface is offered once an estimate says this model has one and the range fits it."}
          </FieldDescription>
        </Field>
        {model.prompt_styles.length > 0 ? (
          <Field className="sm:col-span-2">
            <FieldLabel htmlFor={ids.style}>Prompt style</FieldLabel>
            <NativeSelect
              className="w-full"
              id={ids.style}
              {...form.register("prompt_style")}
              disabled={estimate.isPending}
            >
              {model.prompt_styles.map((style) => (
                <NativeSelectOption key={style} value={style}>
                  {style}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </Field>
        ) : null}
        <div className="flex flex-wrap items-center gap-3 sm:col-span-4">
          <Button type="submit" disabled={estimate.isPending}>
            {estimate.isPending ? "Estimating…" : "Estimate"}
          </Button>
          <p className="text-xs text-muted-foreground">
            Whole days in UTC, both included: a call counts on the day it
            happened. The estimate writes nothing.
          </p>
        </div>
      </form>
      {campaigns.isError ? (
        <p
          className="text-sm text-destructive"
          data-testid="backfill-campaigns-error"
        >
          The campaigns could not be read ({problemMessage(campaigns.error)}).
        </p>
      ) : null}
      <output
        ref={noticeRef}
        tabIndex={-1}
        className="block min-h-4 text-sm text-destructive outline-none"
        data-testid="backfill-notice"
      >
        {notice}
      </output>
      <output
        ref={startedRef}
        tabIndex={-1}
        className="block text-sm text-muted-foreground outline-none"
        data-testid="backfill-started"
      >
        {started}
      </output>
      {/* A live region that is always there, so the figures are announced as they arrive. */}
      <div aria-live="polite" data-testid="backfill-estimate-region">
        {estimated ? (
          <div
            className="space-y-3"
            data-testid="backfill-estimated"
            data-fresh={fresh ? "true" : "false"}
          >
            <div className={fresh ? undefined : "opacity-60"}>
              <BackfillEstimate
                estimate={estimated.result}
                remote={destination !== null}
                mode={estimated.request.mode ?? "jobs"}
              />
            </div>
            {fresh ? (
              <StartBackfillDialog
                modelId={model.id}
                modelName={`${model.name} ${model.version}`}
                campaign={campaignName}
                request={estimated.request}
                estimate={estimated.result}
                destination={destination}
                // An estimate being asked again is not the one to start.
                startable={blocker === null && !estimate.isPending}
                onStarted={(backfill) => {
                  setEstimated(null);
                  setNotice(null);
                  setHandOff("started");
                  setStarted(
                    `Started: ${counted(backfill.total, "call is", "calls are")} being scored. Its progress is in the list below.`,
                  );
                }}
                onOutdated={(message) => {
                  setEstimated(null);
                  setNotice(message);
                  setHandOff("notice");
                }}
              />
            ) : (
              <p
                className="text-sm text-muted-foreground"
                data-testid="backfill-stale"
              >
                The form changed since this estimate: estimate again to start.
              </p>
            )}
          </div>
        ) : null}
      </div>
    </div>
  );
}

/**
 * Score a past period (slice 4.11, `research.manage`, on the model's
 * Comparison tab): have this model score a campaign's earlier calls as
 * shadow rows, so the comparison reads them. Nothing it says decides
 * anything.
 *
 * A form (campaign, the days, a limit, how it is scored) asks for an
 * estimate first, which writes nothing: how many calls, how many provider
 * requests, the characters (and when they were sampled), the credential's
 * cap left today and whether an owner's consent stands. A confirmation
 * repeats the count and says what starting does; starting sends the
 * estimate's token, so a count that moved meanwhile is refused and asked for
 * again. The model's backfills follow, each with its progress.
 *
 * The period's days read the reader's clock, so the form renders after
 * hydration. A disabled model cannot be scored with, and says so.
 */
export function ScorePastPeriod({
  model,
  initialCampaignId = "",
}: {
  model: BackfillModel;
  /** The campaign a link names (`?campaign=`). */
  initialCampaignId?: string;
}) {
  const hydrated = useHydrated();
  const campaigns = useQuery(campaignsListOptions({ query: {} }));
  const scorable = model.status === "candidate" || model.status === "active";
  return (
    <Card data-testid="score-past-period">
      <CardHeader>
        <CardTitle>Score a past period</CardTitle>
        <CardDescription>
          Have this model score a campaign&apos;s earlier calls as shadow rows,
          so the comparison above reads them. Only shadow rows are written:
          nothing this model says decides anything.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        {!scorable ? (
          <p
            className="text-sm text-muted-foreground"
            data-testid="backfill-unavailable"
          >
            An operator disabled this model, so it scores nothing until it is
            enabled again. Its earlier backfills are listed below.
          </p>
        ) : hydrated ? (
          <BackfillForm model={model} initialCampaignId={initialCampaignId} />
        ) : (
          <Skeleton className="h-24 w-full" />
        )}
        <BackfillsList
          modelId={model.id}
          campaigns={campaigns.data?.data ?? []}
        />
      </CardContent>
    </Card>
  );
}

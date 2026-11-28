"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import {
  type ModelVersionBriefOut,
  type ModelVersionOut,
  type PolicyOut,
  policiesCreateMutation,
} from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import {
  checkWeights,
  fusionBody,
  fusionDefaults,
  fusionRefusal,
  fusionShape,
  PolicyFusionFields,
} from "@/components/catalog/policy-fusion-fields";
import {
  configBody,
  type LearnedBlock,
  storedLearned,
} from "@/components/catalog/policy-learned-field";
import {
  readinessBody,
  readinessRefusal,
  readinessShape,
  storedReadiness,
} from "@/components/catalog/policy-readiness-fields";
import {
  PolicySourceField,
  type SourceFill,
} from "@/components/catalog/policy-source-field";
import {
  type Calibrated,
  type NamedModel,
  ScoreKindField,
  scoreKindRefusal,
  useCalibrated,
} from "@/components/catalog/score-kind-field";
import { Button } from "@/components/ui/button";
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
import { fieldMessages, problemCode, problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import { COMMUNICATION_CHANNELS } from "@/lib/communications";
import { ownStyle } from "@/lib/experiments/calibration";
import {
  choiceOptionLabel,
  SOURCE_MODEL_MISMATCH,
  sourceMismatchText,
} from "@/lib/experiments/thresholds";
import { isScoreKind, SCORE_KINDS } from "@/lib/experiments/vocabulary";
import {
  activeModels,
  defaultModel,
  modelName,
  modelOptionLabel,
} from "@/lib/models";
import {
  BAND,
  clearsSource,
  EDITED_NAMES,
  type EditedField,
  editedSource,
  FILLED,
  filledNumbers,
  initialSource,
  type PolicySource,
  sourceRunId,
} from "@/lib/policy-source";

const unit = (label: string) =>
  z.coerce
    .number({ message: `${label} must be a number` })
    .min(0, `${label} is between 0 and 1`)
    .max(1, `${label} is between 0 and 1`);

export const policySchema = z
  .object({
    threshold: unit("Threshold"),
    review_low: unit("Review low"),
    review_high: unit("Review high"),
    cost_false_stop: z.coerce.number().min(0, "Costs are non-negative"),
    cost_false_continue: z.coerce.number().min(0, "Costs are non-negative"),
    // What a review costs beside a false stop and a false continue (ADR-0033).
    cost_review: z.coerce.number().min(0, "Costs are non-negative"),
    // How a windowed campaign fuses a window's channels (ADR-0035).
    ...fusionShape,
    // When a windowed campaign's window is ready to decide (slice 4.8).
    ...readinessShape,
    // A model version's id; empty: the default model.
    model_version_id: z.string().default(""),
    // The score the band and the threshold read (ADR-0031).
    score_kind: z.enum(SCORE_KINDS).default("raw"),
    note: z.string().max(500).default(""),
  })
  .refine((v) => v.review_low <= v.threshold, {
    message: "Review low must not exceed the threshold",
    path: ["review_low"],
  })
  .refine((v) => v.threshold <= v.review_high, {
    message: "Review high must be at least the threshold",
    path: ["review_high"],
  })
  .superRefine(checkWeights);

export type PolicyValues = z.input<typeof policySchema>;
export type PolicyParsed = z.output<typeof policySchema>;

const NUMERIC = [
  { name: "threshold", label: "Threshold", step: "0.01" },
  { name: "review_low", label: "Review low", step: "0.01" },
  { name: "review_high", label: "Review high", step: "0.01" },
  { name: "cost_false_stop", label: "Cost of a false stop", step: "0.1" },
  {
    name: "cost_false_continue",
    label: "Cost of a false continue",
    step: "0.1",
  },
  { name: "cost_review", label: "Cost of a review", step: "0.1" },
] as const;

export function defaultsFrom(current: PolicyOut | undefined): PolicyValues {
  return {
    threshold: current?.threshold ?? 0.5,
    review_low: current?.review_low ?? 0.4,
    review_high: current?.review_high ?? 0.6,
    cost_false_stop: current?.cost_false_stop ?? 1,
    cost_false_continue: current?.cost_false_continue ?? 1,
    cost_review: current?.cost_review ?? 0,
    ...fusionDefaults(current),
    ...storedReadiness(current),
    model_version_id: current?.model_version?.id ?? "",
    score_kind:
      current && isScoreKind(current.score_kind) ? current.score_kind : "raw",
    note: "",
  };
}

/** How the Model select offers the default model named: it stays if the default changes. */
export function pinnedDefaultLabel(
  model: Pick<ModelVersionOut, "label" | "name" | "version">,
): string {
  return `${modelOptionLabel(model)}, today's default, named`;
}

/**
 * The models a policy version may name (ADR-0030): the active ones visible
 * to the organization, never a candidate. The default model is offered
 * twice: the empty choice follows whichever model is the default, on raw
 * scores; naming it pins it, as a version on calibrated scores must
 * (ADR-0031). The current version's model stays offered when the list
 * leaves it out (the list failed, or it went inactive meanwhile): the form
 * never changes a campaign's model unasked, and the API judges it.
 */
export function modelChoices(
  models: readonly ModelVersionOut[],
  current: ModelVersionBriefOut | null | undefined,
): { id: string; label: string }[] {
  const active = activeModels(models);
  const choices = [
    ...active.filter((model) => model.is_default),
    ...active.filter((model) => !model.is_default),
  ].map((model) => ({
    id: model.id,
    label: model.is_default
      ? pinnedDefaultLabel(model)
      : modelOptionLabel(model),
  }));
  if (current && !choices.some((choice) => choice.id === current.id)) {
    const listed = models.find((model) => model.id === current.id);
    return [
      ...choices,
      {
        id: current.id,
        label: listed ? modelOptionLabel(listed) : modelName(current),
      },
    ];
  }
  return choices;
}

/**
 * The model the version names, as the select offers it, or none: the empty
 * choice names no model, so the version follows the default on raw scores.
 */
export function namedModel(
  chosenId: string,
  choices: readonly { id: string; label: string }[],
): NamedModel | undefined {
  if (!chosenId) {
    return undefined;
  }
  const choice = choices.find((c) => c.id === chosenId);
  return { id: chosenId, label: choice?.label ?? "the chosen model" };
}

/**
 * Why the Model select went back to the campaign's model (ADR-0030): the
 * chosen one is not active any more. A run the version named was that
 * model's, so it no longer names one.
 */
export function modelRefusedMessage(kept: boolean, hadRun: boolean): string {
  const back = kept
    ? "the select is back to this campaign's current model"
    : "the select is back to the default model, which this campaign uses now";
  return hadRun
    ? `The model you chose is not active any more, so ${back}, and the version no longer names the run filled for it: choose another model, or fill again.`
    : `The model you chose is not active any more, so ${back}: choose another, or save to keep it.`;
}

/** The prompt style the named model scores with, its default, if the page read the model. */
function namedStyle(
  models: readonly ModelVersionOut[],
  named: NamedModel | undefined,
  calibrated: Calibrated,
): string | undefined {
  const listed = named ? models.find((m) => m.id === named.id) : undefined;
  if (listed) {
    return ownStyle(listed);
  }
  return calibrated.state === "available" || calibrated.state === "missing"
    ? ownStyle(calibrated.model)
    : undefined;
}

/**
 * Where the version's numbers come from (ADR-0033, slice 4.9), and why the
 * API refused the run it names: an edit of a number the run chose (for a
 * fusion run, its fusion or a weight) clears the run, and a fill names one.
 */
function usePolicySource(current: PolicyOut | undefined) {
  const [source, setSource] = useState<PolicySource>(() =>
    initialSource(current),
  );
  const [refused, setRefused] = useState<string | null>(null);
  return {
    source,
    refused,
    refuse: setRefused,
    edited: (field: EditedField) => {
      if (sourceRunId(source) !== null && clearsSource(source, field)) {
        setSource(editedSource(source, EDITED_NAMES[field]));
        setRefused(null);
      }
    },
    filled: (fill: SourceFill) => {
      setSource({
        state: "filled",
        runId: fill.run.id,
        runName: fill.run.name,
        choice:
          fill.kind === "threshold"
            ? choiceOptionLabel(fill.choice)
            : fill.label,
        kind: fill.kind,
      });
      setRefused(null);
    },
  };
}

export function PolicyVersionForm({
  campaignId,
  windowed = false,
  current,
  models = [],
  modelsError,
  canResearch = false,
  onCreated,
}: {
  campaignId: string;
  /** Whether the campaign decides over windows (ADR-0035): then it reads the fusion fields. */
  windowed?: boolean;
  current: PolicyOut | undefined;
  /** The models the organization may read, as `models_list` answers. */
  models?: readonly ModelVersionOut[];
  /** Why the models could not be read, if they could not: the choices are then partial. */
  modelsError?: unknown;
  /** Whether the member manages research (`research.manage`): "Fill from a run" reads the runs. */
  canResearch?: boolean;
  onCreated?: () => void;
}) {
  const fallback = defaultModel(models);
  const choices = modelChoices(models, current?.model_version);
  const queryClient = useQueryClient();
  const form = useForm<PolicyValues, unknown, PolicyParsed>({
    resolver: zodResolver(policySchema),
    defaultValues: defaultsFrom(current),
  });
  const named = namedModel(form.watch("model_version_id") ?? "", choices);
  const calibrated = useCalibrated(named);
  const source = usePolicySource(current);
  // The learned numbers the form holds (slice 4.9): the current version's,
  // or a fusion run's once filled. Never typed.
  const [learned, setLearned] = useState<LearnedBlock | null>(() =>
    storedLearned(current),
  );
  // The channels a fusion run's weights named: sent as it chose them, 1 included.
  const [namedWeights, setNamedWeights] = useState<string[]>([]);
  const fill = (chosen: SourceFill) => {
    form.setValue("score_kind", chosen.scoreKind, { shouldDirty: true });
    form.clearErrors("score_kind");
    if (chosen.kind === "threshold") {
      const numbers = filledNumbers(chosen.choice);
      for (const name of FILLED) {
        form.setValue(name, numbers[name], { shouldDirty: true });
      }
      form.clearErrors([...FILLED]);
      source.filled(chosen);
      return;
    }
    // A fusion run's methods decided with its band, its rule within a
    // channel and its conflict setting: the version decides the same way.
    const { decided } = chosen;
    for (const name of BAND) {
      form.setValue(name, decided.band[name], { shouldDirty: true });
    }
    form.setValue("within_channel", decided.withinChannel, {
      shouldDirty: true,
    });
    form.setValue("review_on_conflict", decided.reviewOnConflict, {
      shouldDirty: true,
    });
    form.clearErrors([...BAND, "within_channel"]);
    if (chosen.kind === "weighted") {
      for (const channel of COMMUNICATION_CHANNELS) {
        if (Object.hasOwn(chosen.weights, channel)) {
          form.setValue(`channel_weights.${channel}`, chosen.weights[channel], {
            shouldDirty: true,
          });
        }
      }
      setNamedWeights(Object.keys(chosen.weights));
      form.setValue("fusion", "weighted", { shouldDirty: true });
      form.clearErrors(["fusion", "channel_weights"]);
    } else {
      setLearned(chosen.learned);
      form.setValue("fusion", "learned", { shouldDirty: true });
      form.clearErrors("fusion");
    }
    source.filled(chosen);
  };
  const create = useMutation({
    ...policiesCreateMutation(),
    onSuccess: () => {
      form.resetField("note");
      invalidateAfter(queryClient, "policyVersionCreated");
      onCreated?.();
    },
    onError: (error) => {
      const fields = fieldMessages(error);
      const known = NUMERIC.find((f) => fields[f.name]);
      const fusion = windowed
        ? fusionRefusal(error, form.getValues("fusion") === "weighted")
        : null;
      // A per-communication campaign shows no readiness fields: a refusal of
      // the stored values it sends shows on the threshold, as any other.
      const readiness = windowed ? readinessRefusal(error) : null;
      if (problemCode(error) === "learned_config_invalid") {
        // The learned numbers the version carries cannot be used (slice 4.9):
        // they came from the current version or a fusion run, so the member
        // fills again from a run or chooses another fusion.
        const message = fields.learned ?? problemMessage(error);
        form.setError(windowed ? "fusion" : "threshold", {
          message: `The learned numbers cannot be used (${message}): fill them again from a fusion run, or choose another fusion.`,
        });
      } else if (problemCode(error) === "policy_run_mismatch") {
        // The run the version names does not hold its numbers (ADR-0033).
        // Runs are append-only and a model's prompt style never changes, so
        // nothing the page read is stale: the member fills again or edits.
        if (fields.model_version_id) {
          form.setError("model_version_id", { message: SOURCE_MODEL_MISMATCH });
        } else {
          source.refuse(
            sourceMismatchText(fields.source_run_id ?? problemMessage(error)),
          );
        }
      } else if (known) {
        form.setError(known.name, { message: fields[known.name] });
      } else if (fields.model_version_id) {
        // A candidate, or a model that went inactive since the list was read
        // (ADR-0030): the list is read again, without it. The select goes
        // back to the campaign's current model, so what it shows is what a
        // save sends and a second save never changes the campaign's model
        // unasked; that model is active, since the database refuses to
        // demote a model a current policy names. The error stays until the
        // member chooses again.
        // A run filled for the refused model is not the kept model's: the
        // reset clears it, as the member's own change of model would.
        const kept = defaultsFrom(current).model_version_id;
        const hadRun = sourceRunId(source.source) !== null;
        form.setValue("model_version_id", kept);
        source.edited("model_version_id");
        form.setError("model_version_id", {
          message: modelRefusedMessage(kept !== "", hadRun),
        });
        invalidateAfter(queryClient, "policyModelRefused");
      } else if (fields.score_kind) {
        // Calibrated scores refused (ADR-0031): the version names no model,
        // or its model has no calibration for its default prompt style. What
        // the page read may be out of date, so the models are read again.
        // The choice stays.
        form.setError("score_kind", {
          message: scoreKindRefusal(fields.score_kind, named),
        });
        invalidateAfter(queryClient, "policyScoreKindRefused");
      } else if (fusion) {
        // The API's rules for fusing a window's channels (ADR-0035).
        form.setError(fusion.name, { message: fusion.message });
      } else if (readiness) {
        // The API's bounds on when a window decides (slice 4.8).
        form.setError(readiness.name, { message: readiness.message });
      } else {
        form.setError("threshold", { message: problemMessage(error) });
      }
    },
  });
  const { errors } = form.formState;
  return (
    <form
      onSubmit={form.handleSubmit((values) => {
        const fused = fusionBody(values, current, windowed, namedWeights);
        create.mutate({
          path: { campaign_id: campaignId },
          body: {
            ...values,
            ...fused,
            ...readinessBody(values, current, windowed),
            model_version_id: values.model_version_id || null,
            source_run_id: sourceRunId(source.source),
            config: configBody(current, fused.fusion, learned),
          },
        });
      })}
      noValidate
      className="grid gap-4 sm:grid-cols-3"
      data-testid="policy-form"
    >
      {NUMERIC.map((f) => (
        <Field key={f.name} data-invalid={errors[f.name] ? true : undefined}>
          <FieldLabel htmlFor={`policy-${f.name}`}>{f.label}</FieldLabel>
          <Input
            id={`policy-${f.name}`}
            type="number"
            inputMode="decimal"
            step={f.step}
            {...form.register(f.name, {
              onChange: () => source.edited(f.name),
            })}
            aria-invalid={errors[f.name] ? true : undefined}
          />
          {errors[f.name] ? (
            <FieldError role="alert">{errors[f.name]?.message}</FieldError>
          ) : null}
        </Field>
      ))}
      <p className="text-xs text-muted-foreground sm:col-span-3">
        The costs are assumptions in one unit; a review costs 0 unless stated.
        The engine never reads them: they act through the threshold and band a
        run chose by them.
      </p>
      <Field
        className="sm:col-span-3"
        data-invalid={errors.model_version_id ? true : undefined}
      >
        <FieldLabel htmlFor="policy-model">Model</FieldLabel>
        <NativeSelect
          className="w-full"
          id="policy-model"
          {...form.register("model_version_id", {
            onChange: () => source.edited("model_version_id"),
          })}
          aria-invalid={errors.model_version_id ? true : undefined}
        >
          <NativeSelectOption value="">
            {fallback
              ? `The default model: ${modelOptionLabel(fallback)}`
              : "The default model"}
          </NativeSelectOption>
          {choices.map((choice) => (
            <NativeSelectOption key={choice.id} value={choice.id}>
              {choice.label}
            </NativeSelectOption>
          ))}
        </NativeSelect>
        {modelsError ? (
          <p
            className="text-sm text-destructive"
            data-testid="policy-models-error"
          >
            The models could not be read ({problemMessage(modelsError)}): only
            the default model and this campaign&apos;s current one are offered.
            Reload the page to choose among the others.
          </p>
        ) : null}
        <FieldDescription>
          Scores the calls ingested for this campaign after this version, unless
          a call names its own. Only active models are offered: a candidate is
          promoted first. &ldquo;The default model&rdquo; follows whichever
          model is the default, on raw scores; naming a model, the default
          included, pins it, as calibrated scores need.
        </FieldDescription>
        {errors.model_version_id ? (
          <FieldError role="alert">
            {errors.model_version_id.message}
          </FieldError>
        ) : null}
      </Field>
      <ScoreKindField
        model={named}
        calibrated={calibrated}
        value={form.watch("score_kind") ?? "raw"}
        registration={form.register("score_kind", {
          onChange: () => source.edited("score_kind"),
        })}
        error={errors.score_kind?.message}
      />
      <PolicySourceField
        canResearch={canResearch}
        model={named}
        style={namedStyle(models, named, calibrated)}
        fusion={windowed}
        source={source.source}
        error={source.refused}
        onFill={fill}
      />
      <PolicyFusionFields
        form={form}
        windowed={windowed}
        learned={learned}
        linkRuns={canResearch}
        onEdited={source.edited}
      />
      <Field className="sm:col-span-3">
        <FieldLabel htmlFor="policy-note">Note</FieldLabel>
        <Input
          id="policy-note"
          placeholder="Why this version exists"
          {...form.register("note")}
        />
      </Field>
      <div className="sm:col-span-3">
        <Button type="submit" disabled={create.isPending}>
          {create.isPending ? "Saving…" : "Save as new version"}
        </Button>
      </div>
    </form>
  );
}

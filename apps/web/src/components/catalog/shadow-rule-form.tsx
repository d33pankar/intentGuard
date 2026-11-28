"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import {
  type ModelVersionOut,
  shadowRulesCreateMutation,
} from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { useForm, useWatch } from "react-hook-form";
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
import { modelOptionLabel, modelStatusLabel } from "@/lib/models";
import {
  MODEL_NOT_SHADOWABLE,
  SAMPLE_MAX,
  SAMPLE_MIN,
  SHADOW_LIMIT,
  type ShadowRuleParsed,
  type ShadowRuleValues,
  shadowableModels,
  shadowRefusal,
  shadowRuleSchema,
} from "@/lib/shadow";

const DEFAULTS: ShadowRuleValues = {
  model_version_id: "",
  prompt_style: "",
  sample_percent: SAMPLE_MAX,
};

/** The refusals the form explains in a notice rather than at a field. */
const CONFLICTS = new Set([
  "shadow_limit",
  "shadow_rule_exists",
  // An LLM scorer whose host has no owner's consent (ADR-0036).
  "consent_missing",
]);

/**
 * Start a model shadowing the campaign (ADR-0032): a candidate or an
 * active version, never a disabled one, scores `sample_percent` in 100 of
 * the calls scored from now on, in a prompt style (offered only for a model
 * that has styles; its own default otherwise). Its scores never decide.
 *
 * Every refusal is explained: a 409 in the form's notice (the campaign
 * shadows three models already, or this model in this style), each 422 at
 * its field (a model disabled since the list was read, which is read
 * again; a style; a sample). An answer and a refusal alike mark the
 * campaign's rules stale (`shadowStarted`, `shadowRefused`), which the card
 * reads again.
 */
export function ShadowRuleForm({
  campaignId,
  models,
  modelsError,
  atLimit,
}: {
  campaignId: string;
  /** The versions the organization may read, as `models_list` answers. */
  models: readonly ModelVersionOut[];
  /** Why the models could not be read, if they could not. */
  modelsError?: unknown;
  /** Whether the campaign already has its most enabled rules. */
  atLimit: boolean;
}) {
  const ids = {
    model: useId(),
    style: useId(),
    sample: useId(),
  };
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const choices = shadowableModels(models);
  const form = useForm<ShadowRuleValues, unknown, ShadowRuleParsed>({
    resolver: zodResolver(shadowRuleSchema),
    defaultValues: DEFAULTS,
  });
  const chosenId =
    useWatch({ control: form.control, name: "model_version_id" }) ?? "";
  const chosen = choices.find((model) => model.id === chosenId);
  const styles = chosen?.prompt_styles ?? [];
  const create = useMutation({
    ...shadowRulesCreateMutation(),
    onSuccess: () => {
      form.reset(DEFAULTS);
      setNotice(null);
      void invalidateAfter(queryClient, "shadowStarted");
    },
    onError: (error) => {
      void invalidateAfter(queryClient, "shadowRefused");
      const code = problemCode(error);
      const fields = fieldMessages(error);
      if (code !== null && CONFLICTS.has(code)) {
        setNotice(shadowRefusal(error));
      } else if (fields.model_version_id) {
        // Disabled since the list was read, or none the organization may read.
        form.setValue("model_version_id", "");
        form.setError("model_version_id", { message: MODEL_NOT_SHADOWABLE });
      } else if (fields.prompt_style) {
        form.setError("prompt_style", {
          message: `The model takes no such prompt style (${fields.prompt_style}).`,
        });
      } else if (fields.sample_percent) {
        form.setError("sample_percent", {
          message: `The sample is ${SAMPLE_MIN} to ${SAMPLE_MAX} percent of the calls.`,
        });
      } else {
        setNotice(problemMessage(error));
      }
    },
  });
  const { errors } = form.formState;
  const pending = create.isPending;
  const modelField = form.register("model_version_id", {
    // A model's own default style when it has styles; none otherwise.
    onChange: (event: { target: { value: string } }) => {
      const next = choices.find((model) => model.id === event.target.value);
      form.setValue("prompt_style", next?.default_prompt_style ?? "");
      setNotice(null);
    },
  });

  return (
    <form
      onSubmit={form.handleSubmit((values) => {
        setNotice(null);
        create.mutate({
          path: { campaign_id: campaignId },
          body: {
            model_version_id: values.model_version_id,
            prompt_style: styles.length > 0 ? values.prompt_style : "",
            sample_percent: values.sample_percent,
          },
        });
      })}
      noValidate
      className="grid gap-4 sm:grid-cols-3"
      data-testid="shadow-rule-form"
    >
      <Field
        className="sm:col-span-3"
        data-invalid={errors.model_version_id ? true : undefined}
      >
        <FieldLabel htmlFor={ids.model}>Model to shadow</FieldLabel>
        <NativeSelect
          className="w-full"
          id={ids.model}
          {...modelField}
          disabled={pending}
          aria-invalid={errors.model_version_id ? true : undefined}
        >
          <NativeSelectOption value="">Choose a model</NativeSelectOption>
          {choices.map((model) => (
            <NativeSelectOption key={model.id} value={model.id}>
              {modelOptionLabel(model)} · {modelStatusLabel(model.status)}
            </NativeSelectOption>
          ))}
        </NativeSelect>
        {modelsError ? (
          <p
            className="text-sm text-destructive"
            data-testid="shadow-models-error"
          >
            The models could not be read ({problemMessage(modelsError)}). Reload
            the page to choose one.
          </p>
        ) : null}
        <FieldDescription>
          A candidate or an active model; a disabled one scores nothing. It
          scores the calls that come after, beside the model that decides, and
          its scores never decide.
        </FieldDescription>
        {errors.model_version_id ? (
          <FieldError role="alert">
            {errors.model_version_id.message}
          </FieldError>
        ) : null}
      </Field>
      {styles.length > 0 ? (
        <Field data-invalid={errors.prompt_style ? true : undefined}>
          <FieldLabel htmlFor={ids.style}>Prompt style</FieldLabel>
          <NativeSelect
            className="w-full"
            id={ids.style}
            {...form.register("prompt_style")}
            disabled={pending}
            aria-invalid={errors.prompt_style ? true : undefined}
          >
            {styles.map((style) => (
              <NativeSelectOption key={style} value={style}>
                {style === chosen?.default_prompt_style
                  ? `${style} (its default)`
                  : style}
              </NativeSelectOption>
            ))}
          </NativeSelect>
          {errors.prompt_style ? (
            <FieldError role="alert">{errors.prompt_style.message}</FieldError>
          ) : null}
        </Field>
      ) : null}
      <Field data-invalid={errors.sample_percent ? true : undefined}>
        <FieldLabel htmlFor={ids.sample}>Sample (% of calls)</FieldLabel>
        <Input
          id={ids.sample}
          type="number"
          inputMode="numeric"
          min={SAMPLE_MIN}
          max={SAMPLE_MAX}
          step={1}
          {...form.register("sample_percent")}
          disabled={pending}
          aria-invalid={errors.sample_percent ? true : undefined}
        />
        <FieldDescription>
          The same call is always in or out of a rule&apos;s sample.
        </FieldDescription>
        {errors.sample_percent ? (
          <FieldError role="alert">{errors.sample_percent.message}</FieldError>
        ) : null}
      </Field>
      <div className="space-y-2 sm:col-span-3">
        {atLimit ? (
          <p
            className="text-sm text-muted-foreground"
            data-testid="shadow-at-limit"
          >
            This campaign shadows {SHADOW_LIMIT} models, the most it may: stop
            one to shadow another.
          </p>
        ) : null}
        <output
          className="block min-h-4 text-sm text-destructive"
          data-testid="shadow-rule-notice"
        >
          {notice}
        </output>
        <Button type="submit" disabled={pending || atLimit}>
          {pending ? "Starting…" : "Start shadowing"}
        </Button>
      </div>
    </form>
  );
}

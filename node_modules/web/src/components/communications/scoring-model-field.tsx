"use client";

import type { ModelVersionOut } from "@intentguard/api-client";
import { type ReactNode, useId } from "react";
import type { UseFormRegisterReturn } from "react-hook-form";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
} from "@/components/ui/field";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { activeModels, modelOptionLabel } from "@/lib/models";

/**
 * The Model and Prompt-style choice of the scoring forms, a single upload's
 * and a batch's defaults (ADR-0030). The empty choice names no model, so
 * the campaign's model scores (`emptyLabel` says whose); the others are the
 * active models, never a candidate. A prompt style belongs to a model chosen
 * here that has styles: with none chosen, the campaign's model scores in its
 * default style, and the form sends none.
 *
 * The caller registers both fields (the model's `onChange` forgets the
 * style) and says what the choice means (`description`).
 */
export function ScoringModelField({
  models,
  model,
  modelField,
  styleField,
  emptyLabel,
  description,
  modelError,
  styleError,
}: {
  /** The models as `models_list` answers; only the active ones are offered. */
  models: readonly ModelVersionOut[];
  /** The chosen model's name, as the form holds it; empty for none. */
  model: string;
  modelField: UseFormRegisterReturn<"model">;
  styleField: UseFormRegisterReturn<"prompt_style">;
  emptyLabel: string;
  description: ReactNode;
  modelError?: string;
  styleError?: string;
}) {
  const ids = { model: useId(), style: useId(), description: useId() };
  const rows = activeModels(models);
  const chosen = rows.find((m) => m.name === model);
  return (
    <Field data-invalid={modelError || styleError ? true : undefined}>
      <FieldLabel htmlFor={ids.model}>Model</FieldLabel>
      <NativeSelect
        className="w-full"
        id={ids.model}
        aria-describedby={description ? ids.description : undefined}
        aria-invalid={modelError ? true : undefined}
        {...modelField}
      >
        <NativeSelectOption value="">{emptyLabel}</NativeSelectOption>
        {rows.map((m) => (
          <NativeSelectOption key={m.id} value={m.name}>
            {modelOptionLabel(m)}
            {m.is_default ? " (default)" : ""}
          </NativeSelectOption>
        ))}
      </NativeSelect>
      {description ? (
        <FieldDescription id={ids.description} data-testid="model-hint">
          {description}
        </FieldDescription>
      ) : null}
      {modelError ? <FieldError>{modelError}</FieldError> : null}
      {chosen && chosen.prompt_styles.length > 0 ? (
        <div className="mt-2">
          <FieldLabel htmlFor={ids.style}>Prompt style</FieldLabel>
          <NativeSelect
            className="w-full"
            id={ids.style}
            aria-invalid={styleError ? true : undefined}
            {...styleField}
          >
            <NativeSelectOption value="">
              {chosen.default_prompt_style || "default"} (default)
            </NativeSelectOption>
            {chosen.prompt_styles.map((s) => (
              <NativeSelectOption key={s} value={s}>
                {s}
              </NativeSelectOption>
            ))}
          </NativeSelect>
          {styleError ? <FieldError>{styleError}</FieldError> : null}
        </div>
      ) : null}
    </Field>
  );
}

"use client";

import type { DatasetOut } from "@intentguard/api-client";
import { useId } from "react";
import { Controller } from "react-hook-form";
import {
  DayPeriodFields,
  SeedField,
} from "@/components/datasets/period-fields";
import {
  NEW_DATASET,
  type TaskChoice,
  type VersionForm,
} from "@/components/datasets/version-form";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
  FieldLegend,
  FieldSet,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { DATASET_NAME_RULE } from "@/lib/datasets/limits";

/**
 * Which dataset the version goes into: one of the organization's own (the
 * project's are read from the repository and take no API write), or a new
 * one named here. Controlled, so a dataset created by the dialog shows as
 * chosen once the list holds it.
 */
export function DatasetField({
  form,
  own,
  disabled,
}: {
  form: VersionForm;
  own: readonly DatasetOut[];
  disabled: boolean;
}) {
  const ids = { dataset: useId(), name: useId() };
  const { errors } = form.formState;
  const choice = form.watch("dataset");
  return (
    <>
      <Field data-invalid={errors.dataset ? true : undefined}>
        <FieldLabel htmlFor={ids.dataset}>Dataset</FieldLabel>
        <Controller
          name="dataset"
          control={form.control}
          render={({ field }) => (
            <NativeSelect
              id={ids.dataset}
              className="w-full"
              name={field.name}
              value={field.value}
              onChange={field.onChange}
              onBlur={field.onBlur}
              ref={field.ref}
              disabled={disabled}
            >
              {own.map((dataset) => (
                <NativeSelectOption key={dataset.id} value={dataset.id}>
                  {dataset.name}
                </NativeSelectOption>
              ))}
              <NativeSelectOption value={NEW_DATASET}>
                A new dataset…
              </NativeSelectOption>
            </NativeSelect>
          )}
        />
        <FieldDescription>
          A dataset holds versions of one labelling; a new version keeps its
          parent&apos;s splits.
        </FieldDescription>
        {errors.dataset ? (
          <FieldError>{errors.dataset.message}</FieldError>
        ) : null}
      </Field>
      {choice === NEW_DATASET ? (
        <Field data-invalid={errors.name ? true : undefined}>
          <FieldLabel htmlFor={ids.name}>New dataset name</FieldLabel>
          <Input
            id={ids.name}
            placeholder="intent-calls"
            autoComplete="off"
            {...form.register("name")}
            disabled={disabled}
            aria-invalid={errors.name ? true : undefined}
          />
          <FieldDescription>{DATASET_NAME_RULE}.</FieldDescription>
          {errors.name ? <FieldError>{errors.name.message}</FieldError> : null}
        </Field>
      ) : null}
    </>
  );
}

/** The closed tasks whose labelled examples the version takes, this one first. */
export function ClosedTasksField({
  form,
  choices,
  current,
  disabled,
}: {
  form: VersionForm;
  choices: readonly TaskChoice[];
  /** The task the dialog opened from. */
  current: string;
  disabled: boolean;
}) {
  const idPrefix = useId();
  return (
    <Controller
      name="task_ids"
      control={form.control}
      render={({ field, fieldState }) => (
        <FieldSet
          className="gap-2"
          data-invalid={fieldState.error ? true : undefined}
        >
          <FieldLegend variant="label">Closed tasks</FieldLegend>
          {choices.map((choice) => {
            const id = `${idPrefix}-${choice.id}`;
            return (
              <Field key={choice.id} orientation="horizontal">
                <Checkbox
                  id={id}
                  checked={field.value.includes(choice.id)}
                  disabled={disabled}
                  onCheckedChange={(next) =>
                    field.onChange(
                      next
                        ? [...field.value, choice.id]
                        : field.value.filter((t) => t !== choice.id),
                    )
                  }
                />
                <FieldLabel htmlFor={id} className="font-normal">
                  {choice.name}
                  {choice.id === current ? " (this task)" : ""}
                </FieldLabel>
              </Field>
            );
          })}
          <FieldDescription>
            Their labelled examples are the version&apos;s items, one per
            communication.
          </FieldDescription>
          {fieldState.error ? (
            <FieldError>{fieldState.error.message}</FieldError>
          ) : null}
        </FieldSet>
      )}
    />
  );
}

/** The note a version keeps beside its manifest. */
function NoteField({
  form,
  disabled,
}: {
  form: VersionForm;
  disabled: boolean;
}) {
  const id = useId();
  const error = form.formState.errors.note;
  return (
    <Field data-invalid={error ? true : undefined}>
      <FieldLabel htmlFor={id}>Note (optional)</FieldLabel>
      <Textarea
        id={id}
        rows={2}
        {...form.register("note")}
        disabled={disabled}
        aria-invalid={error ? true : undefined}
      />
      {error ? <FieldError>{error.message}</FieldError> : null}
    </Field>
  );
}

/**
 * Every field of the "Create dataset version" form: the dataset, the closed
 * tasks, the review examples' days (an intent cut only: a multichannel cut
 * takes its cases from case tasks, slice 4.9), the seed and the note.
 */
export function VersionFormFields({
  form,
  own,
  choices,
  current,
  disabled,
  reviews = true,
}: {
  form: VersionForm;
  own: readonly DatasetOut[];
  choices: readonly TaskChoice[];
  current: string;
  disabled: boolean;
  /** Whether the cut may add review examples of a period: an intent cut's. */
  reviews?: boolean;
}) {
  const { errors } = form.formState;
  return (
    <>
      <DatasetField form={form} own={own} disabled={disabled} />
      <ClosedTasksField
        form={form}
        choices={choices}
        current={current}
        disabled={disabled}
      />
      {reviews ? (
        <DayPeriodFields
          legend="Review examples (optional)"
          description="Add the organization's review and override examples written in these whole days (UTC); each has one labeller. Leave both empty for none."
          from={{
            registration: form.register("reviews_from"),
            error: errors.reviews_from?.message,
          }}
          to={{
            registration: form.register("reviews_to"),
            error: errors.reviews_to?.message,
          }}
          disabled={disabled}
        />
      ) : null}
      <SeedField
        input={{
          registration: form.register("seed"),
          error: errors.seed?.message,
        }}
        description="Deals the new items to train, val and test; the same seed deals them the same way."
        className="w-40"
        disabled={disabled}
      />
      <NoteField form={form} disabled={disabled} />
    </>
  );
}

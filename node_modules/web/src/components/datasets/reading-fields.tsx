"use client";

import { type Ref, useEffect, useEffectEvent, useId } from "react";
import {
  Controller,
  type DefaultValues,
  type UseFormReturn,
} from "react-hook-form";
import { z } from "zod";
import { useFocusOnMount } from "@/components/datasets/use-focus-on-mount";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
  FieldLegend,
  FieldSet,
} from "@/components/ui/field";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Textarea } from "@/components/ui/textarea";
import { isTypingTarget, labelForKey } from "@/lib/datasets/keyboard";
import { ANNOTATION_NOTE_MAX_CHARS } from "@/lib/datasets/limits";
import {
  ANNOTATION_LABEL_NAMES,
  ANNOTATION_LABELS,
  type AnnotationLabel,
  CASE_SCENARIOS,
  NOT_SET,
  SCENARIOS,
  STYLES,
  scenarioName,
  styleName,
} from "@/lib/datasets/vocabulary";
import { NOTE_WARNING } from "@/lib/reviews";

/**
 * A person's reading of an item (ADR-0029): a label, and optionally a
 * scenario and style and a note. An annotation and an adjudication take the
 * same fields (`AnnotationIn`). A communication's scenario is the
 * benchmark's, a case's `wts-multichannel`'s (slice 4.9): the select offers
 * the item's own, and the API holds each kind to its list.
 */
export const readingSchema = z.object({
  label: z.enum(ANNOTATION_LABELS, { message: "Choose a label" }),
  scenario: z.union([z.literal(""), z.enum(SCENARIOS), z.enum(CASE_SCENARIOS)]),
  style: z.union([z.literal(""), z.enum(STYLES)]),
  note: z
    .string()
    .trim()
    .max(
      ANNOTATION_NOTE_MAX_CHARS,
      `A note is at most ${ANNOTATION_NOTE_MAX_CHARS.toLocaleString("en")} characters`,
    ),
});

export type ReadingValues = z.input<typeof readingSchema>;
export type ReadingParsed = z.output<typeof readingSchema>;
export type ReadingForm = UseFormReturn<ReadingValues, unknown, ReadingParsed>;

/** The fields the API may name in a 422. */
export const READING_FIELDS = ["label", "scenario", "style", "note"] as const;

/** Nothing chosen yet. */
export const EMPTY_READING: DefaultValues<ReadingValues> = {
  label: undefined,
  scenario: "",
  style: "",
  note: "",
};

function isAnnotationLabel(value: unknown): value is AnnotationLabel {
  return (
    typeof value === "string" &&
    (ANNOTATION_LABELS as readonly string[]).includes(value)
  );
}

/**
 * Picks a label when 1, 2 or 3 is pressed anywhere on the page but in a
 * field, so a note may hold the digits; never with a modifier key, which
 * belongs to the browser.
 */
export function useLabelKeys(
  onPick: (label: AnnotationLabel) => void,
  enabled: boolean,
): void {
  const pick = useEffectEvent(onPick);
  useEffect(() => {
    if (!enabled) {
      return;
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (
        event.defaultPrevented ||
        event.altKey ||
        event.ctrlKey ||
        event.metaKey ||
        event.isComposing ||
        isTypingTarget(event.target)
      ) {
        return;
      }
      const label = labelForKey(event.key);
      if (label) {
        event.preventDefault();
        pick(label);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [enabled]);
}

/** The label radio buttons, each with the key that picks it. */
export function LabelRadioGroup({
  value,
  onChange,
  error,
  disabled,
  legend = "Label",
  groupRef,
}: {
  value: AnnotationLabel | null | undefined;
  onChange: (label: AnnotationLabel) => void;
  error?: string;
  disabled?: boolean;
  legend?: string;
  /** The group, which can take focus (`tabIndex` -1) when a new item shows. */
  groupRef?: Ref<HTMLFieldSetElement>;
}) {
  return (
    <FieldSet
      ref={groupRef}
      tabIndex={-1}
      data-invalid={error ? true : undefined}
      className="gap-2 outline-none"
    >
      <FieldLegend variant="label">{legend}</FieldLegend>
      <RadioGroup
        // null keeps the group controlled while nothing is chosen yet
        value={value ?? null}
        onValueChange={(next) => {
          if (isAnnotationLabel(next)) {
            onChange(next);
          }
        }}
        disabled={disabled}
        aria-invalid={error ? true : undefined}
      >
        {ANNOTATION_LABELS.map((label, index) => (
          <FieldLabel key={label} className="font-normal">
            <RadioGroupItem
              value={label}
              aria-keyshortcuts={String(index + 1)}
            />
            {ANNOTATION_LABEL_NAMES[label]}
            <span
              aria-hidden="true"
              className="ml-auto rounded border bg-muted px-1.5 font-mono text-[11px] leading-5 text-muted-foreground"
            >
              {index + 1}
            </span>
          </FieldLabel>
        ))}
      </RadioGroup>
      <FieldDescription>
        Keys 1, 2 and 3 pick the label, unless you are typing in a field.
      </FieldDescription>
      {error ? <FieldError>{error}</FieldError> : null}
    </FieldSet>
  );
}

/** A select of the benchmark's values for one field of a reading, blank by default. */
function ChoiceField({
  form,
  name,
  label,
  values,
  nameOf,
  disabled,
}: {
  form: ReadingForm;
  name: "scenario" | "style";
  label: string;
  values: readonly string[];
  nameOf: (value: string) => string;
  disabled: boolean;
}) {
  const id = useId();
  const error = form.formState.errors[name];
  return (
    <Field data-invalid={error ? true : undefined}>
      <FieldLabel htmlFor={id}>{label}</FieldLabel>
      <NativeSelect
        id={id}
        className="w-full"
        {...form.register(name)}
        disabled={disabled}
        aria-invalid={error ? true : undefined}
      >
        <NativeSelectOption value="">{NOT_SET}</NativeSelectOption>
        {values.map((value) => (
          <NativeSelectOption key={value} value={value}>
            {nameOf(value)}
          </NativeSelectOption>
        ))}
      </NativeSelect>
      {error ? <FieldError>{error.message}</FieldError> : null}
    </Field>
  );
}

function NoteField({
  form,
  disabled,
}: {
  form: ReadingForm;
  disabled: boolean;
}) {
  const id = useId();
  const error = form.formState.errors.note;
  return (
    <Field data-invalid={error ? true : undefined}>
      <FieldLabel htmlFor={id}>Note (optional)</FieldLabel>
      <Textarea
        id={id}
        rows={3}
        {...form.register("note")}
        disabled={disabled}
        aria-invalid={error ? true : undefined}
      />
      <FieldDescription>{NOTE_WARNING}</FieldDescription>
      {error ? <FieldError>{error.message}</FieldError> : null}
    </Field>
  );
}

/**
 * The label, scenario, style and note of a reading, with the keys 1 to 3
 * picking the label while the fields are enabled. With `focusLabel`, the
 * label group takes focus when the fields mount: the form of the next item,
 * after a save. `scenarios` are the item's kind's (`scenariosFor`); a case
 * has no style (`withStyle` off, slice 4.9): its texts each have their own,
 * and the reading is of the case. The scenario starts not set.
 */
export function ReadingFields({
  form,
  disabled = false,
  legend,
  focusLabel = false,
  scenarios = SCENARIOS,
  withStyle = true,
}: {
  form: ReadingForm;
  disabled?: boolean;
  legend?: string;
  focusLabel?: boolean;
  scenarios?: readonly string[];
  withStyle?: boolean;
}) {
  const group = useFocusOnMount<HTMLFieldSetElement>(focusLabel);
  useLabelKeys((label) => {
    form.setValue("label", label, { shouldDirty: true });
    form.clearErrors("label");
  }, !disabled);

  return (
    <>
      <Controller
        name="label"
        control={form.control}
        render={({ field, fieldState }) => (
          <LabelRadioGroup
            value={field.value}
            onChange={field.onChange}
            error={fieldState.error?.message}
            disabled={disabled}
            legend={legend}
            groupRef={group}
          />
        )}
      />
      <div className={withStyle ? "grid gap-4 sm:grid-cols-2" : "grid gap-4"}>
        <ChoiceField
          form={form}
          name="scenario"
          label="Scenario (optional)"
          values={scenarios}
          nameOf={scenarioName}
          disabled={disabled}
        />
        {withStyle ? (
          <ChoiceField
            form={form}
            name="style"
            label="Style (optional)"
            values={STYLES}
            nameOf={styleName}
            disabled={disabled}
          />
        ) : null}
      </div>
      <NoteField form={form} disabled={disabled} />
    </>
  );
}

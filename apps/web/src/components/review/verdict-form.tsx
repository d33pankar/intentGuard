"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { type ReviewOut, reviewsCreateMutation } from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { Controller, useForm } from "react-hook-form";
import { z } from "zod";
import { NO_EXAMPLE_NOTE } from "@/components/communications/decision-inputs";
import {
  LabelOptions,
  VerdictRadioGroup,
} from "@/components/review/verdict-fields";
import { Button } from "@/components/ui/button";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
} from "@/components/ui/field";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { fieldMessages, problemCode, problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import {
  labelForVerdict,
  NOTE_MAX_CHARS,
  NOTE_WARNING,
  REVIEW_LABELS,
  VERDICT_VALUES,
} from "@/lib/reviews";

const schema = z.object({
  verdict: z.enum(VERDICT_VALUES, { message: "Choose a verdict" }),
  label: z.enum(REVIEW_LABELS, { message: "Choose a label" }),
  note: z
    .string()
    .trim()
    .max(
      NOTE_MAX_CHARS,
      `A note is at most ${NOTE_MAX_CHARS.toLocaleString("en")} characters`,
    ),
});

type Values = z.input<typeof schema>;
type Parsed = z.output<typeof schema>;
/** The fields the API may name in a 422. */
const FIELDS = ["verdict", "label", "note"] as const;

/**
 * Decide a decision that waits for review: a verdict, the reviewer's label
 * for the communication (kept as a labelled example) and an optional note.
 * The API writes a new decision version; when someone else got there first it
 * answers 409 `decision_superseded`, and the page reloads what it shows.
 */
export function VerdictForm({
  decisionId,
  caseScoped = false,
  noExample = false,
  onRecorded,
  onReload,
}: {
  decisionId: string;
  /** A fused decision's (ADR-0035): the label is the case's, not one text's. */
  caseScoped?: boolean;
  /**
   * A decision with no input (a window cut off with nothing scored, slice
   * 4.8): the API still asks for the reviewer's reading, but keeps no
   * labelled example.
   */
  noExample?: boolean;
  onRecorded: (review: ReviewOut) => void;
  /** Reads the queue item and the communication again. */
  onReload: () => void;
}) {
  const queryClient = useQueryClient();
  const ids = { label: useId(), note: useId() };
  const [notice, setNotice] = useState<string | null>(null);
  const [superseded, setSuperseded] = useState(false);
  const form = useForm<Values, unknown, Parsed>({
    resolver: zodResolver(schema),
    defaultValues: { verdict: undefined, label: undefined, note: "" },
  });
  const record = useMutation({
    ...reviewsCreateMutation(),
    onSuccess: (data) => {
      invalidateAfter(queryClient, "reviewRecorded");
      if (data.data) {
        onRecorded(data.data);
      }
    },
    onError: (error) => {
      if (problemCode(error) === "decision_superseded") {
        setSuperseded(true);
        return;
      }
      const fields = fieldMessages(error);
      const named = FIELDS.filter((name) => fields[name]);
      for (const name of named) {
        form.setError(name, { message: fields[name] });
      }
      if (named.length === 0) {
        setNotice(problemMessage(error));
      }
    },
  });
  const { errors } = form.formState;

  return (
    <form
      onSubmit={form.handleSubmit((values) => {
        setNotice(null);
        record.mutate({
          body: {
            kind: "decide",
            decision_id: decisionId,
            verdict: values.verdict,
            label: values.label,
            note: values.note,
          },
        });
      })}
      noValidate
      className="grid gap-4"
      data-testid="review-form"
    >
      <Controller
        name="verdict"
        control={form.control}
        render={({ field, fieldState }) => (
          <VerdictRadioGroup
            value={field.value}
            onChange={(verdict) => {
              field.onChange(verdict);
              // The label follows the verdict; the reviewer may still pick UNCERTAIN.
              form.setValue("label", labelForVerdict(verdict), {
                shouldDirty: true,
              });
              form.clearErrors("label");
            }}
            error={fieldState.error?.message}
          />
        )}
      />
      <Field data-invalid={errors.label ? true : undefined}>
        <FieldLabel htmlFor={ids.label}>Label</FieldLabel>
        <NativeSelect
          id={ids.label}
          className="w-full"
          {...form.register("label")}
          aria-invalid={errors.label ? true : undefined}
        >
          <LabelOptions empty="Choose a label…" />
        </NativeSelect>
        <FieldDescription data-testid="label-scope">
          {noExample
            ? `Your reading of the case. ${NO_EXAMPLE_NOTE}`
            : caseScoped
              ? "Your reading of the case, every input of the window together; it is kept as the case's labelled example, never as one text's label."
              : "Your reading of the communication; it is kept as a labelled example."}
        </FieldDescription>
        {errors.label ? (
          <FieldError data-testid="label-error">
            {errors.label.message}
          </FieldError>
        ) : null}
      </Field>
      <Field data-invalid={errors.note ? true : undefined}>
        <FieldLabel htmlFor={ids.note}>Note (optional)</FieldLabel>
        <Textarea
          id={ids.note}
          rows={3}
          {...form.register("note")}
          aria-invalid={errors.note ? true : undefined}
        />
        <FieldDescription>{NOTE_WARNING}</FieldDescription>
        {errors.note ? <FieldError>{errors.note.message}</FieldError> : null}
      </Field>
      {superseded ? (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-3 rounded-md border border-brand-sky/40 bg-brand-mist px-3 py-2 text-sm text-brand-navy"
          data-testid="superseded-notice"
        >
          <span>This decision changed; reload.</span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => {
              setSuperseded(false);
              onReload();
            }}
          >
            Reload
          </Button>
        </div>
      ) : null}
      <div className="flex flex-wrap items-center gap-4">
        <Button type="submit" disabled={record.isPending || superseded}>
          {record.isPending ? "Recording…" : "Record verdict"}
        </Button>
        <output
          className="text-sm text-destructive"
          data-testid="review-notice"
        >
          {notice}
        </output>
      </div>
    </form>
  );
}

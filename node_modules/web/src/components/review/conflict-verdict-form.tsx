"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import {
  type ConflictOut,
  reviewsCreateMutation,
} from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { Controller, useForm } from "react-hook-form";
import { z } from "zod";
import { Button } from "@/components/ui/button";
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
import { fieldMessages, problemCode, problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import {
  CONFLICT_VERDICT_LABELS,
  CONFLICT_VERDICTS,
  type ConflictVerdict,
  isConflictVerdict,
  NOTE_WARNING,
  RESOLUTION_MAX_CHARS,
} from "@/lib/reviews";

const schema = z
  .object({
    verdict: z.enum(CONFLICT_VERDICTS, { message: "Choose a verdict" }),
    survivor_mid: z.string(),
    note: z
      .string()
      .trim()
      .max(
        RESOLUTION_MAX_CHARS,
        `A note is at most ${RESOLUTION_MAX_CHARS} characters`,
      ),
  })
  // The API's rule (`domain/merge.py`): the same customer names its survivor.
  .refine((v) => v.verdict !== "same_customer" || v.survivor_mid !== "", {
    message: "Choose the customer that survives",
    path: ["survivor_mid"],
  });

type Values = z.input<typeof schema>;
type Parsed = z.output<typeof schema>;
/** The fields the API may name in a 422. */
const FIELDS = ["verdict", "survivor_mid", "note"] as const;

/**
 * Resolve an open identity conflict (ADR-0022): the same customer, naming
 * the candidate that survives; different customers, which is remembered, so
 * the same phone and email are refused again without a new conflict; or not
 * actionable, which settles nothing. An optional note becomes the conflict's
 * resolution. When someone else resolved it first the API answers 409
 * `conflict_already_resolved`, and the page reloads the conflict.
 */
export function ConflictVerdictForm({
  conflict,
  onReload,
}: {
  conflict: ConflictOut;
  /** Reads the conflict again: resolved meanwhile, it shows the verdict. */
  onReload: () => void;
}) {
  const queryClient = useQueryClient();
  const ids = { survivor: useId(), note: useId() };
  const [notice, setNotice] = useState<string | null>(null);
  const [resolvedElsewhere, setResolvedElsewhere] = useState(false);
  const form = useForm<Values, unknown, Parsed>({
    resolver: zodResolver(schema),
    defaultValues: { verdict: undefined, survivor_mid: "", note: "" },
  });
  const record = useMutation({
    ...reviewsCreateMutation(),
    // The conflict's own query is among what a resolution leaves stale: the
    // page refetches it and shows the verdict in place of this form.
    onSuccess: () => invalidateAfter(queryClient, "conflictResolved"),
    onError: (error) => {
      if (problemCode(error) === "conflict_already_resolved") {
        setResolvedElsewhere(true);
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
  const sameCustomer = form.watch("verdict") === "same_customer";

  return (
    <form
      onSubmit={form.handleSubmit((values) => {
        setNotice(null);
        record.mutate({
          body: {
            kind: "conflict",
            conflict_id: conflict.id,
            verdict: values.verdict,
            // A survivor is named only for the same customer; the API refuses one otherwise.
            survivor_mid:
              values.verdict === "same_customer" ? values.survivor_mid : null,
            note: values.note,
          },
        });
      })}
      noValidate
      className="grid gap-4"
      data-testid="conflict-form"
    >
      <Controller
        name="verdict"
        control={form.control}
        render={({ field, fieldState }) => (
          <ConflictVerdictRadioGroup
            value={field.value}
            onChange={(verdict) => {
              field.onChange(verdict);
              form.clearErrors("survivor_mid");
            }}
            error={fieldState.error?.message}
          />
        )}
      />
      {sameCustomer ? (
        <Field data-invalid={errors.survivor_mid ? true : undefined}>
          <FieldLabel htmlFor={ids.survivor}>Survivor</FieldLabel>
          <NativeSelect
            id={ids.survivor}
            className="w-full"
            {...form.register("survivor_mid")}
            aria-invalid={errors.survivor_mid ? true : undefined}
          >
            <NativeSelectOption value="">
              Choose the survivor…
            </NativeSelectOption>
            {conflict.candidates.map((candidate) => (
              <NativeSelectOption key={candidate.id} value={candidate.mid}>
                {candidate.full_name
                  ? `${candidate.mid} · ${candidate.full_name}`
                  : candidate.mid}
              </NativeSelectOption>
            ))}
          </NativeSelect>
          <FieldDescription>
            The customer that stays. An owner or admin then merges the other
            into it; nothing moves, the other's history shows under it.
          </FieldDescription>
          {errors.survivor_mid ? (
            <FieldError>{errors.survivor_mid.message}</FieldError>
          ) : null}
        </Field>
      ) : null}
      <Field data-invalid={errors.note ? true : undefined}>
        <FieldLabel htmlFor={ids.note}>Note (optional)</FieldLabel>
        <Textarea
          id={ids.note}
          rows={3}
          {...form.register("note")}
          aria-invalid={errors.note ? true : undefined}
        />
        <FieldDescription>
          Kept as the conflict's resolution, up to {RESOLUTION_MAX_CHARS}{" "}
          characters. {NOTE_WARNING}
        </FieldDescription>
        {errors.note ? <FieldError>{errors.note.message}</FieldError> : null}
      </Field>
      {resolvedElsewhere ? (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-3 rounded-md border border-brand-sky/40 bg-brand-mist px-3 py-2 text-sm text-brand-navy"
          data-testid="conflict-resolved-notice"
        >
          <span>Someone resolved this conflict meanwhile; reload.</span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => {
              setResolvedElsewhere(false);
              onReload();
            }}
          >
            Reload
          </Button>
        </div>
      ) : null}
      <div className="flex flex-wrap items-center gap-4">
        <Button
          type="submit"
          // Recorded: the page shows the verdict once the conflict is read again.
          disabled={record.isPending || record.isSuccess || resolvedElsewhere}
        >
          {record.isPending ? "Recording…" : "Record verdict"}
        </Button>
        <output
          className="text-sm text-destructive"
          data-testid="conflict-notice"
        >
          {notice}
        </output>
      </div>
    </form>
  );
}

/** The three conflict verdicts as radio buttons. */
function ConflictVerdictRadioGroup({
  value,
  onChange,
  error,
}: {
  value: ConflictVerdict | null | undefined;
  onChange: (verdict: ConflictVerdict) => void;
  error?: string;
}) {
  return (
    <FieldSet data-invalid={error ? true : undefined} className="gap-2">
      <FieldLegend variant="label">Verdict</FieldLegend>
      <RadioGroup
        // null keeps the group controlled while nothing is chosen yet
        value={value ?? null}
        onValueChange={(next) => {
          if (isConflictVerdict(next)) {
            onChange(next);
          }
        }}
        aria-invalid={error ? true : undefined}
      >
        {CONFLICT_VERDICTS.map((verdict) => (
          <FieldLabel key={verdict} className="font-normal">
            <RadioGroupItem value={verdict} />
            {CONFLICT_VERDICT_LABELS[verdict]}
          </FieldLabel>
        ))}
      </RadioGroup>
      <FieldDescription>
        Different customers is remembered: the same phone and email are refused
        again without a new conflict. Not actionable settles nothing.
      </FieldDescription>
      {error ? <FieldError>{error}</FieldError> : null}
    </FieldSet>
  );
}

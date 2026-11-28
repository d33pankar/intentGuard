"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { reviewsCreateMutation } from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { Controller, type DefaultValues, useForm } from "react-hook-form";
import { z } from "zod";
import { NO_EXAMPLE_NOTE } from "@/components/communications/decision-inputs";
import {
  LabelOptions,
  VerdictRadioGroup,
} from "@/components/review/verdict-fields";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
} from "@/components/ui/field";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { fieldMessages, problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import {
  type DecisionOutcome,
  NOTE_WARNING,
  overrideVerdict,
  REASON_MAX_CHARS,
  REASON_MIN_CHARS,
  REASON_RULE,
  REVIEW_LABELS,
  VERDICT_VALUES,
} from "@/lib/reviews";

const schema = z.object({
  verdict: z.enum(VERDICT_VALUES, { message: "Choose a verdict" }),
  note: z
    .string()
    .trim()
    .min(REASON_MIN_CHARS, REASON_RULE)
    .max(REASON_MAX_CHARS, REASON_RULE),
  label: z.union([z.literal(""), z.enum(REVIEW_LABELS)]),
});

type Values = z.input<typeof schema>;
type Parsed = z.output<typeof schema>;
/** The fields the API may name in a 422. */
const FIELDS = ["verdict", "note", "label"] as const;

/** The decision version the dialog overrides. */
export interface OverriddenDecision extends DecisionOutcome {
  id: string;
}

/** Nothing typed yet; the verdict starts from the one that would change the decision. */
function defaultsFor(decision: OverriddenDecision): DefaultValues<Values> {
  return {
    verdict: overrideVerdict(decision) ?? undefined,
    note: "",
    label: "",
  };
}

/**
 * Override a current decision: a verdict, a reason (required) and an
 * optional label. The API writes a new decision version; its refusals (409
 * `decision_superseded`, `no_change`, `opt_out_locked`) are shown as it
 * words them.
 */
export function OverrideDialog({
  decision,
  caseScoped = false,
  noExample = false,
}: {
  decision: OverriddenDecision;
  /** A fused decision's (ADR-0035): a label is the case's, not one text's. */
  caseScoped?: boolean;
  /** A fused decision with no input (slice 4.8): no labelled example is kept. */
  noExample?: boolean;
}) {
  const queryClient = useQueryClient();
  const ids = { note: useId(), label: useId() };
  const [open, setOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const form = useForm<Values, unknown, Parsed>({
    resolver: zodResolver(schema),
    defaultValues: defaultsFor(decision),
  });
  const override = useMutation({
    ...reviewsCreateMutation(),
    onSuccess: () => {
      setOpen(false);
      // The communication's detail is among what a verdict leaves stale: the
      // page on screen refetches it, with the new version and its author.
      invalidateAfter(queryClient, "reviewRecorded");
    },
    onError: (error) => {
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

  const onOpenChange = (next: boolean) => {
    if (next) {
      // Start from the decision as it is now: it may have changed since the page opened.
      form.reset(defaultsFor(decision));
      setNotice(null);
      override.reset();
    }
    setOpen(next);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogTrigger render={<Button variant="outline" size="sm" />}>
        Override decision
      </DialogTrigger>
      <DialogContent className="sm:max-w-md" data-testid="override-dialog">
        <DialogHeader>
          <DialogTitle>Override decision</DialogTitle>
          <DialogDescription>
            Your verdict becomes a new version of this decision; the current
            version stays in the history.
          </DialogDescription>
        </DialogHeader>
        <form
          onSubmit={form.handleSubmit((values) => {
            setNotice(null);
            override.mutate({
              body: {
                kind: "override",
                decision_id: decision.id,
                verdict: values.verdict,
                label: values.label || null,
                note: values.note,
              },
            });
          })}
          noValidate
          className="grid gap-4"
        >
          <Controller
            name="verdict"
            control={form.control}
            render={({ field, fieldState }) => (
              <VerdictRadioGroup
                value={field.value}
                onChange={field.onChange}
                error={fieldState.error?.message}
              />
            )}
          />
          <Field data-invalid={errors.note ? true : undefined}>
            <FieldLabel htmlFor={ids.note}>Reason</FieldLabel>
            <Textarea
              id={ids.note}
              rows={3}
              {...form.register("note")}
              aria-invalid={errors.note ? true : undefined}
            />
            <FieldDescription>
              {REASON_RULE}. {NOTE_WARNING}
            </FieldDescription>
            {errors.note ? (
              <FieldError>{errors.note.message}</FieldError>
            ) : null}
          </Field>
          <Field data-invalid={errors.label ? true : undefined}>
            <FieldLabel htmlFor={ids.label}>Label (optional)</FieldLabel>
            <NativeSelect
              id={ids.label}
              className="w-full"
              {...form.register("label")}
              aria-invalid={errors.label ? true : undefined}
            >
              <LabelOptions empty="No label" />
            </NativeSelect>
            <FieldDescription>
              {noExample
                ? NO_EXAMPLE_NOTE
                : caseScoped
                  ? "With a label, the case (every input of the window together) is also kept as a labelled example, never as one text's label."
                  : "With a label, the communication is also kept as a labelled example."}
            </FieldDescription>
            {errors.label ? (
              <FieldError>{errors.label.message}</FieldError>
            ) : null}
          </Field>
          <output
            className="min-h-4 text-sm text-destructive"
            data-testid="override-notice"
          >
            {notice}
          </output>
          <DialogFooter>
            <DialogClose render={<Button type="button" variant="outline" />}>
              Cancel
            </DialogClose>
            <Button type="submit" disabled={override.isPending}>
              {override.isPending ? "Overriding…" : "Override"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
